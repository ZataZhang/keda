"""托管重启的退避预算与跨进程身份隔离。"""

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.shared.models.agent_runner import AppConfig
from backend.core.use_cases.agent_runner_stale_attempt import format_reconcile_marker
from tests.conftest import FakeGitHubClient
from tests.test_agent_runner_reconcile import (
    _reconcile_comments,
    _run_reconcile,
    _seed_remote_leased_claim,
)


@pytest.mark.parametrize("case", ["stopped", "killed", "expired", "reused_pid", "other_repo"])
def test_only_managed_stop_preserves_budget(tmp_path, monkeypatch, case):
    """历史已超限时只放行同仓同代、有效租约内的正常停止。"""
    from types import SimpleNamespace

    from backend.core.use_cases import agent_runner_factory

    config = AppConfig()
    github = FakeGitHubClient()
    start = datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    _seed_remote_leased_claim(github, config, lease_updated_at=start, machine_id="here")
    for seq in range(1, config.runner.max_recovery_attempts + 1):
        github.comment_issue(
            7, "## Stale Attempt Reconciled\n" + format_reconcile_marker(f"{seq:016x}", seq)
        )
    record = SimpleNamespace(
        pid=987654,
        repo_id="other" if case == "other_repo" else "repo",
        kind="daemon",
        status="killed" if case == "killed" else "stopped",
        started_at=(start + timedelta(seconds=1 if case == "reused_pid" else -1)).isoformat(),
        stopped_at=(start + timedelta(seconds=601 if case == "expired" else 20)).isoformat(),
    )
    monkeypatch.setattr(
        agent_runner_factory,
        "create_process_supervisor",
        lambda: SimpleNamespace(list_processes=lambda: [record]),
    )
    outcomes = _run_reconcile(
        tmp_path,
        github,
        config,
        machine_id="here",
        repo_id="repo",
        now=start + timedelta(hours=1),
        pid_alive=lambda _: False,
    )
    assert len(outcomes) == 1
    expected = config.labels.ready if case == "stopped" else config.labels.failed
    assert expected in github.get_issue(7).labels
    marker = _reconcile_comments(github)[-1]
    assert ('seq="0"' in marker) == (case == "stopped")
    assert ("managed_stop" in marker) == (case == "stopped")
