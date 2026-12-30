"""运行失败执行器诊断的单元测试。"""

from __future__ import annotations

import json

from backend.core.shared.interfaces.runner_console import InvocationEventRecord
from backend.core.use_cases.runtime_failure_diagnosis import diagnose_runtime_failure


def _invocation_events(
    *, phase: str, executor: str, outcome: str, invocation_id: str, minute: int
) -> tuple[InvocationEventRecord, InvocationEventRecord]:
    """构造一组带完成事件的调用账本行。"""
    started_at = f"2026-11-17T10:{minute:02d}:00+00:00"
    finished_at = f"2026-11-17T10:{minute:02d}:30+00:00"
    shared = {
        "run_id": "keda#issue-12#run-1",
        "invocation_id": invocation_id,
        "repo_id": "keda",
        "issue_number": 12,
        "phase": phase,
        "role": "reviewer",
        "agent": executor,
    }
    return (
        InvocationEventRecord(
            **shared,
            event_key=f"{invocation_id}:started",
            event_type="invocation_started",
            occurred_at=started_at,
            detail_json="{}",
        ),
        InvocationEventRecord(
            **shared,
            event_key=f"{invocation_id}:finished",
            event_type="invocation_finished",
            occurred_at=finished_at,
            detail_json=json.dumps({"outcome": outcome}),
        ),
    )


def test_diagnose_latest_failed_executor_and_reason() -> None:
    """诊断选最近的失败阶段，保留该阶段已失败的执行器与具体错误。"""
    events = [
        *_invocation_events(
            phase="implementation",
            executor="codex",
            outcome="ok",
            invocation_id="impl",
            minute=1,
        ),
        *_invocation_events(
            phase="review",
            executor="claude",
            outcome="error",
            invocation_id="review-1",
            minute=2,
        ),
        *_invocation_events(
            phase="review",
            executor="codex",
            outcome="timeout",
            invocation_id="review-2",
            minute=3,
        ),
    ]

    diagnosis = diagnose_runtime_failure(
        started_at="2026-11-17T10:00:00+00:00",
        finished_at="2026-11-17T10:05:00+00:00",
        outcome="failed",
        error_summary="review request timed out after provider capacity was exhausted",
        run_agent="codex",
        invocation_events=events,
    )

    assert diagnosis is not None
    assert diagnosis.stage == "review"
    assert diagnosis.executor == "codex"
    assert diagnosis.failed_executors == ("claude", "codex")
    assert "调用超时" in diagnosis.reason
    assert "provider 额度耗尽或请求被限流" not in diagnosis.reason
    assert "review request timed out" in diagnosis.reason


def test_successful_last_invocation_does_not_misdiagnose_run_failure() -> None:
    """Agent 成功返回后被确定性门禁拦截时，不提供切换执行器入口。"""
    events = _invocation_events(
        phase="verification",
        executor="claude",
        outcome="ok",
        invocation_id="verify",
        minute=2,
    )

    diagnosis = diagnose_runtime_failure(
        started_at="2026-11-17T10:00:00+00:00",
        finished_at="2026-11-17T10:05:00+00:00",
        outcome="failed",
        error_summary="verification command returned status 1",
        run_agent="codex",
        invocation_events=events,
    )

    assert diagnosis is None


def test_invocation_text_cannot_override_category():
    from backend.core.use_cases.runtime_failure_diagnosis import _describe_failure_cause

    assert "返回失败状态" in _describe_failure_cause("HTTP 404: model not found; quota", "failed")
    assert "执行器不可用" in _describe_failure_cause("任意提示", "error", "agent_unavailable")


def test_recovery_owner_ignores_quoted_diagnostics():
    from dataclasses import replace
    from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
    from backend.core.use_cases.runtime_recovery_summary import runtime_recovery_summary

    failed = RuntimeTask(
        "example",
        1,
        status=RuntimeTaskStatus.FAILED,
        last_error_summary="执行中断示例 PRD.md 认证未配置",
    )
    assert runtime_recovery_summary(failed)["owner"] == "unknown"
    for kind in ("environment_blocked", "stale_attempt"):
        assert (
            runtime_recovery_summary(
                replace(failed, failure_type=kind, last_error_summary="localized")
            )["owner"]
            == "human"
        )


def test_localized_failure_and_reconciliation_preserve_diagnostics():
    from backend.core.use_cases.agent_runner_events import parse_latest_failure
    from backend.core.use_cases.agent_runner_stale_attempt import (
        StaleAttemptDecision,
        StaleAttemptDisposition,
        StaleAttemptReport,
        format_stale_attempt_comment,
    )

    failure = "## 执行失败\n<!-- kc:failure v=1 type=environment_blocked -->\n报错"
    assert parse_latest_failure([failure]).failure_type == "environment_blocked"
    report = StaleAttemptReport(
        1,
        None,
        StaleAttemptDecision(StaleAttemptDisposition.FAIL, "新提示", ()),
        "afe75f30816e47a8",
        1,
        "remote_lease_expired",
    )
    comment = (
        format_stale_attempt_comment(report)
        .replace("Stale Attempt Reconciled", "恢复结果")
        .replace("| Disposition |", "| 处置 |")
    )
    diagnostic = parse_latest_failure([failure, comment])
    assert diagnostic.failure_type == "stale_attempt" and "租约过期" in diagnostic.summary
