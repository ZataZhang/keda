"""本机状态直推单条刷新与活跃任务 ETag 条件轮询回归测试。"""

from __future__ import annotations

import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.core.shared.interfaces.runner_console import MonitorSettingsEntry
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.use_cases.active_issue_etag_poller import (
    ActiveIssueEtagPoller,
    ActiveIssueEtagTarget,
    collect_active_issue_targets,
)
from backend.core.use_cases.monitor_issue_refresh import (
    bind_monitor_issue_refresh_context,
    reset_monitor_issue_refresh_context,
    trigger_bound_monitor_issue_refresh,
)
from backend.core.use_cases.monitor_snapshots import (
    MonitorSyncCoordinator,
    MonitorSyncScheduler,
)
from backend.infrastructure.github_etag_probe import probe_github_issue_etag


def test_collect_active_issue_targets_filters_and_caps() -> None:
    """只筛选活跃监控标签，去重并遵守 max_targets 上限。"""
    repositories = [
        (
            "keda",
            {
                "issues": [
                    {"number": 1, "labels": ["agent/ready"]},
                    {"number": 2, "labels": ["agent/running"], "pr": {"number": 20}},
                    {"number": 2, "labels": ["agent/running"]},
                    {"number": 3, "labels": ["agent/supervising"], "pr": {"number": 30}},
                    {"number": 4, "labels": ["agent/supervising"]},
                ]
            },
        )
    ]
    targets = collect_active_issue_targets(repositories, max_targets=2)
    assert [(t.repo_id, t.issue_number, t.pr_number) for t in targets] == [
        ("keda", 2, 20),
        ("keda", 3, 30),
    ]


def test_active_etag_poller_skips_304_refreshes_200_and_isolates_errors() -> None:
    """304 不触发刷新，200 更新 ETag 并刷新，单条异常不阻断后续目标。"""
    refreshed: list[tuple[str, int]] = []
    calls: list[tuple[int, str | None]] = []

    def fake_probe(target: ActiveIssueEtagTarget, etag: str | None) -> tuple[bool, str | None]:
        calls.append((target.issue_number, etag))
        if target.issue_number == 10:
            if etag is None:
                return True, '"etag-10-v1"'
            return False, '"etag-10-v1"'
        if target.issue_number == 11:
            raise RuntimeError("network timeout")
        return True, '"etag-12-v2"'

    poller = ActiveIssueEtagPoller(
        conditional_probe=fake_probe,
        refresh_runner=lambda target: refreshed.append((target.repo_id, target.issue_number)),
    )
    targets = [
        ActiveIssueEtagTarget(repo_id="keda", issue_number=10),
        ActiveIssueEtagTarget(repo_id="keda", issue_number=11),
        ActiveIssueEtagTarget(repo_id="keda", issue_number=12),
    ]

    first = poller.poll_once(targets)
    assert (first.checked, first.not_modified, first.refreshed, first.errors) == (3, 0, 2, 1)
    assert poller.get_cached_etag("keda", 10) == '"etag-10-v1"'
    assert refreshed == [("keda", 10), ("keda", 12)]

    second = poller.poll_once([ActiveIssueEtagTarget(repo_id="keda", issue_number=10)])
    assert (second.checked, second.not_modified, second.refreshed, second.errors) == (1, 1, 0, 0)
    assert calls[-1] == (10, '"etag-10-v1"')
    assert poller.get_cached_etag("keda", 12) is None


def test_probe_github_issue_etag_parses_304_and_200() -> None:
    """ETag 探针正确发送 If-None-Match 并区分 304 与 200。"""
    recorded_commands: list[list[str]] = []

    def runner_304(cmd):
        recorded_commands.append(list(cmd))
        return 0, 'HTTP/2.0 304 Not Modified\r\nETag: "v1"\r\n\r\n', ""

    is_mod, etag = probe_github_issue_etag(
        "ZataZhang/keda", 569, etag='"v1"', command_runner=runner_304
    )
    assert is_mod is False
    assert etag == '"v1"'
    assert 'If-None-Match: "v1"' in recorded_commands[0]

    def runner_200(cmd):
        return 0, 'HTTP/2.0 200 OK\r\nETag: "v2"\r\n\r\n{"number": 569}', ""

    is_mod2, etag2 = probe_github_issue_etag(
        "ZataZhang/keda", 569, etag='"v1"', command_runner=runner_200
    )
    assert is_mod2 is True
    assert etag2 == '"v2"'

    with pytest.raises(RuntimeError, match="GitHub ETag probe failed"):
        probe_github_issue_etag(
            "ZataZhang/keda",
            569,
            command_runner=lambda _cmd: (1, "HTTP/2.0 500 Internal Server Error\r\n\r\n", "boom"),
        )


def test_trigger_bound_monitor_issue_refresh_safe_when_unbound_or_failing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未绑定时返回 False；已绑定时触发单条刷新，刷新异常不抛出。"""
    github_client = MagicMock()
    assert trigger_bound_monitor_issue_refresh(github_client, 569) is False

    fake_store = MagicMock()
    fake_store.save_monitor_issue_refresh = MagicMock()
    fake_store.monitor_issue_refresh_lock = MagicMock()
    token = bind_monitor_issue_refresh_context(
        store=fake_store,
        repo_id="keda",
        repo_path=tmp_path,
        config=AppConfig(),
    )
    try:
        called: list[int] = []
        monkeypatch.setattr(
            "backend.core.use_cases.monitor_issue_refresh.refresh_monitor_issue",
            lambda _s, _g, target: called.append(target.issue_number),
        )
        assert trigger_bound_monitor_issue_refresh(github_client, 569) is True
        assert called == [569]

        def _boom(*_args, **_kwargs):
            raise RuntimeError("transient error")

        monkeypatch.setattr(
            "backend.core.use_cases.monitor_issue_refresh.refresh_monitor_issue",
            _boom,
        )
        assert trigger_bound_monitor_issue_refresh(github_client, 569) is False
    finally:
        reset_monitor_issue_refresh_context(token)


def test_scheduler_runs_active_etag_poll_between_full_syncs() -> None:
    """MonitorSyncScheduler 在两次全仓扫描之间按短周期触发活跃任务轮询。"""
    poll_event = threading.Event()
    poll_count = 0

    def active_poll() -> None:
        nonlocal poll_count
        poll_count += 1
        if poll_count == 1:
            raise RuntimeError("transient poll error")
        poll_event.set()

    coordinator = MonitorSyncCoordinator(scan_runner=lambda _repo: None)
    scheduler = MonitorSyncScheduler(
        coordinator=coordinator,
        settings_reader=lambda: MonitorSettingsEntry(
            sync_enabled=True,
            sync_interval_seconds=60,
            updated_at="2026-12-09T00:00:00Z",
        ),
        repo_id_provider=lambda: ["keda"],
        active_poll_runner=active_poll,
        active_poll_interval_seconds=0.05,
    )
    scheduler.start()
    try:
        assert poll_event.wait(timeout=2.0)
        assert poll_count >= 2
    finally:
        scheduler.stop(timeout_seconds=2.0)
