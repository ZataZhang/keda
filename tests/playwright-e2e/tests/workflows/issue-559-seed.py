"""为 Issue 559 的真实 Console 验证写入隔离快照与运行账本。"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.core.shared.interfaces.runner_console import PrdLifecycleRunRecord, RunRecord
from backend.core.use_cases.monitor_snapshots import (
    persist_monitoring_result,
    update_monitor_settings,
)
from backend.infrastructure.persistence.console_store import SqliteConsoleStore

database_path, repository_path = map(Path, sys.argv[1:3])
now = datetime.now(timezone.utc).replace(microsecond=0)


def _timestamp(minutes_ago: int) -> str:
    """返回相对于夹具创建时刻的 UTC 时间。"""
    return (now - timedelta(minutes=minutes_ago)).isoformat()


def _issue(number: int, title: str, label: str) -> dict:
    """构建已有监控快照中的任务。"""
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/fixture/keda/issues/{number}",
        "labels": [label],
        "state": "OPEN",
        "primary_label": label,
    }


target_issue = _issue(559, "Xray - before sync", "agent/blocked")
target_issue["pr"] = {
    "number": 777,
    "url": "https://github.com/fixture/keda/pull/777",
    "is_draft": True,
}
snapshot = {
    "repo_id": "fixture",
    "display_name": "fixture",
    "issues": [
        target_issue,
        _issue(561, "Yankee - running older", "agent/running"),
        _issue(560, "Zulu - running newer", "agent/running"),
    ],
    "tracked_issues": [],
    "labels": {
        "ready": "agent/ready",
        "running": "agent/running",
        "blocked": "agent/blocked",
        "failed": "agent/failed",
    },
    "scanned_at": _timestamp(180),
}
store = SqliteConsoleStore(database_path)
assert persist_monitoring_result(store, {"repositories": [snapshot]}).ok
update_monitor_settings(store, sync_enabled=False, sync_interval_seconds=300)

for number, started_minutes_ago in ((560, 10), (561, 20)):
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id=f"fixture-{number}",
            repo_id="fixture",
            prd_path="",
            issue_number=number,
            trigger="cli_run",
            started_at=_timestamp(started_minutes_ago),
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )

for number, title, start, end, outcome in (
    (562, "Bravo - older start later finish", 120, 5, "failed"),
    (563, "Alpha - newer start earlier finish", 30, 20, "failed"),
):
    store.append_run(
        RunRecord(
            repo_id="fixture",
            repo_path=str(repository_path),
            issue_number=number,
            trigger="cli_run",
            agent="codex",
            outcome=outcome,
            error_summary=None,
            started_at=_timestamp(start),
            finished_at=_timestamp(end),
            duration_seconds=(start - end) * 60,
            issue_title=title,
            issue_url=f"https://github.com/fixture/keda/issues/{number}",
        )
    )
