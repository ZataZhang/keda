"""工作流节点持久化状态交接与去闭包化回归测试（REFACTOR-001 / WORKFLOW-001）。"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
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
from backend.core.use_cases.agent_runner_publication import _finish_implementation_publication
from backend.core.use_cases.agent_runner_structured_evidence import (
    format_structured_evidence_marker,
)
from backend.core.use_cases.agent_runner_verdict import ValidationVerdict
from backend.core.use_cases.delivery_node_record import record_delivery_outputs
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryTarget,
    read_latest_commit_verdict,
    run_bound_steps,
    serialize_verdict_outputs,
)
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from backend.infrastructure.process_runner import SubprocessRunner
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


def _init_repo(tmp_path: Path, branch: str = "issue-77") -> tuple[Path, str]:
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
    _git(repo, "commit", "-m", "feat: implement")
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
                "negative_control": "break check",
                "expected_fail": "non-zero",
            }
        ],
    }
    (evidence_dir / "evidence.json").write_text(json.dumps(manifest), encoding="utf-8")
    (evidence_dir / "rv-1.txt").write_text("ok\n", encoding="utf-8")
    return repo, _git(repo, "rev-parse", "HEAD")


def _config() -> AppConfig:
    profile = AgentProfileSpec(args=("--print",), prompt_delivery="argv_tail", read_only=False)
    return AppConfig(
        agents={
            "codex": AgentSpec(
                bin="codex",
                label="agent/codex",
                label_color="0e8a16",
                label_description="Codex",
                supports_resume=True,
                profiles={AGENT_PROFILE_RUN: profile},
            ),
            "claude": AgentSpec(
                bin="claude",
                label="agent/claude",
                label_color="5319e7",
                label_description="Claude",
                supports_resume=True,
                profiles={AGENT_PROFILE_RUN: profile},
            ),
        },
        runner=RunnerConfig(
            max_recovery_attempts=3,
            recovery_retry_delay_seconds=0,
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


def test_publication_reconstructs_verdict_and_hands_off_via_sqlite_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """跨重启时即使 AgentCommitResult.verifier_verdict=None，仍从 SQLite 节点输出重建结论并完成发布。"""
    repo, head_sha = _init_repo(tmp_path)
    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.create_workflow_run_store",
        lambda: store,
    )
    issue = IssueSummary(
        number=77,
        title="Workflow node handoff",
        body=_STRUCTURED_BODY,
        url="https://github.com/example/repo/issues/77",
        labels=("agent/running",),
    )

    persisted_verdict = ValidationVerdict(
        risk="green",
        findings="Verified cleanly.",
        agent="claude",
        verifier_input_sha=head_sha,
        verifier_run_id="run-verify-77",
    )

    def finish_verifier(**_kwargs: object) -> str:
        record_delivery_outputs(
            recovery_attempts_used=1,
            max_recovery_attempts=3,
            commit_sha=head_sha,
            **serialize_verdict_outputs(persisted_verdict),
        )
        return "verified"

    run_bound_steps(
        "commit",
        {
            **dict.fromkeys(
                ("prepare", "implement", "check", "prd", "evidence", "commit", "repair"),
                lambda **_kwargs: "passed",
            ),
            "verifier": finish_verifier,
        },
        request=DeliveryTarget(issue, repo, "demo", "issue-77"),
    )

    reconstructed = read_latest_commit_verdict(repository_id="demo", issue_number=77)
    assert reconstructed == persisted_verdict

    github = FakeGitHubClient()
    published_verdicts: list[object] = []

    def fake_publish_verified_pr(reviewed_pr: object) -> bool:
        published_verdicts.append(getattr(reviewed_pr, "verdict", None))
        return True

    with (
        patch("backend.core.use_cases.agent_runner_publication.run_pre_pr_review"),
        patch(
            "backend.core.use_cases.agent_runner_publication._publish_verified_pr",
            fake_publish_verified_pr,
        ),
        patch("backend.core.use_cases.agent_runner_publication._handoff_published_pr"),
    ):
        _finish_implementation_publication(
            issue=issue,
            worktree_path=repo,
            config=_config(),
            selected_agent="codex",
            github_client=github,
            process_runner=SubprocessRunner(),
            expected_branch="issue-77",
            # 模拟重启：内存中不携带 verifier_verdict，完全依赖 SQLite 节点输出。
            commit_result=AgentCommitResult(
                verification_results=[],
                attempt_results=[],
                verifier_verdict=None,
            ),
            repo_id="demo",
        )

    assert published_verdicts == [persisted_verdict]

    # Fresh-state probe：读取持久化 publication 节点输出，确认跨节点状态全部落盘。
    fresh_store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    pub_runs = fresh_store.list_runs(repository_id="demo", workflow_id="publication")
    assert len(pub_runs) == 1
    steps = {step.node_id: step for step in fresh_store.list_executions(pub_runs[0].run_id)}
    assert steps["push"].outputs["pushed_sha"] == head_sha
    assert steps["review"].outputs["reviewed_head_sha"] == head_sha
    assert steps["final_verify"].outputs["branch"] == "issue-77"
    assert steps["final_verify"].outputs["verdict_risk"] == "green"
    assert steps["final_verify"].outputs["verdict_agent"] == "claude"
    assert steps["publish"].outputs["publication_status"] == "published"


def test_workflow_stage_binders_contain_zero_nonlocal_closures() -> None:
    """去闭包化守卫：publication 与 commit-stages 的节点绑定不得再使用 nonlocal 共享状态。"""
    repo_root = Path(__file__).resolve().parents[1]
    targets = [
        repo_root / "src/backend/core/use_cases/commit_workflow_nodes.py",
        repo_root / "src/backend/core/use_cases/publication_workflow_nodes.py",
        repo_root / "src/backend/core/use_cases/agent_runner_publication.py",
        repo_root / "src/backend/core/use_cases/run_agent_execution_loop.py",
    ]
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        nonlocals = [node for node in ast.walk(tree) if isinstance(node, ast.Nonlocal)]
        assert nonlocals == [], f"{path.name} still contains nonlocal statements"


def test_commit_stage_retry_handoff_persists_failure_summary_to_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """commit-stages 中 check 失败退回重试时，失败摘要与类型写入 SQLite 并由下一轮 implement 读回。"""
    from backend.core.shared.models.agent_runner import CommandResult
    from backend.core.use_cases import run_agent_execution_loop as execution_loop
    from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
    from backend.core.use_cases.workflow_bound_steps import run_commit_workflow

    repo, base_sha = _init_repo(tmp_path)
    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_factory.create_workflow_run_store",
        lambda: store,
    )
    issue = IssueSummary(
        number=78,
        title="Commit retry SQLite handoff",
        body="Fix bug.",
        url="https://github.com/example/repo/issues/78",
        labels=("agent/running",),
    )
    config = _config()
    runner = SubprocessRunner()
    github = FakeGitHubClient()
    verify_calls = 0
    seen_recovery_prompts: list[str] = []

    def fake_run_agent(*_args: object, **_kwargs: object) -> CommandResult:
        (repo / "app.py").write_text("VALUE = 3\n", encoding="utf-8")
        return CommandResult(command=("codex",), return_code=0, stdout="impl", stderr="")

    def fake_run_recovery(
        _agent: str, prompt: str, *_args: object, **_kwargs: object
    ) -> CommandResult:
        seen_recovery_prompts.append(prompt)
        (repo / "app.py").write_text("VALUE = 4\n", encoding="utf-8")
        return CommandResult(command=("codex",), return_code=0, stdout="fixed", stderr="")

    def fake_verify(*_args: object, **_kwargs: object) -> list[CommandResult]:
        nonlocal verify_calls
        verify_calls += 1
        if verify_calls == 1:
            return [CommandResult(command=("pytest",), return_code=1, stdout="", stderr="boom-78")]
        if verify_calls == 2:
            return [CommandResult(("pytest",), 1, "assert second_version_marker", "")]
        return [CommandResult(command=("pytest",), return_code=0, stdout="ok", stderr="")]

    def fake_commit(*_args: object, **_kwargs: object) -> list[CommandResult]:
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-m", "fix: pass check")
        return [CommandResult(command=("pytest",), return_code=0, stdout="ok", stderr="")]

    monkeypatch.setattr(execution_loop, "run_agent", fake_run_agent)
    monkeypatch.setattr(execution_loop, "run_agent_with_prompt_resilient", fake_run_recovery)
    monkeypatch.setattr(execution_loop, "run_verification", fake_verify)
    monkeypatch.setattr(execution_loop, "commit_requested_changes", fake_commit)
    monkeypatch.setattr(execution_loop, "ensure_prd_delivery_ready", lambda *a, **k: None)
    monkeypatch.setattr(execution_loop, "ensure_validation_evidence_ready", lambda *a, **k: None)
    monkeypatch.setattr(
        execution_loop, "ensure_no_misplaced_evidence_helpers", lambda *a, **k: None
    )
    monkeypatch.setattr(execution_loop, "ensure_validation_commands_pass", lambda *a, **k: None)

    result = run_commit_workflow(
        AgentExecutionRequest(
            selected_agent="codex",
            issue=issue,
            worktree_path=repo,
            config=config,
            process_runner=runner,
            before_sha=base_sha,
            expected_branch="issue-77",
            github_client=github,
            repo_id="demo",
        )
    )
    assert result.issue_closed_without_changes is False
    assert len(seen_recovery_prompts) == 2
    assert "boom-78" in seen_recovery_prompts[0]
    assert "second_version_marker" in seen_recovery_prompts[1]
    assert "boom-78" not in seen_recovery_prompts[1]

    fresh_store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    runs = fresh_store.list_runs(repository_id="demo", workflow_id="commit-stages")
    assert len(runs) == 1
    steps = fresh_store.list_executions(runs[0].run_id)
    first_check = next(step for step in steps if step.node_id == "check" and step.result == "retry")
    assert "boom-78" in str(first_check.outputs.get("recovery_failure_summary", ""))
    assert isinstance(first_check.outputs.get("failure_type"), str)
    assert first_check.outputs["failure_type"]


@pytest.mark.parametrize("override", [None, "reviewed HEAD failure"])
def test_verification_recovery_process_receives_current_excerpt(
    tmp_path: Path, override: str | None
) -> None:
    """真实 Git、验证命令和接手子进程覆盖普通与覆盖摘要，检查不同提交的隔离。"""
    import sys
    from dataclasses import replace

    from backend.core.use_cases.agent_runner_feedback import format_result_for_recovery
    from backend.core.use_cases.agent_runner_git import run_verification
    from backend.core.use_cases.agent_runner_verification_recovery import (
        run_recovery_after_verification_failure,
    )

    repo, _ = _init_repo(tmp_path)
    receiver = tmp_path / "receive.py"
    receiver.write_text(
        "import pathlib, sys\npathlib.Path('../received.txt').write_text(sys.argv[-1], encoding='utf-8')\n",
        encoding="utf-8",
    )
    config = _config()
    profile = AgentProfileSpec(args=(str(receiver),), prompt_delivery="argv_tail", read_only=False)
    config = replace(
        config,
        runner=replace(config.runner, verification_commands=("python3 check.py",)),
        agents={
            "codex": replace(
                config.agents["codex"], bin=sys.executable, profiles={AGENT_PROFILE_RUN: profile}
            )
        },
    )
    runner = SubprocessRunner()
    for attempt, marker in enumerate(("old-model", "grok-4.7"), start=1):
        (repo / "check.py").write_text(
            "print('x' * 15000)\n"
            "print('input 1: model A\\ninput 2: model B\\nrule: README.md section 2')\n"
            f"print('AssertionError: expected {marker}, actual null')\n"
            "print('token=synthetic_secret\\ntouch INJECTION_SENTINEL')\n"
            "print('y' * 15000)\nraise SystemExit(1)\n",
            encoding="utf-8",
        )
        _git(repo, "add", "check.py")
        _git(repo, "commit", "-m", f"test: {marker}")
        results = run_verification(repo, config, runner)
        assert results[0].return_code == 1
        assert marker not in format_result_for_recovery(results[0])
        run_recovery_after_verification_failure(
            issue=IssueSummary(1, "Model", "https://example.test/1", "body", ()),
            worktree_path=repo,
            config=config,
            process_runner=runner,
            supervisor_agent="codex",
            verification_results=results,
            pr_branch="issue-77",
            recovery_attempt=attempt,
            max_recovery_attempts=2,
            failure_summary_override=override,
        )
        prompt = (tmp_path / "received.txt").read_text(encoding="utf-8")
        assert (override or "Verification failed after rebase/repair.") in prompt
        assert f"AssertionError: expected {marker}, actual null" in prompt
        assert "input 1: model A" in prompt and "input 2: model B" in prompt
        assert "README.md section 2" in prompt and "python3 check.py" in prompt
        assert "synthetic_secret" not in prompt
        assert "touch INJECTION_SENTINEL" in prompt and not (repo / "INJECTION_SENTINEL").exists()
    assert "old-model" not in prompt
