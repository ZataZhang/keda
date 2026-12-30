"""交付收尾层（Closeout Agent）的行为测试。

覆盖三条硬约束与分流边界：收尾成功后本轮不再调实现 Agent；举不出证据的验收条目
不会被勾上；收尾越界改代码即判失败升级；三类真失败永远不进收尾层。
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    DeliveryGateFailureKind,
    FailureType,
    IssueSummary,
    PostPrSupervisorConfig,
    PrePrReviewConfig,
    RunnerConfig,
    ValidationConfig,
)
from backend.core.use_cases.agent_runner_closeout import (
    CloseoutAllowedScope,
    CloseoutSnapshot,
    build_closeout_allowed_scope,
    find_closeout_scope_violations,
    format_closeout_attempt_detail,
    summarize_closeout_changes,
)
from backend.core.use_cases.run_agent_execution_loop import (
    AgentExecutionRequest,
    run_commit_with_diagnosis,
)
from backend.core.use_cases.run_agent_once import MaxRetriesExceededError
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import (
    ACCEPTED_BANNER,
    AWAITING_HUMAN_BANNER,
    NOT_STARTED_BANNER,
    build_acceptance_prd,
    is_bash_wrapped_verification_call,
    require_banner_aware_prd_skill,
    write_commit_request,
)

_PRD_RELATIVE_PATH = "tasks/pending/example.md"
_CHANGE_LOG_BLOCK = "\n".join(
    [
        "",
        "## Change Log",
        "",
        "### 收尾补记",
        "- 类型：验收状态更新",
        "- 原文：验收项未勾",
        "- 变更后：验收项已勾",
        "- 原因：证据已产出",
        "- 影响：交付状态更新",
        "- 审核：runner 门禁重跑",
        "",
    ]
)


def _make_issue() -> IssueSummary:
    """Return the closeout fixture Issue pointing at a pending PRD."""
    return IssueSummary(
        number=7,
        title="Closeout fixture",
        url="https://github.com/example/repo/issues/7",
        body=f"PRD path: `{_PRD_RELATIVE_PATH}`",
        labels=("agent/ready",),
    )


def _prd_text(*, second_item_checked: bool) -> str:
    """Render the fixture PRD with its second checklist item ticked or not."""
    second_mark = "x" if second_item_checked else " "
    return "\n".join(
        [
            "# PRD: Closeout fixture",
            "",
            ACCEPTED_BANNER,
            "",
            "## 9. Acceptance Checklist",
            "",
            "- [x] item 1",
            f"- [{second_mark}] item 2",
            "",
        ]
    )


def _write_fixture_worktree(tmp_path: Path) -> Path:
    """Create a worktree holding an incomplete PRD plus a pending commit request."""
    worktree_path = tmp_path / "issue-7"
    worktree_path.mkdir()
    prd_path = worktree_path / _PRD_RELATIVE_PATH
    prd_path.parent.mkdir(parents=True, exist_ok=True)
    prd_path.write_text(_prd_text(second_item_checked=False), encoding="utf-8")
    (worktree_path / "tasks" / "archive").mkdir(parents=True, exist_ok=True)
    (worktree_path / "src").mkdir(parents=True, exist_ok=True)
    (worktree_path / "src" / "feature.py").write_text("VALUE = 1\n", encoding="utf-8")
    write_commit_request(worktree_path, "agent: implement")
    return worktree_path


def _closeout_config(**runner_overrides: object) -> AppConfig:
    """Return a config whose only enabled gate chain is the PRD delivery gate."""
    runner_kwargs: dict[str, object] = {
        "max_recovery_attempts": 1,
        "recovery_retry_delay_seconds": 0,
        "timeout_seconds": 100,
        "fix_timeout_seconds": 40,
        "closeout_timeout_seconds": 20,
        "closeout_visual_timeout_seconds": 90,
        "verification_commands": ("just lint",),
        "agent_fallback_order": (),
    }
    runner_kwargs.update(runner_overrides)
    return AppConfig(
        runner=RunnerConfig(**runner_kwargs),  # type: ignore[arg-type]
        validation=ValidationConfig(verifier_enabled=False),
        pre_pr_review=PrePrReviewConfig(enabled=False),
        post_pr_supervisor=PostPrSupervisorConfig(enabled=False, supervisor_agent="codex"),
    )


class _CloseoutScenarioRunner(FakeProcessRunner):
    """Fake runner whose closeout pass performs a configurable edit.

    ``closeout_action`` 收到 worktree 路径，负责模拟收尾 agent 的真实写入行为
    （勾清单、乱勾、改源码……）。除此之外它只负责让 git / 验证命令表现正常。
    """

    def __init__(self, worktree_path: Path, closeout_action) -> None:
        super().__init__()
        self.worktree_path = worktree_path
        self.closeout_action = closeout_action
        self.agent_prompts: list[str] = []
        self.agent_timeouts: list[int | None] = []
        self._committed = False

    def run(
        self,
        command,
        *,
        cwd,
        check=True,
        timeout=None,
        inactivity_timeout=None,
        capture_output=True,
        input_text=None,
        label=None,
        output_sink=None,
        output_protocol=None,
        attempt_key: str | None = None,
    ):
        """Serve the git / verification / agent calls the execution loop makes."""
        command_tuple = tuple(command)
        self.calls.append(list(command))
        if command_tuple[:3] == ("git", "rev-parse", "--verify") or command_tuple[:4] == (
            "git",
            "--no-replace-objects",
            "merge-base",
            "--",
        ):
            return CommandResult(command_tuple, 0, "before-sha", "")
        if command_tuple[:2] == ("git", "show"):
            return CommandResult(
                command_tuple,
                0,
                (self.worktree_path / _PRD_RELATIVE_PATH).read_text(encoding="utf-8"),
                "",
            )
        if command_tuple[0] == "codex" and command_tuple[-1].startswith("只读核实交付物"):
            assert "read-only" in command_tuple
            feature = self.worktree_path / "src/feature.py"
            proof = (
                "src/feature.py"
                if feature.read_text(encoding="utf-8") == "VALUE = 1\n"
                else "UNKNOWN"
            )
            return CommandResult(command_tuple, 0, proof, "")
        if command_tuple[:1] == ("claude",):
            # claude 的 run 用途经 stdin 投递，提示词不在 argv 里。
            prompt = input_text or ""
            self.agent_prompts.append(prompt)
            self.agent_timeouts.append(timeout)
            if "Finish the delivery closeout" in prompt:
                self.closeout_action(self.worktree_path)
            return CommandResult(command_tuple, 0, "", "")
        if command_tuple == ("git", "rev-parse", "HEAD"):
            return CommandResult(
                command_tuple,
                0,
                "after-sha\n" if self._committed else "before-sha\n",
                "",
            )
        if command_tuple == ("git", "branch", "--show-current"):
            return CommandResult(command_tuple, 0, "issue-7\n", "")
        if command_tuple[:3] == ("git", "status", "--porcelain"):
            stdout = "" if self._committed else " M src/feature.py\0"
            return CommandResult(command_tuple, 0, stdout, "")
        if command_tuple == ("git", "commit", "-m", "agent: implement"):
            self._committed = True
            return CommandResult(command_tuple, 0, "", "")
        if command_tuple[:2] == ("git", "mv"):
            source_path = Path(cwd) / command_tuple[2]
            target_path = Path(cwd) / command_tuple[3]
            if source_path.exists():
                target_path.parent.mkdir(parents=True, exist_ok=True)
                source_path.rename(target_path)
            return CommandResult(command_tuple, 0, "", "")
        if command_tuple == ("just", "lint") or is_bash_wrapped_verification_call(
            command, ("just", "lint")
        ):
            return CommandResult(command_tuple, 0, "", "")
        return CommandResult(command_tuple, 0, "", "")


def _tick_checklist_with_change_log(worktree_path: Path) -> None:
    """收尾 agent 的合规行为：勾上条目并追加一条完整 Change Log。"""
    prd_path = worktree_path / _PRD_RELATIVE_PATH
    prd_path.write_text(
        _prd_text(second_item_checked=True) + _CHANGE_LOG_BLOCK,
        encoding="utf-8",
    )


def _tick_checklist_without_change_log(worktree_path: Path) -> None:
    """收尾 agent 乱勾：勾满清单但不留 Change Log，门禁重跑必须挡回去。"""
    prd_path = worktree_path / _PRD_RELATIVE_PATH
    prd_path.write_text(_prd_text(second_item_checked=True), encoding="utf-8")


def _tick_checklist_and_touch_source(worktree_path: Path) -> None:
    """收尾 agent 越界：顺手改了一个 ``src/`` 源文件。"""
    _tick_checklist_with_change_log(worktree_path)
    (worktree_path / "src" / "feature.py").write_text("VALUE = 2\n", encoding="utf-8")


def _run_loop(worktree_path: Path, config: AppConfig, fake_runner: FakeProcessRunner):
    """Drive ``run_commit_with_diagnosis`` against the closeout fixture."""
    return run_commit_with_diagnosis(
        AgentExecutionRequest(
            selected_agent="claude",
            issue=_make_issue(),
            worktree_path=worktree_path,
            config=config,
            process_runner=fake_runner,
            before_sha="before-sha",
            expected_branch="issue-7",
            github_client=FakeGitHubClient(),
        )
    )


def test_closeout_repairs_unchecked_checklist_within_the_same_attempt(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """rv-1: 收尾成功后本轮直接继续发布，实现 Agent 只被调用一次。"""
    worktree_path = _write_fixture_worktree(tmp_path)
    fake_runner = _CloseoutScenarioRunner(worktree_path, _tick_checklist_with_change_log)

    with caplog.at_level(logging.INFO, logger="backend.core.use_cases.agent_runner_closeout"):
        result = _run_loop(worktree_path, _closeout_config(), fake_runner)

    assert len(fake_runner.agent_prompts) == 2
    assert "Finish the delivery closeout" in fake_runner.agent_prompts[1]
    assert all("Recovery attempt" not in prompt for prompt in fake_runner.agent_prompts)
    closeout_attempts = [
        attempt
        for attempt in result.attempt_results
        if attempt.failure_type == FailureType.DELIVERY_CLOSEOUT
    ]
    assert len(closeout_attempts) == 1
    assert closeout_attempts[0].recovered is True
    assert "item 2" in closeout_attempts[0].detail
    assert "收尾补记" in closeout_attempts[0].detail
    assert result.attempt_results[-1].failure_type == FailureType.SUCCESS
    assert "Starting Closeout Agent for Issue #7 (kind=checklist_unchecked, timeout=20s)." in (
        caplog.text
    )
    assert any(phase.name == "closeout" for phase in closeout_attempts[0].phase_durations)


def test_closeout_cannot_tick_items_without_passing_the_full_gate_chain(
    tmp_path: Path,
) -> None:
    """rv-2: 举不出证据的勾选被门禁链重跑挡回，PRD 还原为未勾并整轮升级。"""
    worktree_path = _write_fixture_worktree(tmp_path)
    fake_runner = _CloseoutScenarioRunner(worktree_path, _tick_checklist_without_change_log)

    with pytest.raises(MaxRetriesExceededError) as error_info:
        _run_loop(worktree_path, _closeout_config(max_recovery_attempts=0), fake_runner)

    prd_text = (worktree_path / _PRD_RELATIVE_PATH).read_text(encoding="utf-8")
    assert "- [ ] item 2" in prd_text
    assert not any(
        attempt.failure_type == FailureType.DELIVERY_CLOSEOUT
        for attempt in error_info.value.attempt_results
    )


def test_closeout_out_of_scope_source_edit_fails_the_closeout(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """rv-3: 收尾 pass 改了 ``src/`` 下的文件时判越界并升级，本轮不发布。"""
    worktree_path = _write_fixture_worktree(tmp_path)
    fake_runner = _CloseoutScenarioRunner(worktree_path, _tick_checklist_and_touch_source)

    with caplog.at_level(logging.WARNING, logger="backend.core.use_cases.run_agent_once"):
        with pytest.raises(MaxRetriesExceededError) as error_info:
            _run_loop(worktree_path, _closeout_config(max_recovery_attempts=0), fake_runner)

    assert "modified out-of-scope files" in caplog.text
    assert "src/feature.py" in caplog.text
    assert not any(
        attempt.failure_type == FailureType.DELIVERY_CLOSEOUT
        for attempt in error_info.value.attempt_results
    )
    # 越界写入本身不回滚（按设计交给完整重跑处理），但 PRD 编辑被撤销。
    prd_text = (worktree_path / _PRD_RELATIVE_PATH).read_text(encoding="utf-8")
    assert "- [ ] item 2" in prd_text


def test_closeout_layer_is_skipped_when_disabled(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """rv-5: ``closeout_agent_enabled=false`` 时行为与本层落地前一致。"""
    worktree_path = _write_fixture_worktree(tmp_path)
    fake_runner = _CloseoutScenarioRunner(worktree_path, _tick_checklist_with_change_log)

    with caplog.at_level(logging.INFO, logger="backend.core.use_cases.run_agent_once"):
        with pytest.raises(MaxRetriesExceededError) as error_info:
            _run_loop(
                worktree_path,
                _closeout_config(max_recovery_attempts=0, closeout_agent_enabled=False),
                fake_runner,
            )

    assert len(fake_runner.agent_prompts) == 1
    assert "Closeout Agent disabled for Issue #7" in caplog.text
    assert len(error_info.value.attempt_results) == 1
    assert error_info.value.attempt_results[0].failure_phase == "prd_delivery"
    assert not any(
        attempt.failure_type == FailureType.DELIVERY_CLOSEOUT
        for attempt in error_info.value.attempt_results
    )
    assert "PRD delivery check failed" in error_info.value.attempt_results[0].detail
    prd_text = (worktree_path / _PRD_RELATIVE_PATH).read_text(encoding="utf-8")
    assert "- [ ] item 2" in prd_text


def _rewrite_banner_with_change_log(worktree_path: Path) -> None:
    """收尾 agent 的合规横幅修复：只把 ⬜ 改成 🧍 并追加一条 Change Log，复选框不动。"""
    prd_path = worktree_path / _PRD_RELATIVE_PATH
    prd_text = prd_path.read_text(encoding="utf-8")
    prd_path.write_text(
        prd_text.replace(NOT_STARTED_BANNER, AWAITING_HUMAN_BANNER) + _CHANGE_LOG_BLOCK,
        encoding="utf-8",
    )


def test_banner_mismatch_is_repaired_by_a_banner_only_closeout(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """rv-3 收尾段：横幅不一致进收尾回合，指令只许改横幅并补 Change Log，修好即归档。

    执行侧条目全部完成、人审组 1 个空框、横幅却还是 ⬜：交付门禁抛
    ``ACCEPTANCE_BANNER_MISMATCH``，收尾 agent 只改横幅，门禁重跑通过后照常归档，
    人审空框原样留给人。
    """
    require_banner_aware_prd_skill()
    worktree_path = _write_fixture_worktree(tmp_path)
    (worktree_path / _PRD_RELATIVE_PATH).write_text(
        build_acceptance_prd(NOT_STARTED_BANNER, human_marks=(" ",)), encoding="utf-8"
    )
    fake_runner = _CloseoutScenarioRunner(worktree_path, _rewrite_banner_with_change_log)

    with caplog.at_level(logging.INFO, logger="backend.core.use_cases.agent_runner_closeout"):
        result = _run_loop(worktree_path, _closeout_config(), fake_runner)

    assert DeliveryGateFailureKind.ACCEPTANCE_BANNER_MISMATCH.is_closeout_eligible
    assert "kind=acceptance_banner_mismatch" in caplog.text
    assert len(fake_runner.agent_prompts) == 2
    closeout_prompt = fake_runner.agent_prompts[1]
    assert "Finish the delivery closeout" in closeout_prompt
    assert "the banner state is `not_started` but must be `awaiting_human`" in closeout_prompt
    assert "Change only that banner line" in closeout_prompt
    assert "Do not tick, untick, or rewrite any checklist item" in closeout_prompt
    assert "append one `## Change Log` entry recording the banner change" in closeout_prompt
    assert result.attempt_results[-1].failure_type == FailureType.SUCCESS
    archived_text = (worktree_path / "tasks" / "archive" / "example.md").read_text(encoding="utf-8")
    assert AWAITING_HUMAN_BANNER in archived_text
    assert "- [ ] decision 1: answered by a human" in archived_text
    assert not (worktree_path / _PRD_RELATIVE_PATH).exists()


def test_visual_evidence_closeout_uses_its_own_timeout() -> None:
    """rv-6: 视觉证据补采取视觉超时，其余取文本超时；两者按 None 回退。"""
    runner_config = RunnerConfig(
        timeout_seconds=100,
        fix_timeout_seconds=40,
        closeout_timeout_seconds=20,
        closeout_visual_timeout_seconds=90,
    )
    assert (
        runner_config.resolve_closeout_timeout_seconds(
            DeliveryGateFailureKind.FRONTEND_VISUAL_EVIDENCE_MISSING
        )
        == 90
    )
    assert (
        runner_config.resolve_closeout_timeout_seconds(DeliveryGateFailureKind.CHECKLIST_UNCHECKED)
        == 20
    )

    fallback_config = RunnerConfig(
        timeout_seconds=100,
        fix_timeout_seconds=40,
        closeout_timeout_seconds=None,
        closeout_visual_timeout_seconds=None,
    )
    assert (
        fallback_config.resolve_closeout_timeout_seconds(
            DeliveryGateFailureKind.FRONTEND_VISUAL_EVIDENCE_MISSING
        )
        == 40
    )

    bare_config = RunnerConfig(
        timeout_seconds=100,
        fix_timeout_seconds=None,
        closeout_timeout_seconds=None,
        closeout_visual_timeout_seconds=None,
    )
    assert (
        bare_config.resolve_closeout_timeout_seconds(DeliveryGateFailureKind.CHECKLIST_UNCHECKED)
        == 100
    )


@pytest.mark.parametrize("retries", [0, 1])
def test_substantive_gate_failures_never_reach_the_closeout_layer(
    tmp_path: Path, retries: int
) -> None:
    """rv-4: 真失败（此处为证据目录为空）不进收尾层，走既有整轮重跑。"""
    worktree_path = _write_fixture_worktree(tmp_path)
    prd_path = worktree_path / _PRD_RELATIVE_PATH
    prd_path.write_text(_prd_text(second_item_checked=True), encoding="utf-8")
    issue = IssueSummary(
        number=7,
        title="Closeout fixture",
        url="https://github.com/example/repo/issues/7",
        body="\n".join(
            [
                f"PRD path: `{_PRD_RELATIVE_PATH}`",
                "",
                "## Realistic Validation",
                "- [ ] 通过真实 CLI 入口执行并保存输出。",
            ]
        ),
        labels=("agent/ready",),
    )
    fake_runner = _CloseoutScenarioRunner(worktree_path, _tick_checklist_with_change_log)

    with pytest.raises(MaxRetriesExceededError) as error_info:
        run_commit_with_diagnosis(
            AgentExecutionRequest(
                selected_agent="claude",
                issue=issue,
                worktree_path=worktree_path,
                config=_closeout_config(max_recovery_attempts=retries),
                process_runner=fake_runner,
                before_sha="before-sha",
                expected_branch="issue-7",
                github_client=FakeGitHubClient(),
            )
        )

    assert len(fake_runner.agent_prompts) == retries + 1
    if retries:
        assert "先核对缺失或失效的验收证据" in fake_runner.agent_prompts[-1]
        assert "Prioritize the latest failed check" not in fake_runner.agent_prompts[-1]
    assert all("Finish the delivery closeout" not in prompt for prompt in fake_runner.agent_prompts)
    assert not any(
        attempt.failure_type == FailureType.DELIVERY_CLOSEOUT
        for attempt in error_info.value.attempt_results
    )


def test_summarize_closeout_changes_reports_the_actual_diff() -> None:
    """FR-12: 留痕以前后文本差异为准，删除条目不冒充勾选。"""
    before = CloseoutSnapshot(
        prd_text="\n".join(
            [
                "## Acceptance Checklist",
                "",
                "- [ ] ticked later",
                "- [ ] deleted later",
                "- [ ] still unchecked",
            ]
        ),
        evidence_file_names=("rv-1-old.txt",),
        changed_path_digests={},
    )
    after = CloseoutSnapshot(
        prd_text="\n".join(
            [
                "## Acceptance Checklist",
                "",
                "- [x] ticked later",
                "- [ ] still unchecked",
                "",
                "## Change Log",
                "",
                "### 收尾补记",
                "- 类型：验收状态更新",
            ]
        ),
        evidence_file_names=("rv-1-old.txt", "rv-2-new.png"),
        changed_path_digests={},
    )

    summary = summarize_closeout_changes(before, after)

    assert summary.checked_items == ("ticked later",)
    assert summary.resolved_items == ("deleted later",)
    assert summary.new_change_log_entries == ("收尾补记",)
    assert summary.added_evidence_files == ("rv-2-new.png",)
    detail = format_closeout_attempt_detail(summary)
    assert "ticked later" in detail
    assert "deleted later" in detail
    assert "rv-2-new.png" in detail
    # 汇总行是 attempt 历史表唯一显示的一行，必须点名而不只报数字。
    rollup_line = detail.splitlines()[-1]
    assert rollup_line.startswith("Closeout diff: ")
    assert "ticked later" in rollup_line
    assert "收尾补记" in rollup_line or "1 Change Log entry" in rollup_line


def test_find_closeout_scope_violations_only_flags_content_changes() -> None:
    """越界判定看内容摘要差异，而不是"出现在改动路径集合里"。"""
    allowed_scope = CloseoutAllowedScope(
        prd_paths=("tasks/pending/example.md", "tasks/archive/example.md"),
        evidence_dir=".iar/evidence",
    )
    before = CloseoutSnapshot(
        prd_text="",
        evidence_file_names=(),
        changed_path_digests={
            "src/feature.py": "aaa",
            "tasks/pending/example.md": "bbb",
        },
    )
    unchanged_source = CloseoutSnapshot(
        prd_text="",
        evidence_file_names=(),
        changed_path_digests={
            "src/feature.py": "aaa",
            "tasks/pending/example.md": "ccc",
            ".iar/evidence/rv-1.png": "ddd",
        },
    )
    assert find_closeout_scope_violations(before, unchanged_source, allowed_scope) == ()

    changed_source = CloseoutSnapshot(
        prd_text="",
        evidence_file_names=(),
        changed_path_digests={
            "src/feature.py": "zzz",
            "tasks/pending/example.md": "bbb",
        },
    )
    assert find_closeout_scope_violations(before, changed_source, allowed_scope) == (
        "src/feature.py",
    )


def test_build_closeout_allowed_scope_covers_the_archive_target() -> None:
    """允许集必须同时含 pending 与 archive 两个 PRD 路径。"""
    scope = build_closeout_allowed_scope(_make_issue(), _closeout_config())

    assert scope.prd_paths == (_PRD_RELATIVE_PATH, "tasks/archive/example.md")
    assert scope.allows("tasks/archive/example.md") is True
    # 收尾 pass 可在证据目录（含按任务子目录）内补证据。
    assert scope.allows("tasks/evidence/example/scripts/rv-1-oracle.py") is True
    assert scope.allows("src/feature.py") is False


def test_escalated_recovery_carries_the_rolled_back_closeout_record(
    tmp_path: Path,
) -> None:
    """收尾改动仍整体回滚，但明细要随升级交给下一次 attempt。

    回滚是安全属性（勾选门禁没有独立验证源，留着凭空的勾就成了既成事实），
    但"上轮收尾到底做了什么"是 runner 自行比对得出的事实，丢掉它只会让重跑
    从零猜起。实证：ai-assistant #53 的升级 prompt 里连"收尾已处理过 8 项"都看不到。
    """
    worktree_path = _write_fixture_worktree(tmp_path)
    fake_runner = _CloseoutScenarioRunner(worktree_path, _tick_checklist_without_change_log)

    with pytest.raises(MaxRetriesExceededError):
        _run_loop(worktree_path, _closeout_config(max_recovery_attempts=1), fake_runner)

    recovery_prompts = [
        prompt
        for prompt in fake_runner.agent_prompts
        if "A delivery-closeout pass already ran" in prompt
    ]
    assert recovery_prompts
    assert "item 2" in recovery_prompts[0]

    prd_text = (worktree_path / _PRD_RELATIVE_PATH).read_text(encoding="utf-8")
    assert "- [ ] item 2" in prd_text


@pytest.mark.parametrize("changed", [False, True, None])
def test_prd_recovery_switches_session_only_when_stalled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: bool | None
) -> None:
    """两轮清单相同，证据变化时继续原会话，无进展时换会话，第三次仍可成功。"""
    from backend.core.use_cases import run_agent_execution_loop as loop

    worktree_path = _write_fixture_worktree(tmp_path)
    sessions = []
    original_run = loop.run_agent_with_prompt_resilient
    monkeypatch.setattr(
        AgentExecutionRequest, "latest_implementation_session", lambda self: "prior"
    )

    def capture_session(*args, **kwargs):
        sessions.append(kwargs["resume_session_id"])
        return original_run(*args, **kwargs)

    monkeypatch.setattr(loop, "run_agent_with_prompt_resilient", capture_session)
    closeouts = 0

    def repair_on_third(path: Path) -> None:
        nonlocal closeouts
        closeouts += 1
        if closeouts == 3:
            _tick_checklist_with_change_log(path)

    runner = _CloseoutScenarioRunner(worktree_path, repair_on_third)
    if changed is not False:
        fingerprints = iter(["before", "after" if changed else None])
        monkeypatch.setattr(
            "backend.core.use_cases.agent_runner_attempt_recording.worktree_change_fingerprint",
            lambda *_: next(fingerprints),
        )
    result = _run_loop(worktree_path, _closeout_config(max_recovery_attempts=2), runner)
    assert result.attempt_results[-1].failure_type == FailureType.SUCCESS
    stalled = changed is False
    assert sessions == ["prior", None if stalled else "prior"]
    assert ("same PRD failure" in runner.agent_prompts[-2]) is stalled


def test_unconfirmed_implementation_returns_to_product_work(tmp_path, monkeypatch):
    """两轮实现未核实后，执行器仍收到具体产品缺口，第三轮通过原门禁。"""
    from backend.core.use_cases import agent_recovery_diagnosis

    worktree = _write_fixture_worktree(tmp_path)
    runner = _CloseoutScenarioRunner(worktree, _tick_checklist_with_change_log)
    checks = []

    def inspect(request, prompt, *, prepare=None):
        checks.append(prompt)
        if len(checks) <= 2:
            return 'UNKNOWN {"gap":"审查未接入发布","next":"检查发布调用点 --token abcsecret"}'
        return "src/feature.py"

    monkeypatch.setattr(agent_recovery_diagnosis, "readonly_supervisor", inspect)
    result = _run_loop(worktree, _closeout_config(max_recovery_attempts=2), runner)
    repairs = [prompt for prompt in runner.agent_prompts if "Repair GitHub" in prompt]
    assert len(repairs) == 2
    assert all('"gap"' in prompt and '"next"' in prompt for prompt in checks)
    for prompt in repairs:
        assert "审查未接入发布" in prompt and "检查发布调用点" in prompt
        assert "abcsecret" not in prompt
        assert "先补齐产品实现" in prompt
        assert "Prioritize the latest failed check" not in prompt
        assert "Inspect existing evidence first" not in prompt
        assert "First identify the exact failing command" not in prompt
    assert "same PRD failure" in repairs[-1]
    assert result.attempt_results[-1].failure_type == FailureType.SUCCESS
    assert all("审查未接入发布" not in attempt.detail for attempt in result.attempt_results)


@pytest.mark.parametrize("custom", [False, True])
def test_commit_policy_reaches_executor_and_readonly_recheck(tmp_path, monkeypatch, custom):
    """只换本机参数，核对实际调用、冻结记录、重新核实和新进程读取的定义。"""
    import json

    from backend.core.shared.models.product_identity import state_home
    from backend.core.use_cases import agent_recovery_diagnosis, agent_runner_factory
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    store = SqliteWorkflowRunStore(tmp_path / "steps.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    worktree = _write_fixture_worktree(tmp_path)
    runner = _CloseoutScenarioRunner(worktree, _tick_checklist_with_change_log)
    override = state_home() / "workflow-overrides" / "commit-stages.json"
    override.parent.mkdir(parents=True, exist_ok=True)
    policy = {
        "max_repairs": 1,
        "max_interruptions": 0,
        "fresh_session_after": 1,
        "stalled": "同一激活重新核对",
        "implementation": "先补齐真实导出入口",
    }
    settings = {
        "implement": {"recovery_policy": policy},
        "prd": {"implementation_instructions": "确认导出模块的生产调用点"},
    }
    if custom:
        override.write_text(json.dumps(settings), encoding="utf-8")
    inspections = []

    def inspect(request, prompt, *, prepare=None):
        inspections.append(prompt)
        if len(inspections) == 1:
            override.write_text(
                '{"prd":{"implementation_instructions":"下一次运行才生效"}}', encoding="utf-8"
            )
            return "UNKNOWN"
        return "src/feature.py"

    monkeypatch.setattr(agent_recovery_diagnosis, "readonly_supervisor", inspect)
    result = _run_loop(worktree, _closeout_config(max_recovery_attempts=3), runner)
    assert result.attempt_results[-1].failure_type == FailureType.SUCCESS
    assert len(inspections) == 3
    for prompt in inspections:
        assert ("确认导出模块的生产调用点" in prompt) is custom
        assert "下一次运行才生效" not in prompt and 'UNKNOWN {"gap"' in prompt
    (repair,) = [text for text in runner.agent_prompts if "Repair GitHub" in text]
    assert ("先补齐真实导出入口" in repair) is custom
    assert ("同一激活重新核对" in repair) is custom
    assert f"Recovery attempt: 1/{1 if custom else 3}" in repair
    (run,) = store.list_runs()
    steps = store.list_executions(run.run_id)
    assert all(step.inputs["max_interruptions"] == (0 if custom else 3) for step in steps)
    assert all(step.inputs["max_recovery_attempts"] == (1 if custom else 3) for step in steps)
    new_graph = agent_runner_factory.load_delivery_steps("commit")
    assert "下一次运行才生效" in new_graph.model_dump_json()
    assert "下一次运行才生效" not in run.frozen_definition.model_dump_json()


def test_stalled_prd_reaches_diagnosis_before_normal_budget(tmp_path, monkeypatch):
    """重复实现缺口在常规额度耗尽前进入诊断，具体线索随本轮交接。"""
    from backend.core.use_cases import agent_recovery_diagnosis as diagnosis
    from backend.core.shared.models.product_identity import state_home
    import json

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    path = state_home() / "workflow-overrides" / "commit-stages.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"implement": {"recovery_policy": {"diagnose_after": 2}}}), encoding="utf-8"
    )
    worktree = _write_fixture_worktree(tmp_path)
    runner = _CloseoutScenarioRunner(worktree, _tick_checklist_with_change_log)
    prompts = []

    def inspect(request, prompt, *, prepare=None):
        if "你是交付恢复诊断员" in prompt:
            prompts.append(prompt)
            return json.dumps(
                dict(action="human", reason="需确认", evidence="验收要求", next_action="复核")
            )
        return 'UNKNOWN {"gap":"审查未接入发布","next":"检查调用点"}'

    monkeypatch.setattr(diagnosis, "readonly_supervisor", inspect)
    with pytest.raises(diagnosis.HumanActionRequiredError) as caught:
        _run_loop(worktree, _closeout_config(max_recovery_attempts=5), runner)
    assert len(caught.value.attempt_results) == 2
    assert len(prompts) == 1 and "审查未接入发布" in prompts[0]
