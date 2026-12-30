"""看板暂缓原因与本轮重试时间的 SQLite 回放。"""

import json

import pytest

from backend.core.shared.interfaces.runner_console import PrdLifecycleEventRecord, RunRecord
from backend.core.use_cases.runtime_recovery_summary import runtime_recovery_summary
from tests.test_runtime_dashboard import (
    _iso,
    _issue,
    _seed_running_lifecycle,
    _seed_snapshot,
    _store,
    _summary,
)


@pytest.mark.parametrize(
    ("lease", "backoff", "expected", "reason"),
    [
        (10, 2, 10, "等待认领租约到期"),
        (2, 10, 10, "等待额度恢复"),
        (-3, -1, None, "GitHub API 限流"),
        (None, 3, 3, "等待额度恢复"),
        (None, None, None, "GitHub API 限流"),
    ],
)
def test_deferred_deadlines(tmp_path, lease, backoff, expected, reason):
    """只认同轮账本，不根据过期监控快照和默认 TTL 推断重试时间。"""
    store = _store(tmp_path)
    issue = _issue(7, labels=["agent/running"])
    issue["claim_holder"] = {
        "claim_started_at": _iso(-29),
        "lease_updated_at": _iso(-20),
        "lease_ttl_seconds": 3600,
    }
    _seed_snapshot(store, "keda", [issue], scanned_offset=-19)
    started = _seed_running_lifecycle(store, 7)
    error = "GitHub API rate limit exceeded; the Issue was deferred for a later poll."
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=7,
            trigger="console_run",
            agent="codex",
            outcome="deferred",
            error_summary=error,
            started_at=started,
            finished_at=_iso(-5),
            duration_seconds=1500,
        )
    )
    detail = {"error_summary": error}
    if backoff is not None:
        detail.update(failure_category="rate_limited", resume_at=_iso(backoff))
    if lease is not None:
        detail["lease_expires_at"] = _iso(lease)
    store.append_lifecycle_event(
        PrdLifecycleEventRecord(
            run_id="run-7",
            event_key="deferred",
            event_type="deferred",
            phase="none",
            actor="runner",
            occurred_at=_iso(-5),
            detail_json=json.dumps(detail),
        )
    )
    task = _summary(store, ["keda"]).tasks[0]
    assert task.status == "deferred"
    assert task.retry_at == (_iso(expected) if expected else None)
    summary = runtime_recovery_summary(task)
    assert summary["owner"] == "runner"
    assert summary["reason"].startswith("GitHub API 限流")
    assert reason in summary["reason"]
