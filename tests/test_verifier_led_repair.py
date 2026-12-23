"""独立验证判红后由发现者接续修复与单向收敛的端到端及契约测试（rv-1 至 rv-5）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
    CommandResult,
    GitConfig,
    IssueSummary,
    PrePrReviewConfig,
    RunnerConfig,
    ValidationConfig,
)
from backend.core.shared.models.agent_spec import (
    AGENT_PROFILE_RUN,
    AgentProfileSpec,
    AgentSpec,
)
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_final_verification import (
    FinalVerificationRequest,
    ensure_final_verifier_verdict,
)
from backend.core.use_cases.agent_runner_issue_control import VerifierCancelledByHumanError
from backend.core.use_cases.agent_runner_publication import _finish_implementation_publication
from backend.core.use_cases.agent_runner_structured_evidence import (
    EvidenceBlock,
    EvidenceManifest,
    ValidationEvidenceError,
    format_structured_evidence_marker,
)
from backend.core.use_cases.agent_runner_verdict import (
    ValidationVerdict,
    VerifierRedVerdictError,
    VerifierReverifyConstraints,
    VerifierUnavailableError,
    build_verifier_prompt,
)
from backend.core.use_cases.run_verifier_agent import (
    _reverify_candidate_agents,
    run_verifier_gate,
)
from backend.core.use_cases.verifier_led_repair import (
    VerifierRedContext,
    run_verifier_led_repair,
    select_verifier_repair_actor,
)
from backend.infrastructure.process_runner import SubprocessRunner
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from tests.conftest import FakeGitHubClient

_STRUCTURED_BODY = (
    "Implement feature.\n\n"
    "## Realistic Validation\n"
    "- [ ] 1. Run `python3 -c 'print(\"ok\")'` and verify output.\n\n"
    f"{format_structured_evidence_marker('zh')}\n"
)


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed.stdout.strip()


def _init_repo_with_remote(tmp_path: Path, branch: str = "issue-42") -> tuple[Path, Path, str]:
    """创建真实隔离 Git 工作树与 bare 远端，并写入合法结构化证据目录。"""
    remote = tmp_path / "remote.git"
    repo = tmp_path / "worktree"
    remote.mkdir()
    repo.mkdir()
    _git(remote, "init", "--bare", "-b", "main")
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.name", "Test Bot")
    _git(repo, "config", "user.email", "test@example.com")
    (repo / ".gitignore").write_text(".iar/\n.agent-runner/\n", encoding="utf-8")
    (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "app.py")
    _git(repo, "commit", "-m", "chore: init")
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-u", "origin", "main")

    _git(repo, "checkout", "-b", branch)
    (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "feat: initial implementation")
    _git(repo, "push", "-u", "origin", branch)

    evidence_dir = repo / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "version": 1,
        "language": "zh",
        "items": [
            {
                "item_number": 1,
                "item_name": "core-check",
                "command": "python3 -c 'print(\"ok\")'",
                "evidence_files": ["rv-1.txt"],
                "output_summary": "ok",
                "explanation": "verified",
                "risks": "none",
                "negative_control": "break config loading and confirm exit non-zero",
                "expected_fail": "exit non-zero with config error",
            }
        ],
    }
    (evidence_dir / "evidence.json").write_text(json.dumps(manifest), encoding="utf-8")
    (evidence_dir / "rv-1.txt").write_text("ok\n", encoding="utf-8")
    return repo, remote, _git(repo, "rev-parse", "HEAD")


def _make_config(
    *,
    max_recovery_attempts: int = 3,
    verifier_read_only: bool = False,
    verifier_supports_resume: bool = True,
) -> AppConfig:
    writable_profile = AgentProfileSpec(
        args=("--print",),
        prompt_delivery="argv_tail",
        read_only=False,
    )
    readonly_profile = AgentProfileSpec(
        args=("--print",),
        prompt_delivery="argv_tail",
        read_only=True,
    )
    agents = {
        "codex": AgentSpec(
            bin="codex",
            label="agent/codex",
            label_color="0e8a16",
            label_description="Codex agent",
            supports_resume=True,
            profiles={AGENT_PROFILE_RUN: writable_profile},
        ),
        "claude": AgentSpec(
            bin="claude",
            label="agent/claude",
            label_color="5319e7",
            label_description="Claude agent",
            supports_resume=verifier_supports_resume,
            profiles={
                AGENT_PROFILE_RUN: readonly_profile if verifier_read_only else writable_profile
            },
        ),
    }
    return AppConfig(
        agents=agents,
        runner=RunnerConfig(
            max_recovery_attempts=max_recovery_attempts,
            verification_commands=(),
            agent_fallback_order=("codex", "claude"),
        ),
        validation=ValidationConfig(
            evidence_dir=".iar/evidence",
            verifier_enabled=True,
            verifier_agent="claude",
            reexecute_commands=False,
        ),
        pre_pr_review=PrePrReviewConfig(enabled=True),
        git=GitConfig(base_branch="main"),
    )


def _issue(number: int = 42) -> IssueSummary:
    return IssueSummary(
        number=number,
        title="Fix isolated config loading",
        body=_STRUCTURED_BODY,
        url=f"https://github.com/example/repo/issues/{number}",
        labels=("agent/running",),
    )


# ---------------------------------------------------------------------------
# rv-1: 审核补丁改 HEAD → 最终复验判红 → 发现者续传修复 → 跳过重审 → 独立复验 → 单草稿
# ---------------------------------------------------------------------------


def test_rv1_publication_verifier_led_repair_converges_without_re_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """rv-1：审核改动触发判红后发现者续传修复、跳过重审、独立复验并只建一次 Draft PR。"""
    repo, _remote, initial_sha = _init_repo_with_remote(tmp_path)
    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.create_workflow_run_store",
        lambda: store,
    )
    config = _make_config(max_recovery_attempts=3)
    issue = _issue()
    runner = SubprocessRunner()
    github = FakeGitHubClient()
    commit_result = AgentCommitResult(
        verification_results=[],
        attempt_results=[],
        verifier_verdict=ValidationVerdict(risk="green", agent="claude"),
    )

    review_calls = 0

    def fake_review(**kwargs: object) -> None:
        nonlocal review_calls
        review_calls += 1
        # 审核者提交了一笔引入缺陷的补丁，改变了 HEAD。
        (repo / "app.py").write_text("VALUE = 'broken-by-review'\n", encoding="utf-8")
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-m", "refactor: reviewer edit introducing bug")
        kwargs["push_callback"]()  # type: ignore[operator]

    agent_calls: list[dict[str, object]] = []

    def fake_agent_run(agent_name: str, prompt: str, worktree_path: Path, *args: object, **kwargs):
        phase = kwargs.get("invocation_phase")
        resume_id = kwargs.get("resume_session_id")
        agent_calls.append(
            {
                "agent": agent_name,
                "phase": phase,
                "resume_session_id": resume_id,
                "prompt": prompt,
            }
        )
        if (
            phase == "verification"
            and len([c for c in agent_calls if c["phase"] == "verification"]) == 1
        ):
            return CommandResult(
                command=(agent_name,),
                return_code=0,
                stdout=(
                    "## Verdict: RED\n"
                    "Config isolation broken after reviewer edit.\n"
                    "<!-- kc:verifier-verdict risk=red -->\n"
                ),
                stderr="",
                session_id="sess-finder-001",
            )
        if phase == "fix":
            # 发现者接续原会话修补丁并写 commit-request.json。
            (worktree_path / "app.py").write_text("VALUE = 'fixed-by-finder'\n", encoding="utf-8")
            req_dir = worktree_path / ".agent-runner"
            req_dir.mkdir(exist_ok=True)
            (req_dir / "commit-request.json").write_text(
                json.dumps({"commit_message": "fix: restore config isolation"}),
                encoding="utf-8",
            )
            return CommandResult(
                command=(agent_name,),
                return_code=0,
                stdout="Fixed config isolation.",
                stderr="",
                session_id="sess-finder-001",
            )
        # 修复后的定向独立复验：必须是新会话，且收到了定向复验上下文。
        assert resume_id is None
        assert "FOCUSED RE-VERIFICATION AFTER REPAIR" in prompt
        return CommandResult(
            command=(agent_name,),
            return_code=0,
            stdout=(
                "## Verdict: GREEN\n"
                "Counterexample eliminated with no regressions.\n"
                "<!-- kc:verifier-verdict risk=green -->\n"
            ),
            stderr="",
            session_id="sess-independent-reverify-002",
        )

    with (
        patch("backend.core.use_cases.agent_runner_publication.run_pre_pr_review", fake_review),
        patch(
            "backend.core.use_cases.run_verifier_agent.run_agent_with_prompt_resilient",
            fake_agent_run,
        ),
        patch(
            "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient",
            fake_agent_run,
        ),
        patch("backend.core.use_cases.agent_runner_publication._handoff_published_pr"),
    ):
        _finish_implementation_publication(
            issue=issue,
            worktree_path=repo,
            config=config,
            selected_agent="codex",
            github_client=github,
            process_runner=runner,
            expected_branch="issue-42",
            commit_result=commit_result,
            repo_id="demo",
        )

    # Fresh-state probe：从独立 SQLite store 读取节点执行历史，验证单向收敛与身份隔离。
    fresh_store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    runs = fresh_store.list_runs()
    assert len(runs) == 1
    steps = fresh_store.list_executions(runs[0].run_id)
    assert [step.node_id for step in steps] == [
        "push",
        "review",
        "final_verify",
        "repair",
        "final_verify",
        "publish",
    ]
    assert review_calls == 1
    assert len(agent_calls) == 3
    # 1) 首次最终复验由 claude 判红；2) claude 续传 sess-finder-001 修复；3) codex 全新会话定向复验。
    assert agent_calls[0]["agent"] == "claude"
    assert agent_calls[1]["agent"] == "claude"
    assert agent_calls[1]["resume_session_id"] == "sess-finder-001"
    assert agent_calls[2]["agent"] == "codex"
    assert agent_calls[2]["resume_session_id"] is None

    pr_calls = [c for c in github.calls if c["method"] == "create_draft_pr"]
    assert len(pr_calls) == 1
    assert _git(repo, "rev-parse", "HEAD") != initial_sha


def test_rv1_negative_control_rejects_repair_session_self_signoff(tmp_path: Path) -> None:
    """rv-1 负控：修复会话试图自签通过结论时必须被门禁拒绝。"""
    repo, _remote, head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()
    constraints = VerifierReverifyConstraints(
        repair_agent="claude",
        excluded_session_ids=("sess-repair-same",),
    )

    def fake_self_sign(*args: object, **kwargs: object) -> CommandResult:
        return CommandResult(
            command=("codex",),
            return_code=0,
            stdout="## Verdict: GREEN\n<!-- kc:verifier-verdict risk=green -->\n",
            stderr="",
            session_id="sess-repair-same",
        )

    with (
        patch(
            "backend.core.use_cases.run_verifier_agent.run_agent_with_prompt_resilient",
            fake_self_sign,
        ),
        pytest.raises(ValidationEvidenceError, match="self-sign"),
    ):
        run_verifier_gate(
            issue,
            repo,
            config,
            runner,
            "codex",
            reverify_constraints=constraints,
        )
    assert _git(repo, "rev-parse", "HEAD") == head_sha


def test_rv1_dual_executor_reverify_fallback_avoids_deadlock() -> None:
    """双执行器配置下策略禁止原开发者复验时，回退到修复者全新独立会话而不是死锁。"""
    config = _make_config()
    candidates = _reverify_candidate_agents(
        config,
        builder_agent="codex",
        primary_agent="claude",
        constraints=VerifierReverifyConstraints(
            repair_agent="claude",
            excluded_session_ids=("sess-1",),
            forbid_builder_as_verifier=True,
        ),
    )
    assert candidates == ("claude",)


# ---------------------------------------------------------------------------
# rv-2: 会话失效回退至发现者新会话；只读验证者回退至原开发者，两者均收到原反例
# ---------------------------------------------------------------------------


def test_rv2_expired_session_falls_back_cleanly_to_finder_fresh_session(tmp_path: Path) -> None:
    """rv-2a：续传在产生任何副作用前失败时，无副作用回退至发现者全新会话并携带原反例。"""
    repo, _remote, head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config(verifier_supports_resume=True)
    issue = _issue()
    runner = SubprocessRunner()
    red_error = VerifierRedVerdictError(
        "RED",
        verdict=ValidationVerdict(
            risk="red",
            findings="Counterexample: duplicate config load",
            agent="claude",
        ),
        verifier_agent="claude",
        commit_sha=head_sha,
        verifier_session_id="sess-expired-999",
    )
    context = VerifierRedContext(
        issue=issue,
        worktree_path=repo,
        config=config,
        process_runner=runner,
        expected_branch="issue-42",
        builder_agent="codex",
        red_error=red_error,
        stage_name="commit-stages",
    )

    calls: list[tuple[str, str | None, str]] = []

    def fake_repair_agent(agent_name: str, prompt: str, worktree_path: Path, *args, **kwargs):
        resume_id = kwargs.get("resume_session_id")
        calls.append((agent_name, resume_id, prompt))
        if resume_id is not None:
            # 模拟过期会话导致 CLI 启动即失败，且未改动工作树。
            return CommandResult(command=(agent_name,), return_code=1, stdout="", stderr="expired")
        (worktree_path / "app.py").write_text("VALUE = 'fresh-fixed'\n", encoding="utf-8")
        req_dir = worktree_path / ".agent-runner"
        req_dir.mkdir(exist_ok=True)
        (req_dir / "commit-request.json").write_text(
            json.dumps({"commit_message": "fix: resolve duplicate config load"}),
            encoding="utf-8",
        )
        return CommandResult(
            command=(agent_name,),
            return_code=0,
            stdout="fixed",
            stderr="",
            session_id="sess-fresh-002",
        )

    with patch(
        "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient",
        fake_repair_agent,
    ):
        outcome = run_verifier_led_repair(context)

    assert outcome.repaired is True
    assert outcome.actor_decision.strategy == "verifier_fresh"
    assert outcome.actor_decision.reason == "resume_failed_without_side_effects"
    assert len(calls) == 2
    assert calls[0][:2] == ("claude", "sess-expired-999")
    assert calls[1][:2] == ("claude", None)
    assert "duplicate config load" in calls[1][2]


def test_rv2_readonly_verifier_falls_back_to_writable_builder(tmp_path: Path) -> None:
    """rv-2b：发现者只有只读权限时转回原开发者，绝不放宽只读限制。"""
    repo, _remote, head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config(verifier_read_only=True)
    issue = _issue()
    runner = SubprocessRunner()
    red_error = VerifierRedVerdictError(
        "RED",
        verdict=ValidationVerdict(
            risk="red",
            findings="Counterexample: missing null guard",
            agent="claude",
        ),
        verifier_agent="claude",
        commit_sha=head_sha,
        verifier_session_id="sess-readonly-1",
    )
    context = VerifierRedContext(
        issue=issue,
        worktree_path=repo,
        config=config,
        process_runner=runner,
        expected_branch="issue-42",
        builder_agent="codex",
        red_error=red_error,
        stage_name="commit-stages",
    )

    decision = select_verifier_repair_actor(context)
    assert decision.strategy == "builder_fallback"
    assert decision.agent == "codex"
    assert decision.resume_session_id is None


# ---------------------------------------------------------------------------
# rv-3: 超时、无有效标记（正文含 RED 负控）、要求人工审批 → 均不启动自动补丁
# ---------------------------------------------------------------------------


def test_rv3_missing_marker_with_literal_red_does_not_trigger_repair(tmp_path: Path) -> None:
    """rv-3 负控：无效输出正文包含 RED 字样但无协议 marker 时，按 VerifierUnavailableError 停止。"""
    repo, _remote, _head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()

    def fake_no_marker(*args: object, **kwargs: object) -> CommandResult:
        return CommandResult(
            command=("claude",),
            return_code=0,
            stdout="## Verdict: RED\nThis text mentions RED but omits the protocol marker.",
            stderr="",
        )

    with (
        patch(
            "backend.core.use_cases.run_verifier_agent.run_agent_with_prompt_resilient",
            fake_no_marker,
        ),
        pytest.raises(VerifierUnavailableError),
    ):
        run_verifier_gate(issue, repo, config, runner, "codex")


def test_rv3_human_approval_marker_blocks_auto_repair_without_write_call(tmp_path: Path) -> None:
    """rv-3：验证结论明确要求人工审批时，不启动任何写调用。"""
    repo, _remote, head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()
    red_error = VerifierRedVerdictError(
        "RED",
        verdict=ValidationVerdict(
            risk="red",
            findings="Requires production credential rotation.\n<!-- kc:verifier-needs-human -->",
            agent="claude",
        ),
        verifier_agent="claude",
        commit_sha=head_sha,
        verifier_session_id="sess-human-1",
    )
    context = VerifierRedContext(
        issue=issue,
        worktree_path=repo,
        config=config,
        process_runner=runner,
        expected_branch="issue-42",
        builder_agent="codex",
        red_error=red_error,
        stage_name="publication",
    )

    with patch(
        "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient"
    ) as mock_run:
        outcome = run_verifier_led_repair(context)

    assert outcome.repaired is False
    assert outcome.stop_reason == "human_approval_required"
    mock_run.assert_not_called()


# ---------------------------------------------------------------------------
# rv-4: 共享剩余额度不重置、发布阶段限 1 次、同 SHA 纯补证不短路
# ---------------------------------------------------------------------------


def _seed_persisted_commit_stage_budget(
    store: SqliteWorkflowRunStore,
    *,
    repo_id: str,
    issue: IssueSummary,
    worktree_path: Path,
    used_attempts: int,
    max_attempts: int,
) -> None:
    """在 SQLite 工作流存储中写入一条已完成 commit-stages 节点记录，模拟跨重启预算延续。"""
    from backend.core.use_cases.delivery_node_record import record_delivery_outputs
    from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps

    def finish_verifier(**_kwargs: object) -> str:
        record_delivery_outputs(
            recovery_attempts_used=used_attempts,
            max_recovery_attempts=max_attempts,
        )
        return "verified"

    stages = {
        **dict.fromkeys(
            ("prepare", "implement", "check", "prd", "evidence", "commit", "repair"),
            lambda **_kwargs: "passed",
        ),
        "verifier": finish_verifier,
    }
    run_bound_steps(
        "commit",
        stages,
        request=DeliveryTarget(issue, worktree_path, repo_id, "issue-42"),
    )


def test_rv4_shared_budget_exhaustion_stops_after_single_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """rv-4：重启后从 SQLite 节点输出读回提交阶段已用 2/3 次额度，发布阶段仅剩 1 次且不重置。"""
    repo, _remote, _initial_sha = _init_repo_with_remote(tmp_path)
    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.create_workflow_run_store",
        lambda: store,
    )
    config = _make_config(max_recovery_attempts=3)
    issue = _issue()
    runner = SubprocessRunner()
    github = FakeGitHubClient()
    _seed_persisted_commit_stage_budget(
        store,
        repo_id="demo",
        issue=issue,
        worktree_path=repo,
        used_attempts=2,
        max_attempts=3,
    )
    # 模拟进程重启后重新构造的 AgentCommitResult（不携带任何内存预算字段）。
    commit_result = AgentCommitResult(
        verification_results=[],
        attempt_results=[],
        verifier_verdict=ValidationVerdict(risk="green", agent="claude"),
    )

    def fake_review(**kwargs: object) -> None:
        (repo / "app.py").write_text("VALUE = 'review-break'\n", encoding="utf-8")
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-m", "refactor: review edit")
        kwargs["push_callback"]()  # type: ignore[operator]

    repair_invocations = 0
    verify_invocations = 0

    def fake_agent_run(agent_name: str, prompt: str, worktree_path: Path, *args, **kwargs):
        nonlocal repair_invocations, verify_invocations
        phase = kwargs.get("invocation_phase")
        if phase == "fix":
            repair_invocations += 1
            (worktree_path / "app.py").write_text(
                f"VALUE = 'attempt-{repair_invocations}'\n", encoding="utf-8"
            )
            req_dir = worktree_path / ".agent-runner"
            req_dir.mkdir(exist_ok=True)
            (req_dir / "commit-request.json").write_text(
                json.dumps({"commit_message": f"fix: repair attempt {repair_invocations}"}),
                encoding="utf-8",
            )
            return CommandResult(
                command=(agent_name,),
                return_code=0,
                stdout="patched",
                stderr="",
                session_id="s-fix",
            )
        verify_invocations += 1
        return CommandResult(
            command=(agent_name,),
            return_code=0,
            stdout="## Verdict: RED\nStill failing counterexample.\n<!-- kc:verifier-verdict risk=red -->\n",
            stderr="",
            session_id=f"s-ver-{verify_invocations}",
        )

    with (
        patch("backend.core.use_cases.agent_runner_publication.run_pre_pr_review", fake_review),
        patch(
            "backend.core.use_cases.run_verifier_agent.run_agent_with_prompt_resilient",
            fake_agent_run,
        ),
        patch(
            "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient",
            fake_agent_run,
        ),
        pytest.raises(VerifierRedVerdictError),
    ):
        _finish_implementation_publication(
            issue=issue,
            worktree_path=repo,
            config=config,
            selected_agent="codex",
            github_client=github,
            process_runner=runner,
            expected_branch="issue-42",
            commit_result=commit_result,
            repo_id="demo",
        )

    assert repair_invocations == 1
    fresh_store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    pub_runs = fresh_store.list_runs(repository_id="demo", workflow_id="publication")
    assert len(pub_runs) == 1
    steps = fresh_store.list_executions(pub_runs[0].run_id)
    assert [step.node_id for step in steps] == [
        "push",
        "review",
        "final_verify",
        "repair",
        "final_verify",
    ]
    assert steps[-1].outputs.get("stop_reason") == "repair_budget_exhausted"
    assert steps[-1].outputs.get("recovery_attempts_used") == 3
    assert steps[-1].outputs.get("max_recovery_attempts") == 3
    assert [c for c in github.calls if c["method"] == "create_draft_pr"] == []


def test_rv4_same_sha_evidence_only_repair_forces_reverify(tmp_path: Path) -> None:
    """同 SHA 纯证据补充不制造空提交，且 force_reverify=True 禁止复用旧结论。"""
    repo, _remote, head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()
    red_error = VerifierRedVerdictError(
        "RED",
        verdict=ValidationVerdict(
            risk="red",
            findings="Missing extra evidence file.",
            agent="claude",
        ),
        verifier_agent="claude",
        commit_sha=head_sha,
        verifier_session_id="sess-ev-1",
    )
    context = VerifierRedContext(
        issue=issue,
        worktree_path=repo,
        config=config,
        process_runner=runner,
        expected_branch="issue-42",
        builder_agent="codex",
        red_error=red_error,
        stage_name="publication",
    )

    def fake_evidence_supplement(
        agent_name: str, prompt: str, worktree_path: Path, *args, **kwargs
    ):
        (worktree_path / ".iar" / "evidence" / "rv-1.txt").write_text(
            "supplemented-evidence-output\n", encoding="utf-8"
        )
        return CommandResult(
            command=(agent_name,), return_code=0, stdout="evidence updated", stderr=""
        )

    with patch(
        "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient",
        fake_evidence_supplement,
    ):
        outcome = run_verifier_led_repair(context)

    assert outcome.repaired is True
    assert outcome.evidence_only is True
    assert outcome.new_head_sha == head_sha

    # 负控校验：force_reverify=True 时即使 final_sha == verified_sha 也必须重跑独立复验。
    reverify_called = False

    def fake_reverify(*args: object, **kwargs: object) -> ValidationVerdict:
        nonlocal reverify_called
        reverify_called = True
        return ValidationVerdict(risk="green", agent="codex", verifier_input_sha=head_sha)

    with patch(
        "backend.core.use_cases.agent_runner_final_verification.run_verifier_gate", fake_reverify
    ):
        verdict = ensure_final_verifier_verdict(
            FinalVerificationRequest(
                issue=issue,
                worktree_path=repo,
                config=config,
                process_runner=runner,
                selected_agent="codex",
                verified_sha=head_sha,
                verifier_verdict=ValidationVerdict(risk="green", agent="old"),
                reverify_constraints=outcome.build_reverify_constraints(red_error),
                force_reverify=True,
            )
        )
    assert reverify_called is True
    assert verdict is not None and verdict.agent == "codex"


# ---------------------------------------------------------------------------
# rv-5: 接管、租约失效或远端漂移时保护现场并阻止自动写入
# ---------------------------------------------------------------------------


def test_rv5_remote_branch_drift_blocks_repair_without_overwriting(tmp_path: Path) -> None:
    """rv-5a：远端分支被他人更新后，停止自动修复并保留本地工作。"""
    repo, remote, head_sha = _init_repo_with_remote(tmp_path)
    # 模拟他人向远端推送了新提交。
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-b", "issue-42", str(remote), str(other))
    _git(other, "config", "user.name", "Maintainer")
    _git(other, "config", "user.email", "maintainer@example.com")
    (other / "human.txt").write_text("manual fix\n", encoding="utf-8")
    _git(other, "add", "human.txt")
    _git(other, "commit", "-m", "fix: manual maintainer commit")
    _git(other, "push", "origin", "issue-42")

    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()
    red_error = VerifierRedVerdictError(
        "RED",
        verdict=ValidationVerdict(risk="red", findings="Bug", agent="claude"),
        verifier_agent="claude",
        commit_sha=head_sha,
        verifier_session_id="s1",
    )
    context = VerifierRedContext(
        issue=issue,
        worktree_path=repo,
        config=config,
        process_runner=runner,
        expected_branch="issue-42",
        builder_agent="codex",
        red_error=red_error,
        stage_name="publication",
        expected_remote_sha=head_sha,
    )

    with (
        patch(
            "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient"
        ) as mock_run,
        pytest.raises(ValidationEvidenceError, match="moved externally"),
    ):
        run_verifier_led_repair(context)
    mock_run.assert_not_called()
    assert _git(repo, "rev-parse", "HEAD") == head_sha


def test_rv5_claim_lease_lost_stops_late_repair_commit(tmp_path: Path) -> None:
    """rv-5b：人工接管导致认领租约失效时，迟到修复结果不得提交或推进交付。"""
    repo, _remote, head_sha = _init_repo_with_remote(tmp_path)
    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()
    red_error = VerifierRedVerdictError(
        "RED",
        verdict=ValidationVerdict(risk="red", findings="Bug", agent="claude"),
        verifier_agent="claude",
        commit_sha=head_sha,
        verifier_session_id="s1",
    )
    context = VerifierRedContext(
        issue=issue,
        worktree_path=repo,
        config=config,
        process_runner=runner,
        expected_branch="issue-42",
        builder_agent="codex",
        red_error=red_error,
        stage_name="publication",
    )

    ownership_checks = 0

    def fake_claim_guard() -> None:
        nonlocal ownership_checks
        ownership_checks += 1
        if ownership_checks >= 2:
            raise ClaimLeaseLost("human took over")

    def fake_late_agent(agent_name: str, prompt: str, worktree_path: Path, *args, **kwargs):
        (worktree_path / "app.py").write_text("VALUE = 'late-edit'\n", encoding="utf-8")
        req_dir = worktree_path / ".agent-runner"
        req_dir.mkdir(exist_ok=True)
        (req_dir / "commit-request.json").write_text(
            json.dumps({"commit_message": "fix: late commit"}),
            encoding="utf-8",
        )
        return CommandResult(command=(agent_name,), return_code=0, stdout="done", stderr="")

    with (
        patch(
            "backend.core.use_cases.verifier_led_repair.assert_active_runner_claim_owned",
            fake_claim_guard,
        ),
        patch(
            "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient",
            fake_late_agent,
        ),
        pytest.raises(ClaimLeaseLost),
    ):
        run_verifier_led_repair(context)

    # 迟到改动保留现场，但绝未生成新提交。
    assert _git(repo, "rev-parse", "HEAD") == head_sha


def test_rv5_human_takeover_during_final_verify_stops_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """rv-5c：最终复验被人工接管时，停止发布且不触发修复或创建 PR。"""
    repo, _remote, _head_sha = _init_repo_with_remote(tmp_path)
    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.create_workflow_run_store",
        lambda: store,
    )
    config = _make_config()
    issue = _issue()
    runner = SubprocessRunner()
    github = FakeGitHubClient()
    commit_result = AgentCommitResult(verification_results=[], attempt_results=[])

    with (
        patch("backend.core.use_cases.agent_runner_publication.run_pre_pr_review"),
        patch(
            "backend.core.use_cases.agent_runner_publication._verify_reviewed_head",
            side_effect=VerifierCancelledByHumanError("taken over"),
        ),
        patch(
            "backend.core.use_cases.agent_runner_publication.finalize_verifier_takeover"
        ) as mock_finalize,
    ):
        _finish_implementation_publication(
            issue=issue,
            worktree_path=repo,
            config=config,
            selected_agent="codex",
            github_client=github,
            process_runner=runner,
            expected_branch="issue-42",
            commit_result=commit_result,
            repo_id="demo",
        )

    mock_finalize.assert_called_once()
    assert [c for c in github.calls if c["method"] == "create_draft_pr"] == []


def test_workflow_001_prompt_encodes_red_yellow_and_human_escalation_boundary() -> None:
    """验证提示词明确区分 red/yellow 门槛与人工审批标记。"""
    prompt = build_verifier_prompt(
        _issue(),
        "a" * 40,
        EvidenceManifest(
            version=1,
            language="zh",
            items=(
                EvidenceBlock(
                    item_number=1,
                    item_name="demo",
                    command="true",
                    evidence_files=("rv-1.txt",),
                    output_summary="ok",
                    explanation="verified",
                    risks="none",
                ),
            ),
        ),
    )
    assert "do NOT use red for style nits" in prompt
    assert "<!-- kc:verifier-needs-human -->" in prompt


def test_workflow_001_publication_graph_max_repair_attempts_drives_behavior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WORKFLOW-001：只改冻结图中 final_verify.max_repair_attempts=0，发布修复即停止。"""
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps

    repo, _remote, _initial_sha = _init_repo_with_remote(tmp_path)
    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.create_workflow_run_store",
        lambda: store,
    )
    original_graph = load_delivery_steps("publication")
    zero_repair_nodes = tuple(
        (
            node.model_copy(update={"parameters": {"max_repair_attempts": 0}})
            if node.id == "final_verify"
            else node
        )
        for node in original_graph.nodes
    )
    zero_repair_graph = original_graph.model_copy(update={"nodes": zero_repair_nodes})
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.load_delivery_steps",
        lambda name: zero_repair_graph if name == "publication" else load_delivery_steps(name),
    )

    config = _make_config(max_recovery_attempts=3)
    issue = _issue()
    runner = SubprocessRunner()
    github = FakeGitHubClient()
    commit_result = AgentCommitResult(
        verification_results=[],
        attempt_results=[],
        verifier_verdict=ValidationVerdict(risk="green", agent="claude"),
    )

    def fake_review(**kwargs: object) -> None:
        (repo / "app.py").write_text("VALUE = 'review-break'\n", encoding="utf-8")
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-m", "refactor: review edit")
        kwargs["push_callback"]()  # type: ignore[operator]

    def fake_red(*args: object, **kwargs: object) -> CommandResult:
        return CommandResult(
            command=("claude",),
            return_code=0,
            stdout="## Verdict: RED\nBroken.\n<!-- kc:verifier-verdict risk=red -->\n",
            stderr="",
            session_id="s-ver",
        )

    with (
        patch("backend.core.use_cases.agent_runner_publication.run_pre_pr_review", fake_review),
        patch(
            "backend.core.use_cases.run_verifier_agent.run_agent_with_prompt_resilient",
            fake_red,
        ),
        patch(
            "backend.core.use_cases.verifier_led_repair.run_agent_with_prompt_resilient"
        ) as mock_repair,
        pytest.raises(VerifierRedVerdictError),
    ):
        _finish_implementation_publication(
            issue=issue,
            worktree_path=repo,
            config=config,
            selected_agent="codex",
            github_client=github,
            process_runner=runner,
            expected_branch="issue-42",
            commit_result=commit_result,
            repo_id="demo",
        )

    mock_repair.assert_not_called()
    steps = store.list_executions(store.list_runs()[0].run_id)
    assert [step.node_id for step in steps] == ["push", "review", "final_verify"]
    assert steps[-1].outputs.get("stop_reason") == "repair_budget_exhausted"
