"""验证本机 daemon 即时唤醒与工作流状态切换同步本地监控快照。"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.use_cases.agent_runner_workflow import transition_issue_workflow_state
from backend.core.use_cases.daemon_single_instance import (
    consume_daemon_wakeup,
    daemon_lock_path,
    daemon_wakeup_path,
    request_daemon_wakeup,
)
from backend.core.use_cases.monitor_issue_refresh import (
    bind_monitor_issue_refresh_context,
    reset_monitor_issue_refresh_context,
)
from backend.core.use_cases.run_agent_daemon import _sleep_until_next_poll
from backend.infrastructure.persistence.console_store import SqliteConsoleStore


def test_request_and_consume_daemon_wakeup_for_live_owner(tmp_path: Path, monkeypatch) -> None:
    """本机有存活 daemon 时写入 .wakeup 并尝试发 SIGUSR1；无属主时不写文件。"""
    lock_dir = tmp_path / "daemon-locks"
    lock_dir.mkdir(parents=True)
    # 无锁文件时返回 False 且不残留 wakeup 文件
    assert request_daemon_wakeup(lock_dir, "ai-assistant") is False
    assert not daemon_wakeup_path(lock_dir, "ai-assistant").exists()

    # 写入一个不同 PID 的存活锁（用父进程 PID 保证 != os.getpid() 且存活）
    parent_pid = os.getppid()
    daemon_lock_path(lock_dir, "ai-assistant").write_text(f"{parent_pid}\n", encoding="utf-8")
    sent_signals: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: sent_signals.append((pid, sig)))

    assert request_daemon_wakeup(lock_dir, "ai-assistant") is True
    assert daemon_wakeup_path(lock_dir, "ai-assistant").is_file()
    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is not None:
        assert (parent_pid, sigusr1) in sent_signals

    woken_repos = consume_daemon_wakeup(lock_dir, ["ai-assistant", "other-repo"])
    assert woken_repos == ["ai-assistant"]
    assert not daemon_wakeup_path(lock_dir, "ai-assistant").exists()
    assert consume_daemon_wakeup(lock_dir, ["ai-assistant"]) == []


def test_sleep_until_next_poll_wakes_immediately_on_event(tmp_path: Path) -> None:
    """空闲 480s 休眠期间收到唤醒事件应在远小于 1s 内返回 True。"""
    wake_event = threading.Event()
    lock_dir = tmp_path / "daemon-locks"
    lock_dir.mkdir(parents=True)

    timer = threading.Timer(0.05, wake_event.set)
    timer.start()
    started = time.monotonic()
    try:
        woken = _sleep_until_next_poll(
            sleep_seconds=480,
            wake_event=wake_event,
            lock_dir=lock_dir,
            repo_ids=["ai-assistant"],
        )
    finally:
        timer.cancel()

    elapsed = time.monotonic() - started
    assert woken is True
    assert elapsed < 1.0
    assert not wake_event.is_set()


def test_sleep_until_next_poll_wakes_immediately_on_pending_wakeup_file(tmp_path: Path) -> None:
    """进入 sleep 前已有 .wakeup 文件时立刻消费并返回 True，不进入休眠。"""
    lock_dir = tmp_path / "daemon-locks"
    lock_dir.mkdir(parents=True)
    daemon_wakeup_path(lock_dir, "ai-assistant").write_text("1\n", encoding="utf-8")

    started = time.monotonic()
    woken = _sleep_until_next_poll(
        sleep_seconds=480,
        wake_event=threading.Event(),
        lock_dir=lock_dir,
        repo_ids=["ai-assistant"],
    )
    elapsed = time.monotonic() - started
    assert woken is True
    assert elapsed < 0.5
    assert not daemon_wakeup_path(lock_dir, "ai-assistant").exists()


def test_transition_issue_workflow_state_syncs_local_monitor_card(tmp_path: Path) -> None:
    """工作流切到 agent/running 时应自动写入本地 monitor_issue_refresh 并推进 revision。"""
    console_store = SqliteConsoleStore(tmp_path / "console.db")
    config = AppConfig()
    initial_issue = IssueSummary(
        number=157,
        title="[Feature] 支持提取 Word 附件内容",
        body="test body",
        labels=[config.labels.ready, "priority/P2"],
        state="OPEN",
        url="https://github.com/example/repo/issues/157",
    )
    fake_github_client = MagicMock()
    fake_github_client.get_issue.return_value = initial_issue

    revision_before = console_store.monitor_issue_refresh_revision()
    binding_token = bind_monitor_issue_refresh_context(
        store=console_store,
        repo_id="ai-assistant",
        repo_path=tmp_path,
        config=config,
    )
    try:
        succeeded, updated_labels = transition_issue_workflow_state(
            fake_github_client,
            157,
            config,
            config.labels.running,
        )
    finally:
        reset_monitor_issue_refresh_context(binding_token)

    assert succeeded is True
    assert config.labels.running in updated_labels
    assert config.labels.ready not in updated_labels
    # 确认没有额外再调第二次 get_issue
    assert fake_github_client.get_issue.call_count == 1
    assert console_store.monitor_issue_refresh_revision() != revision_before
    saved_refresh = console_store.get_monitor_issue_refresh("ai-assistant", 157)
    assert saved_refresh is not None
    saved_payload = json.loads(saved_refresh.payload_json)
    assert config.labels.running in saved_payload["issue"]["labels"]
    assert saved_payload["issue"]["primary_label"] == config.labels.running
