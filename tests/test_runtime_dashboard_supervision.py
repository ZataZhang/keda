"""PR 监督阶段接续已结束实现运行的 SQLite 与 HTTP 回归测试。"""

import json

import pytest

from backend.core.shared.interfaces.runner_console import (
    PrdLifecycleEventRecord,
    PrdLifecycleRunRecord,
    RunRecord,
)
from tests.test_runtime_dashboard import (
    _append_invocation,
    _iso,
    _issue,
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
            assert http_task["status_reason"] == "CI 已通过，等待监督复核"
        else:
            assert http_task["waiting_reason"] == "ci"
    assert http_task["finished_at"] == task.finished_at
    assert http_task["unclosed_invocation_executor"] == task.unclosed_invocation_executor
