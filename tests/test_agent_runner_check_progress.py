"""外部检查的精确重复、计时漂移和进展边界。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import CommandResult
from backend.core.use_cases.agent_runner_check_result import (
    CheckFailureHistory,
    assess_check_failure,
)
from backend.core.use_cases.model_benchmark.common import runner_fingerprint
from backend.core.use_cases.model_benchmark.replay_cases import SCENARIOS
from backend.core.use_cases.model_benchmark.replay_observer import Cell, observe

_DIAGNOSTIC = "FAILED tests/test_access.py::test_mode - assert 0o700 == 0o755\n"
_COMMAND = ("python", "-m", "pytest")


def _failure(seconds: str, diagnostic: str = _DIAGNOSTIC) -> CommandResult:
    return CommandResult(_COMMAND, 1, f"{diagnostic}1 failed in {seconds}s\n", "")


@pytest.mark.parametrize("phase", ["verification", "commit"])
def test_duration_only_keeps_raw_snapshots_until_third_failure(phase: str) -> None:
    history = CheckFailureHistory()
    checks = [_failure(seconds) for seconds in ("0.19", "0.20", "0.21")]
    assessments = [
        assess_check_failure(
            [check], worktree_fingerprint="same", history=history, position=(phase, index)
        )
        for index, check in enumerate(checks)
    ]
    assert len(history.snapshots) == 3
    assert assessments[0].directive is assessments[1].directive is None
    directive = assessments[2].directive
    assert directive and directive.block_type == "recovery_stalled"
    assert phase in directive.summary and "3 consecutive" in directive.summary
    assert "0.21s" in checks[2].stdout and "test_access" not in directive.summary


def test_command_exception_recognizes_pytest_footer_on_stderr() -> None:
    history = CheckFailureHistory()
    for attempt in range(3):
        stderr = _DIAGNOSTIC + f"=== 1 failed, 4 passed, 1 warning in 1.{attempt}0s ===\r\n"
        failure = subprocess.CalledProcessError(1, _COMMAND, stderr=stderr.encode())
        assessment = assess_check_failure(
            failure, worktree_fingerprint="same", history=history, position=("commit", attempt)
        )
        assert bool(assessment.directive) == (attempt == 2)


@pytest.mark.parametrize(
    "change",
    [
        "assertion",
        "case",
        "number",
        "stderr",
        "tree",
        "unknown",
        "command",
        "code",
        "other-failure",
        "phase",
        "gap",
        "same-attempt",
    ],
)
def test_progress_or_missing_identity_breaks_streak(change: str) -> None:
    history = CheckFailureHistory()
    for attempt in range(3):
        changing = attempt == 2
        diagnostic = _DIAGNOSTIC
        if changing and change == "case":
            diagnostic = diagnostic.replace("test_mode", "test_owner")
        if changing and change == "assertion":
            diagnostic = diagnostic.replace("0o700", "0o750")
        if changing and change == "number":
            diagnostic += "timeout after 8.27s\n"
        check = _failure(f"0.2{attempt}", diagnostic)
        command = ("pytest", "-x") if changing and change == "command" else check.command
        code = 2 if changing and change == "code" else check.return_code
        stderr = "retry failed" if changing and change == "stderr" else ""
        checks = [CommandResult(command, code, check.stdout, stderr)]
        if changing and change == "other-failure":
            checks.insert(0, CommandResult(("lint",), 1, "new problem", ""))
        tree = "changed" if changing and change == "tree" else "same"
        if change == "unknown" and attempt == 1:
            tree = None
        phase = "commit" if changing and change == "phase" else "verification"
        index = attempt + ({"gap": 1, "same-attempt": -1}.get(change, 0) if changing else 0)
        assessment = assess_check_failure(
            checks, worktree_fingerprint=tree, history=history, position=(phase, index)
        )
        assert assessment.directive is None


@pytest.mark.parametrize(
    "template",
    [
        "1 failed in 0.2{}s",
        _DIAGNOSTIC + "service failed in 0.2{}s",
        _DIAGNOSTIC + "1 failed in 0.2{}s\nother output",
        _DIAGNOSTIC + "assert delay == 0.2{}s\n1 failed in 0.11s",
        _DIAGNOSTIC + "1 failed in 0.2{}s remaining",
        _DIAGNOSTIC + "1 failed in 61.2{}s (0:01:55)",
        _DIAGNOSTIC + "1 failed in 4.2{}s (0:00:04)",
    ],
)
def test_untrusted_time_text_is_not_discarded(template: str) -> None:
    history = CheckFailureHistory()
    for attempt in range(4):
        check = CommandResult(_COMMAND, 1, template.format(attempt), "")
        assessment = assess_check_failure(
            [check],
            worktree_fingerprint="same",
            history=history,
            position=("verification", attempt),
        )
        assert assessment.directive is None


def test_explicit_human_instruction_precedes_stall_and_no_history_leaks() -> None:
    history = CheckFailureHistory()
    check = _failure("0.19")
    for attempt in range(2):
        assessment = assess_check_failure(
            [check],
            worktree_fingerprint="same",
            history=history,
            position=("verification", attempt),
        )
        assert bool(assessment.directive) == bool(attempt)
    directive = (
        'KEDACODE_CHECK_RESULT={"version":1,"disposition":"human_action_required","summary":"stop"}'
    )
    failure = CommandResult(_COMMAND, 1, check.stdout, directive)
    for attempt in range(2):
        assessment = assess_check_failure(
            [failure],
            worktree_fingerprint="same",
            history=history,
            position=("verification", attempt),
        )
        assert assessment.directive and assessment.directive.block_type == "human_action_required"
    assert (
        assess_check_failure(
            [check],
            worktree_fingerprint="same",
            history=CheckFailureHistory(),
            position=("verification", 0),
        ).directive
        is None
    )


def test_long_pytest_duration_and_multiple_commands_preserve_order() -> None:
    history = CheckFailureHistory()
    other = CommandResult(("lint",), 2, "", "error 12:31:09")
    for attempt in range(4):
        output = _DIAGNOSTIC + f"=== 2 failed, 6255 passed in 38{attempt}.01s (0:06:2{attempt}) ==="
        failure = CommandResult(_COMMAND, 1, output, "")
        ordered = [other, failure] if attempt == 0 else [failure, other]
        assessment = assess_check_failure(
            ordered, worktree_fingerprint="same", history=history, position=("commit", attempt)
        )
        assert bool(assessment.directive) == (attempt == 3)


@pytest.mark.skipif(os.name != "posix", reason="回放依赖 POSIX 进程组")
def test_claim_transfer_stops_before_another_agent_or_check(tmp_path: Path) -> None:
    """检查中撤销认领，即使下一轮会成功，也必须停止旧执行。"""
    scenario = next(case for case in SCENARIOS if case.name == "takeover")
    checkout = Path(__file__).resolve().parents[1]
    outcome = observe(Cell(tmp_path / "takeover", scenario, checkout, runner_fingerprint()))
    assert outcome["status"] == "PASS", outcome
    assert outcome["revoked_at_event"] is not None
    assert outcome["counts"]["agents"] == outcome["counts"]["total"] == 1
    assert outcome["counts"]["diagnoses"] == outcome["counts"]["pushes"] == 0
    assert not outcome["delivered"] and not outcome["remote"]["changed"]


@pytest.mark.parametrize("phase", ["verification", "commit"])
def test_only_structured_environment_failure_blocks(phase):
    def assess(text, code=1):
        return assess_check_failure(
            [CommandResult(_COMMAND, code, text, "")],
            worktree_fingerprint="same",
            history=CheckFailureHistory(),
            position=(phase, 1),
        ).directive

    assert assess("E   ValueError: Example 启动配置认证未配置。\nAssertionError") is None
    marker = 'KEDACODE_CHECK_RESULT={"version":1,"disposition":"human_action_required","failure_type":"environment_blocked","summary":"配置缺失"}'
    assert assess(marker).block_type == "environment_blocked"
    assert assess(marker, 0) is None
    assert assess(marker.replace('"version":1', '"version":2')) is None


def test_timing_budget_is_configurable():
    history = CheckFailureHistory(stalled_after=2)
    for attempt in (1, 2):
        assessment = assess_check_failure(
            [_failure(f"0.{attempt}0")],
            worktree_fingerprint="same",
            history=history,
            position=("verification", attempt),
        )
        assert bool(assessment.directive) == (attempt == 2)


def test_commit_repair_uses_exception_identity():
    from backend.core.use_cases.agent_runner_commit import MissingCommitRequestError
    from backend.core.use_cases.agent_runner_failure import is_recoverable_commit_request_error

    assert is_recoverable_commit_request_error(MissingCommitRequestError("本地化提示"))
    assert not is_recoverable_commit_request_error(
        RuntimeError("Commit request must be valid JSON.")
    )
