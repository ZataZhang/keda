"""监控同步走真实入口，覆盖脱离快照的 failed/blocked Issue 的终态回写。"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.api.routes import agent_runner as routes
from backend.core.shared.interfaces.runner_console import RunRecord
from backend.core.shared.models.agent_runner import AppConfig, RepositoryRunContext
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from tests.conftest import FakeGitHubClient, FakeProcessRunner

REPO_ID = "fixture"


def _run_record(repo_path: Path, issue_number: int, started_at: str, outcome: str) -> RunRecord:
    return RunRecord(
        repo_id=REPO_ID,
        repo_path=str(repo_path),
        issue_number=issue_number,
        trigger="cli_daemon",
        agent="codex",
        outcome=outcome,
        error_summary=None,
        started_at=started_at,
        finished_at=started_at,
        duration_seconds=1,
    )


def _stale_started_at() -> str:
    """生成运行账本近期窗口内、但已超出监控补扫范围的起始时间。"""
    return (datetime.now(timezone.utc) - timedelta(days=9)).isoformat()


def _install_sync_dependencies(
    monkeypatch, store: SqliteConsoleStore, repo_path: Path, client: FakeGitHubClient
) -> None:
    monkeypatch.setattr(routes, "create_console_store", lambda: store)
    monkeypatch.setattr(
        routes,
        "resolve_repository_targets_with_diagnostics",
        lambda settings: (
            [
                RepositoryRunContext(
                    repo_id=REPO_ID,
                    display_name="Fixture",
                    repo_path=repo_path,
                    config=AppConfig(),
                )
            ],
            [],
        ),
    )
    monkeypatch.setattr(
        routes, "_get_monitoring_dependencies", lambda: (lambda _: client, FakeProcessRunner())
    )


def _outcomes_by_issue(store: SqliteConsoleStore, *issue_numbers: int) -> dict[int, list[str]]:
    """返回每个 Issue 全部运行记录的结果，最新写入的排在最前。"""
    records = store.list_runs_in_window(
        repo_id=REPO_ID,
        since_started_at="2000-01-01T00:00:00+00:00",
        before_started_at="2100-01-01T00:00:00+00:00",
    )
    outcomes: dict[int, list[str]] = {number: [] for number in issue_numbers}
    for record in records:
        if record.issue_number in outcomes:
            outcomes[record.issue_number].append(record.outcome)
    return outcomes


@pytest.mark.parametrize("previous_outcome", ["failed", "blocked"])
def test_sync_closes_dropped_issue_confirmed_closed_remotely(
    tmp_path, monkeypatch, previous_outcome
):
    """脱离快照的 Issue 经远端确认为已关闭后，账本最新记录应为 closed，且重复同步不追加。"""
    store = SqliteConsoleStore(tmp_path / "console.db")
    store.append_run(_run_record(tmp_path, 600, _stale_started_at(), previous_outcome))
    client = FakeGitHubClient()
    client.close_issue(600)
    _install_sync_dependencies(monkeypatch, store, tmp_path, client)

    routes._scan_repository_and_persist(REPO_ID)
    assert _outcomes_by_issue(store, 600)[600] == ["closed", previous_outcome]

    routes._scan_repository_and_persist(REPO_ID)
    assert _outcomes_by_issue(store, 600)[600] == ["closed", previous_outcome]


@pytest.mark.parametrize("remote_behaviour", ["still_open", "read_error"])
def test_sync_keeps_stale_failure_when_closure_not_confirmed(
    tmp_path, monkeypatch, remote_behaviour
):
    """远端仍开放或读取失败时不得改写终态，同步本身也不得失败。"""
    store = SqliteConsoleStore(tmp_path / "console.db")
    stale_started_at = _stale_started_at()
    store.append_run(_run_record(tmp_path, 600, stale_started_at, "failed"))
    store.append_run(_run_record(tmp_path, 601, stale_started_at, "blocked"))
    client = FakeGitHubClient()
    client.close_issue(601)
    if remote_behaviour == "read_error":
        client.set_get_issue_error(RuntimeError("github unavailable"))
    _install_sync_dependencies(monkeypatch, store, tmp_path, client)

    routes._scan_repository_and_persist(REPO_ID)

    assert _outcomes_by_issue(store, 600)[600] == ["failed"]
    assert _outcomes_by_issue(store, 601)[601] == (
        ["blocked"] if remote_behaviour == "read_error" else ["closed", "blocked"]
    )


def test_sync_ignores_settled_runs_of_dropped_issues(tmp_path, monkeypatch):
    """已成功收口的 Issue 即使脱离快照且远端关闭，也不追加多余记录。"""
    store = SqliteConsoleStore(tmp_path / "console.db")
    store.append_run(_run_record(tmp_path, 600, _stale_started_at(), "completed"))
    client = FakeGitHubClient()
    client.close_issue(600)
    _install_sync_dependencies(monkeypatch, store, tmp_path, client)

    routes._scan_repository_and_persist(REPO_ID)

    assert _outcomes_by_issue(store, 600)[600] == ["completed"]
    assert not any(call["method"] == "get_issue" for call in client.calls)
