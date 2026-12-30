"""PR 监督阶段接续已结束实现运行的 SQLite 与 HTTP 回归测试。"""

import json

import pytest

from backend.core.shared.interfaces.runner_console import (
    PrdLifecycleEventRecord,
    PrdLifecycleRunRecord,
    RunRecord,
)
from backend.core.use_cases.monitor_snapshots import record_monitor_sync_failure
from tests.test_runtime_dashboard import (
    _append_invocation,
    _iso,
    _issue,
    _runtime_payload,
    _seed_snapshot,
    _store,
    _summary,
)


@pytest.mark.parametrize(
    "scenario",
    [
        (-100, False, "repair_pr_branch", "running"),
        (-90, False, "repair_pr_branch", "running"),
        (-101, False, "repair_pr_branch", "unknown"),
        (-100, True, "repair_pr_branch", "unknown"),
        (-100, False, "wait_for_checks", "waiting"),
        (-100, False, "wait_for_checks", "waiting", "SUCCESS"),
        (-100, False, "ci_recheck_started", "waiting", "SUCCESS"),
    ],
)
def test_supervision_continues_after_implementation_finishes(
    tmp_path, monkeypatch, scenario
) -> None:
    """真实 SQLite 与 HTTP 路由覆盖实现结束后继续监督修复及终态边界。"""
    review_offset, terminal, action, expected_status = scenario[:4]
    checks_state = scenario[4] if len(scenario) > 4 else None
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.routes import agent_runner_console_runtime as runtime_routes

    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [
            _issue(
                7,
                labels=["agent/supervising"],
                timeline=[
                    {"phase": "post_pr_supervisor", "action": action, "checks_state": checks_state}
                ],
            )
        ],
    )
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=7,
            trigger="console_run",
            agent="mcode",
            outcome="completed",
            error_summary=None,
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200,
            invocation_run_id="implementation-run",
        )
    )
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id="lifecycle",
            repo_id="keda",
            issue_number=7,
            prd_path="",
            trigger="console_run",
            started_at=_iso(-120),
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )
    lifecycle_events = [("started", -120), ("implementation_completed", review_offset)]
    if terminal:
        lifecycle_events.append(("failed", -80))
    for event_type, offset in lifecycle_events:
        store.append_lifecycle_event(
            PrdLifecycleEventRecord(
                run_id="lifecycle",
                event_key=event_type,
                event_type=event_type,
                phase="failed" if event_type == "failed" else "reviewing",
                occurred_at=_iso(offset),
                actor="runner",
                detail_json=json.dumps({"invocation_run": "implementation-run"}),
            )
        )
    _append_invocation(
        store,
        issue_number=7,
        invocation_id="repair",
        phase="supervisor_repair",
        started_at=_iso(-70),
        finished_at=None,
    )
    task = _summary(store, ["keda"]).tasks[0]
    assert task.status.value == expected_status
    if expected_status == "running":
        assert task.finished_at is None
        assert task.started_at == _iso(review_offset)
        assert task.invocation_run_id is None
        assert task.last_outcome is None
        assert task.agent is None
        assert task.unclosed_invocation_executor == "codex"
        assert task.pipeline_stage == "fix"
        assert "监督或修复" in task.status_reason
    else:
        assert task.finished_at == _iso(-80 if terminal else -100)
        assert task.unclosed_invocation_executor is None

    monkeypatch.setattr(runtime_routes, "_enabled_repo_ids", lambda: ["keda"])
    monkeypatch.setattr(runtime_routes, "create_console_store", lambda: store)
    monkeypatch.setattr(runtime_routes, "_repository_paths", dict)
    runtime_app = FastAPI()
    runtime_app.include_router(runtime_routes.router)
    with TestClient(runtime_app) as client:
        response = client.get("/agent-runner/console/runtime/tasks")
    assert response.status_code == 200
    http_task = response.json()["tasks"][0]
    assert http_task["status"] == expected_status
    if expected_status == "waiting":
        if checks_state == "SUCCESS":
            assert http_task["waiting_reason"] == "ci_recheck"
            assert http_task["recovery_summary"]["owner"] == "runner"
            assert http_task["status_reason"] == "CI 已通过，等待监督复核"
        else:
            assert http_task["waiting_reason"] == "ci"
            assert http_task["recovery_summary"]["owner"] == "ci"
    assert http_task["finished_at"] == task.finished_at
    assert http_task["unclosed_invocation_executor"] == task.unclosed_invocation_executor


