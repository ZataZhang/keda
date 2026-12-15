"""主 daemon 直接推进 Autopilot 合并队列的回归测试（rv-5）。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import AppConfig, RepositoryRunContext
from backend.core.use_cases.agent_daemon_loops import DaemonMergeQueueStage
from tests.conftest import FakeGitHubClient
from tests.test_agent_runner_orchestrate import _preflight_ok_runner

REPO_ID = "keda-test"


def _run_daemon_polls(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    merge_queue_stage: DaemonMergeQueueStage | None,
    poll_rounds: int = 1,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """驱动真实 daemon 循环，记录合并队列处理和结果落账参数。"""
    import backend.core.use_cases.run_agent_daemon as daemon_module

    process_calls: list[dict[str, object]] = []
    record_calls: list[dict[str, object]] = []
    monkeypatch.setattr(daemon_module, "process_prd_rework_issues", lambda **_kwargs: None)
    monkeypatch.setattr(daemon_module, "run_once", lambda **_kwargs: 0)

    def _process_merge_queue(**kwargs: object) -> tuple[int, list[object]]:
        process_calls.append(kwargs)
        return 0, []

    monkeypatch.setattr(daemon_module, "process_merge_queue", _process_merge_queue)
    monkeypatch.setattr(
        daemon_module,
        "record_merge_queue_outcomes",
        lambda **kwargs: record_calls.append(kwargs),
    )
    poll_count = 0

    def _drive_polls(_seconds: float) -> None:
        nonlocal poll_count
        poll_count += 1
        if poll_count >= poll_rounds:
            raise KeyboardInterrupt

    monkeypatch.setattr(daemon_module.time, "sleep", _drive_polls)
    context = RepositoryRunContext(
        repo_id=REPO_ID,
        display_name="Keda Test",
        repo_path=tmp_path,
        config=AppConfig(),
    )
    with pytest.raises(KeyboardInterrupt):
        daemon_module.run_agent_daemon(
            contexts=[context],
            interval=1,
            agent="auto",
            process_runner=_preflight_ok_runner(),
            github_client_factory=lambda repo_path: FakeGitHubClient(),
            merge_queue_stage=merge_queue_stage,
        )
    return process_calls, record_calls


def test_daemon_directly_processes_merge_queue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    process_calls, record_calls = _run_daemon_polls(
        monkeypatch,
        tmp_path,
        merge_queue_stage=DaemonMergeQueueStage(interval_seconds=0),
    )

    assert len(process_calls) == 1
    assert process_calls[0]["repo_id"] == REPO_ID
    assert process_calls[0]["supervisor_agent"] == "auto"
    assert len(record_calls) == 1


def test_daemon_merge_queue_respects_interval(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    process_calls, record_calls = _run_daemon_polls(
        monkeypatch,
        tmp_path,
        merge_queue_stage=DaemonMergeQueueStage(interval_seconds=3600),
        poll_rounds=3,
    )

    assert len(process_calls) == 1
    assert len(record_calls) == 1


def test_daemon_without_merge_queue_stage_does_not_process(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _run_daemon_polls(monkeypatch, tmp_path, merge_queue_stage=None) == ([], [])


def test_ci_resume_shares_interval_and_does_not_block_merge_queue(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """普通发布的 CI 接续失败不影响合并队列，也不会每轮重试。"""
    from unittest.mock import Mock

    from backend.core.use_cases.supervisor_ci_resume import SupervisorCiResume

    resume = Mock(side_effect=RuntimeError("temporary outage"))
    monkeypatch.setattr(SupervisorCiResume, "schedule", resume)
    process_calls, _ = _run_daemon_polls(
        monkeypatch,
        tmp_path,
        merge_queue_stage=DaemonMergeQueueStage(interval_seconds=3600),
        poll_rounds=3,
    )
    resume.assert_called_once()
    assert len(process_calls) == 1
