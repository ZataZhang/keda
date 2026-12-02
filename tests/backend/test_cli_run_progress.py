"""CLI 进度流的阶段快照与动态心跳行为。"""

from __future__ import annotations

import time

from backend.api import cli_run_progress
from backend.core.shared.models.agent_runner_progress import RunProgressEvent


def test_progress_stream_emits_phase_heartbeat_and_terminal_next_action(monkeypatch) -> None:
    """心跳沿用最近的修复阶段，终态带发布结果和下一步动作。"""
    progress_payloads: list[dict[str, object]] = []
    monkeypatch.setattr(
        cli_run_progress,
        "emit_progress_event",
        lambda payload: progress_payloads.append(payload),
    )
    monkeypatch.setattr(cli_run_progress, "_HEARTBEAT_INTERVAL_SECONDS", 0.01)

    stream = cli_run_progress.RunProgressStream(target_issue=474)
    stream.start()
    stream.emit_lifecycle_event(
        RunProgressEvent(
            repo_id="example/repo",
            issue_number=474,
            lifecycle_event="fix_started",
            phase="fix",
            status="running",
            occurred_at="2026-12-01T00:00:00+00:00",
            detail="第 2 次自动修复处理中，无需人工介入",
        )
    )
    stream.emit_lifecycle_event(
        RunProgressEvent(
            repo_id="example/repo",
            issue_number=474,
            lifecycle_event="invocation_started",
            phase="fix",
            status="running",
            occurred_at="2026-12-01T00:00:00+00:00",
            detail="Fix Agent 正在修复检查失败",
        )
    )
    time.sleep(0.03)
    stream.emit_lifecycle_event(
        RunProgressEvent(
            repo_id="example/repo",
            issue_number=474,
            lifecycle_event="draft_pr_published",
            phase="draft_pr_published",
            status="completed",
            occurred_at="2026-12-01T00:00:01+00:00",
            detail="Draft PR 已创建并确认",
            next_action="等待 PR checks 或后台监督推进。",
        )
    )
    stream.emit_lifecycle_event(
        RunProgressEvent(
            repo_id="example/repo",
            issue_number=474,
            lifecycle_event="implementation_completed",
            phase="implementing",
            status="completed",
            occurred_at="2026-12-01T00:00:02+00:00",
        )
    )
    stream.finish(status="succeeded", exit_code=0)

    heartbeats = [payload for payload in progress_payloads if payload["event"] == "run.progress"]
    assert heartbeats
    heartbeat = heartbeats[0]
    assert heartbeat["schema_version"] == 1
    assert heartbeat["phase"] == "fix"
    assert isinstance(heartbeat["phase_elapsed_seconds"], int)
    assert "第 2 次自动修复" in str(heartbeat["message"])
    assert "无需人工介入" in str(heartbeat["detail"])
    completion = next(
        p for p in progress_payloads if p.get("lifecycle_event") == "implementation_completed"
    )
    assert completion["phase"] == "implementing"

    terminal = next(payload for payload in progress_payloads if payload["event"] == "run.finished")
    assert terminal["schema_version"] == 1
    assert terminal["phase"] == "draft_pr_published"
    assert terminal["message"] == "Draft PR 已发布"
    assert terminal["next_action"] == "等待 PR checks 或后台监督推进。"


def test_failed_run_does_not_reuse_published_success_action(monkeypatch) -> None:
    """发布后失败时，终态应提供失败处理提示。"""
    payloads: list[dict[str, object]] = []
    monkeypatch.setattr(cli_run_progress, "emit_progress_event", payloads.append)
    stream = cli_run_progress.RunProgressStream(target_issue=474)
    stream.start()
    stream.emit_lifecycle_event(
        RunProgressEvent(
            repo_id="example/repo",
            issue_number=474,
            lifecycle_event="draft_pr_published",
            phase="draft_pr_published",
            status="completed",
            occurred_at="2026-12-01T00:00:00+00:00",
            next_action="等待 PR checks。",
        )
    )
    stream.finish(status="failed", exit_code=1)
    assert payloads[-1]["needs_human"] is True
    assert "kc logs" in str(payloads[-1]["next_action"])