def test_repository_sync_failure_preserves_supervision_and_real_defer(
    tmp_path, monkeypatch
) -> None:
    """同仓扫描失败只提示快照过期，保留监督等待、未知状态和实际暂缓的区别。"""
    store = _store(tmp_path)
    issues = [
        _issue(10, labels=["agent/supervising"], timeline=[{"action": "repair_pr_branch"}]),
        _issue(11, labels=["agent/running"]),
        _issue(12, labels=[]),
        _issue(13, labels=["agent/supervising"], timeline=[{"action": "wait_for_checks"}]),
    ]
    _seed_snapshot(store, "keda", issues, scanned_offset=-30)
    scan_error = "标签 agent/waiting：HTTP 404"
    assert record_monitor_sync_failure(store, repo_id="keda", reason=scan_error)
    for number, outcome in [(10, "completed"), (11, "deferred"), (13, "completed")]:
        store.append_run(
            RunRecord(
                repo_id="keda",
                repo_path="/tmp/keda",
                issue_number=number,
                trigger="cli_daemon",
                agent="codex",
                outcome=outcome,
                error_summary="API budget" if outcome == "deferred" else None,
                started_at=_iso(-60),
                finished_at=_iso(-10),
                duration_seconds=3000,
            )
        )
    tasks = {
        task["issue_number"]: task for task in _runtime_payload(tmp_path, monkeypatch)["tasks"]
    }
    assert tasks[10]["status"] == "waiting"
    assert tasks[10]["waiting_reason"] == "supervisor"
    assert tasks[10]["last_outcome"] == "completed"
    assert tasks[10]["sync_error"] == scan_error
    assert tasks[11]["status"] == "deferred"
    assert tasks[11]["sync_error"] == "API budget"
    assert tasks[12]["status"] == "unknown"
    assert tasks[13]["waiting_reason"] == "ci"
    _seed_snapshot(store, "keda", issues)
    assert all(task.sync_error != scan_error for task in _summary(store, ["keda"]).tasks)


def test_budget_and_implementation_revision_survive_snapshot(tmp_path, monkeypatch):
    """列表由同一轮快照给出监督预算和历史提交，不能把新 PR 当作上次成功。"""
    store = _store(tmp_path)
    issue = _issue(
        7,
        labels=["agent/blocked"],
        timeline=[
            {"phase": "implementation_complete", "head_sha": "a" * 40},
            {"phase": "post_pr_supervisor", "action": "request_human_input", "head_sha": "b" * 40},
        ],
    )
    issue.update(repair_used=2, repair_limit=2, pr={"number": 71, "head_sha": "b" * 40})
    _seed_snapshot(store, "keda", [issue])
    row = _runtime_payload(tmp_path, monkeypatch)["tasks"][0]
    assert row["implementation_head"] == "a" * 40
    assert row["head_sha"] == "b" * 40
    assert "2/2" in row["recovery_summary"]["reason"]


@pytest.mark.parametrize("offset", [-2, -1, 0])
def test_issue_refresh_only_supersedes_older_repo_failure(tmp_path, monkeypatch, offset):
    """同仓两条阻塞，只解除已在故障后单独刷新的卡片，保留历史诊断。"""
    from datetime import datetime

    from backend.core.shared.interfaces.runner_console import MonitorIssueRefresh

    store = _store(tmp_path)
    issues = [
        dict(_issue(number, labels=["agent/blocked"]), latest_failure_summary="旧材料不一致")
        for number in (375, 385)
    ]
    _seed_snapshot(store, "keda", issues, scanned_offset=-10)
    assert record_monitor_sync_failure(store, repo_id="keda", reason="预算暂停", failed_at=_iso(-1))
    refreshed = dict(issues[0], state="closed", primary_label="agent/blocked")
    store.save_monitor_issue_refresh(
        MonitorIssueRefresh(
            "keda",
            375,
            json.dumps({"issue": refreshed}),
            int(datetime.fromisoformat(_iso(offset)).timestamp()) * 1_000_000_000,
        )
    )
    tasks = {
        task["issue_number"]: task for task in _runtime_payload(tmp_path, monkeypatch)["tasks"]
    }
    assert tasks[375]["status"] == "closed"
    assert tasks[375]["last_observed_at"] == _iso(offset)
    assert tasks[375]["sync_error"] == (None if offset == 0 else "预算暂停")
    assert tasks[385]["sync_error"] == "预算暂停"
    assert tasks[385]["last_observed_at"] == _iso(-10)
    assert tasks[385]["recovery_summary"]["reason"] == "同步暂缓，上次记录的阻塞原因：旧材料不一致"
