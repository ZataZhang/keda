"""验证运行历史持久化和 Console 调用会话的归属。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi.testclient import TestClient

import backend.api.routes.agent_runner_console_runs as console_run_routes
from backend.api.app import app
from backend.core.shared.interfaces.runner_console import (
    InvocationEventRecord,
    IRunHistoryStore,
    RunRecord,
)
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases.agent_invocation_tracing import (
    bound_invocation_trace_context,
    build_invocation_trace_context,
)
from backend.core.use_cases.agent_runner_run_history import append_run_record
from backend.infrastructure.persistence.console_store import SqliteConsoleStore


def test_append_run_record_captures_issue_title_and_url() -> None:
    """追加运行历史时保存同一次 Issue 快照中的标题和 URL。"""
    saved_run_records: list[RunRecord] = []
    run_history_store = cast(
        IRunHistoryStore,
        SimpleNamespace(append_run=saved_run_records.append),
    )
    issue_summary = IssueSummary(
        number=264,
        title="Improve recent run task names",
        url="https://github.com/example/keda/issues/264",
        body="",
        labels=(),
    )

    trace_context = build_invocation_trace_context(
        repo_id="keda",
        issue_number=issue_summary.number,
        run_history_store=run_history_store,
    )
    with bound_invocation_trace_context(trace_context):
        append_run_record(
            run_history_store=run_history_store,
            repo_id="keda",
            repo_path=Path("/tmp/keda"),
            issue=issue_summary,
            trigger="cli_run",
            agent="codex",
            outcome="completed",
            error_summary=None,
            started_at=datetime(2026, 10, 10, 10, 0, tzinfo=timezone.utc),
        )

    assert len(saved_run_records) == 1
    assert saved_run_records[0].issue_title == "Improve recent run task names"
    assert saved_run_records[0].issue_url == "https://github.com/example/keda/issues/264"
    assert saved_run_records[0].invocation_run_id == trace_context.run_id


@pytest.mark.parametrize(
    ("linked", "same_window"),
    [(False, False), (True, False), (True, True), (False, True)],
    ids=["legacy-handoff", "linked-handoff", "linked-same-window", "ambiguous-legacy"],
)
def test_run_invocations_remain_isolated_at_same_second_and_over_issue_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, linked: bool, same_window: bool
) -> None:
    """同秒交接保留历史归属，后续 5000 条事件不会挤掉早期调用。"""
    store = SqliteConsoleStore(tmp_path / "console.db")
    monkeypatch.setattr(console_run_routes, "create_console_store", lambda: store)
    client = TestClient(app)
    handoff_at = "2026-10-10T06:01:00+00:00"
    run_specs = (
        ("20261010T060000Z-first", "2026-10-10T06:00:00+00:00", handoff_at, "claude", "200"),
        ("20261010T060100Z-second", handoff_at, "2026-10-10T06:02:00+00:00", "codex", "800"),
    )
    for session_suffix, started_at, finished_at, executor, millis in run_specs:
        session_id = f"keda-main#issue-314#{session_suffix}"
        store.append_run(
            RunRecord(
                repo_id="keda-main",
                repo_path="/tmp/keda-main",
                issue_number=314,
                trigger="console_run",
                agent="qoder",
                outcome="completed",
                error_summary=None,
                started_at=run_specs[0][1] if same_window else started_at,
                finished_at=run_specs[1][2] if same_window else finished_at,
                duration_seconds=60,
                invocation_run_id=session_id if linked else None,
            )
        )
        for event_type, occurred_at in (
            ("invocation_started", f"2026-10-10T06:01:00.{millis}+00:00"),
            ("invocation_finished", f"2026-10-10T06:01:00.{millis[0]}50+00:00"),
        ):
            store.append_invocation_event(
                InvocationEventRecord(
                    run_id=session_id,
                    event_key=event_type,
                    event_type=event_type,
                    invocation_id="shared-invocation-id",
                    repo_id="keda-main",
                    issue_number=314,
                    phase="implementation",
                    role="agent",
                    agent=executor,
                    occurred_at=occurred_at,
                    detail_json=json.dumps({"outcome": "ok"}),
                )
            )

    history_response = client.get(
        "/api/v1/agent-runner/console/runs/issue-history",
        params={"repo_id": "keda-main", "issue_number": 314},
    )
    assert history_response.status_code == 200
    sessions = history_response.json()["runs"]
    assert [session["invocations"][0]["executor"] for session in sessions] == ["codex", "claude"]
    assert all(len(session["invocations"]) == 1 for session in sessions)

    with store._connection() as connection:
        connection.execute(
            """
            WITH RECURSIVE burst(event_index) AS (
                SELECT 1 UNION ALL SELECT event_index + 1 FROM burst WHERE event_index < 5000
            )
            INSERT INTO agent_invocation_events (
                run_id, event_key, event_type, invocation_id, repo_id, issue_number,
                phase, role, agent, occurred_at, detail_json
            )
            SELECT run_id, 'burst-' || event_index, event_type, 'missing-start-' || event_index,
                   repo_id, issue_number, phase, role, agent, occurred_at, detail_json
            FROM agent_invocation_events CROSS JOIN burst
            WHERE run_id = ? AND event_type = 'invocation_finished'
            """,
            ("keda-main#issue-314#20261010T060100Z-second",),
        )
        connection.commit()

    response = client.get("/api/v1/agent-runner/console/runs", params={"repo_id": "keda-main"})
    assert response.status_code == 200
    listed_runs = response.json()["runs"]
    expected_executors = [[], []] if same_window and not linked else [["codex"], ["claude"]]
    assert [run["executors"] for run in listed_runs] == expected_executors
    newest_only = client.get(
        "/api/v1/agent-runner/console/runs", params={"repo_id": "keda-main", "limit": 1}
    )
    assert [run["executors"] for run in newest_only.json()["runs"]] == expected_executors[:1]
    for run, executors in zip(listed_runs, expected_executors, strict=True):
        detail = client.get(
            "/api/v1/agent-runner/console/runs/attempts",
            params={
                key: run[key]
                for key in ("repo_id", "issue_number", "started_at", "finished_at", "record_id")
            },
        )
        assert detail.status_code == 200
        assert [(row["executor"], row["outcome"]) for row in detail.json()["invocations"]] == [
            (executor, "ok") for executor in executors
        ]


def test_delivery_child_timeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """主流程只聚合明确关联的子图，同工单重跑和跨仓库记录不得混入。"""
    import backend.api.routes.agent_runner_workflows as routes
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps
    from backend.core.use_cases.workflow_bound_steps import _delivery_capabilities
    from backend.core.use_cases.workflow_execution import WorkflowExecutionService
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    database = tmp_path / "console.db"
    history = SqliteConsoleStore(database)
    workflows = SqliteWorkflowRunStore(database)
    monkeypatch.setattr(console_run_routes, "create_console_store", lambda: history)
    monkeypatch.setattr(routes, "create_workflow_run_store", lambda: workflows)
    monkeypatch.setattr(routes, "open_read_only_console_store", lambda _: history)
    client = TestClient(app)
    api = "/api/v1/agent-runner"
    public = client.get(f"{api}/workflows").json()["workflows"]
    assert all(entry["source"] != "system" for entry in public)
    directory = client.get(f"{api}/workflows?include_system=true").json()["workflows"]
    assert {entry["source"] for entry in directory if entry["definition"]["id"] == "delivery"} == {
        "builtin",
        "system",
    }

    def start(name: str, parent: str | None = None, repo: str = "keda", issue: int = 652):
        graph = load_delivery_steps(name)
        return WorkflowExecutionService(workflows, _delivery_capabilities(graph), {}).start_run(
            repository_id=repo,
            issue_number=None if parent else issue,
            workflow_definition=graph,
            selection_source="builtin_default",
            trigger_inputs={"issue_number": issue, **({"parent_run_id": parent} if parent else {})},
        )

    root = start("delivery")
    child = start("commit", root.run_id)
    diagnostic = start("diagnosis", root.run_id)
    for run in [
        child,
        diagnostic,
        start("commit", "another"),
        start("commit", root.run_id, "other"),
        start("commit", root.run_id, issue=653),
        root,
    ]:
        phase = "supervisor" if run == diagnostic else "implementation"
        node_id = "diagnose" if run == diagnostic else "implement"
        history.append_invocation_event(
            InvocationEventRecord(
                run_id=f"workflow:{run.run_id}",
                event_key="start",
                event_type="invocation_started",
                invocation_id="supervisor" if run == diagnostic else "same",
                repo_id="keda",
                issue_number=652,
                phase=phase,
                role="agent",
                agent=run.workflow_id,
                occurred_at="2026-10-10T06:01:00+00:00"
                if run == root
                else "2026-10-10T06:02:00+00:00",
                detail_json=json.dumps(
                    {
                        "node_identity": {
                            "source": "workflow",
                            "workflow_run_id": run.run_id,
                            "workflow_id": run.workflow_id,
                            "node_id": node_id,
                            "capability_id": f"delivery.{node_id}",
                            "execution_id": "exec",
                            "attempt_id": "attempt",
                        }
                    }
                ),
            )
        )
    detail = client.get(f"{api}/workflow-runs/{root.run_id}").json()
    assert {linked["run_id"] for linked in detail["children"]} == {child.run_id, diagnostic.run_id}
    replay = client.get(f"{api}/workflow-runs/{child.run_id}").json()
    assert replay["run"]["display_issue_number"] == 652
    assert len(replay["invocations"]) == 1
    timeline = client.get(
        f"{api}/console/runs/attempts",
        params={
            "repo_id": "keda",
            "issue_number": 652,
            "started_at": "2026-10-10T06:00:00+00:00",
            "invocation_run_id": f"workflow:{root.run_id}",
        },
    ).json()["invocations"]
    with history._connection() as connection:
        connection.execute("UPDATE workflow_runs SET state='failed' WHERE run_id=?", (root.run_id,))
        connection.commit()
    retry = start("delivery")
    start("delivery", repo="other")
    start("delivery", issue=653)
    response = client.get(
        f"{api}/console/runs/issue-history", params={"repo_id": "keda", "issue_number": 652}
    )
    assert response.status_code == 200
    groups = response.json()["runs"]
    assert [group["run_id"] for group in groups] == [
        f"workflow:{retry.run_id}",
        f"workflow:{root.run_id}",
    ]
    assert groups[0]["invocations"] == []
    assert groups[1]["invocations"] == timeline
    assert timeline[0]["executor"] == "delivery"
    assert sorted(row["executor"] for row in timeline[1:]) == ["commit-stages", "diagnosis"]


def test_interrupted_claim_without_agent_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """认领中断后仍能看到工作流，核对时间不作为结束时间，不覆盖新一轮或已关闭工单。"""
    from dataclasses import replace

    from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
    from backend.core.use_cases.runtime_task_observation import reconcile_workflow_checks
    from backend.core.use_cases.workflow_bound_steps import (
        _delivery_capabilities,
        builtin_delivery_definition,
    )
    from backend.core.use_cases.workflow_execution import WorkflowExecutionService
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    database = tmp_path / "console.db"
    history = SqliteConsoleStore(database)
    workflows = SqliteWorkflowRunStore(database)
    graph = builtin_delivery_definition()
    root = WorkflowExecutionService(workflows, _delivery_capabilities(graph), {}).start_run(
        repository_id="demo",
        issue_number=1,
        workflow_definition=graph,
        selection_source="builtin_default",
        trigger_inputs={"issue_number": 1},
    )
    step = workflows.claim_next_execution(root.run_id)
    assert step and step.node_id == "claim"
    attempt = workflows.start_attempt(step.execution_id, None, None)
    task = RuntimeTask(
        repo_id="demo",
        issue_number=1,
        status=RuntimeTaskStatus.RUNNING,
        started_at=root.created_at,
        invocation_run_id=f"workflow:{root.run_id}",
        duration_seconds=300,
    )
    assert reconcile_workflow_checks([task], history, set()) == [task]
    workflows.mark_needs_reconciliation(step.execution_id, "认领结果未知", attempt.attempt_id)
    peers = [
        replace(task, repo_id="other"),
        replace(task, issue_number=2),
        replace(task, invocation_run_id="workflow:other"),
        replace(task, status=RuntimeTaskStatus.CLOSED),
        replace(task, executor_is_local=False),
    ]
    blocked, *unchanged = reconcile_workflow_checks([task, *peers], history, set())
    assert unchanged == peers
    assert blocked.status is RuntimeTaskStatus.BLOCKED
    assert blocked.waiting_reason == "needs_reconciliation"
    assert blocked.duration_seconds is None and blocked.finished_at is None
    monkeypatch.setattr(console_run_routes, "create_console_store", lambda: history)
    client = TestClient(app)
    params = {
        "repo_id": "demo",
        "issue_number": 1,
        "started_at": task.started_at,
        "invocation_run_id": task.invocation_run_id,
    }
    url = "/api/v1/agent-runner/console/runs/attempts"
    response = client.get(url, params=params).json()
    assert response["invocations"] == []
    (recorded,) = response["workflow_steps"]
    assert recorded["state"] == "needs_reconciliation"
    assert recorded["reason"] == "认领结果未知"
    assert recorded["started_at"] == attempt.started_at
    assert recorded["name"] == "认领工单"
    assert client.get(url, params={**params, "issue_number": 2}).json()["workflow_steps"] == []


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("retry_active", [True, False])
def test_publication_supervision_continuity(
    tmp_path: Path, legacy: bool, retry_active: bool
) -> None:
    """监督修复推进提交后仍属于原 PR，重跑、其他分支和错误交接不得混入。"""
    from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
    from backend.core.use_cases.runtime_task_observation import (
        reconcile_newer_claim,
        reconcile_workflow_checks,
    )

    from backend.core.shared.models.workflow import WorkflowRun, WorkflowRunState
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps
    from backend.core.use_cases.agent_runner_supervisor import supervision_graph
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    store = SqliteWorkflowRunStore(tmp_path / "timeline.db")
    graphs = {
        "delivery": load_delivery_steps("delivery"),
        "publication": load_delivery_steps("publication"),
        "pr-supervision": supervision_graph(),
    }

    def save(
        key: str,
        kind: str,
        commit: str,
        *,
        state: WorkflowRunState = WorkflowRunState.SUCCEEDED,
        **inputs: object,
    ) -> None:
        at = f"2026-12-16T09:41:{key}+00:00"
        graph = graphs[kind]
        source = "publication_recovery" if kind == "pr-supervision" else "builtin_default"
        run = WorkflowRun(
            run_id=key,
            repository_id="keda",
            issue_number=None if kind == "publication" else 652,
            workflow_id=kind,
            revision=graph.revision,
            definition_digest="test",
            frozen_definition=graph,
            state=state,
            trigger_inputs={"issue_number": 652, **inputs},
            explicit_invocation_overrides={"workflow_selection_source": source},
            current_commit=commit,
            created_at=at,
            updated_at=at,
        )
        store.create_run(run, [])

    save("01", "delivery", "")
    save("02", "publication", "base", branch="topic", parent_run_id="01")
    save("03", "pr-supervision", "base", pr_branch="other", external_id=653)
    save("04", "pr-supervision", "other", pr_branch="topic", external_id=654)
    save(
        "05", "pr-supervision", "base", pr_branch="topic", external_id=653, delivery_run_id="wrong"
    )
    origin = {} if legacy else {"delivery_run_id": "01", "published_head": "base"}
    save(
        "06",
        "pr-supervision",
        "base" if legacy else "fixed",
        pr_branch="topic",
        external_id=653,
        **origin,
    )
    history = SqliteConsoleStore(tmp_path / "timeline.db")
    task = RuntimeTask(
        repo_id="keda",
        issue_number=652,
        status=RuntimeTaskStatus.RUNNING,
        started_at="2026-12-16T09:41:01+00:00",
        invocation_run_id="workflow:01",
        labels=("agent/supervising",),
    )
    save(
        "07",
        "pr-supervision",
        "fixed",
        state=WorkflowRunState.FAILED,
        pr_branch="topic",
        external_id=653,
    )
    (failed,) = reconcile_workflow_checks([task], history, set())
    assert failed.status is RuntimeTaskStatus.FAILED
    assert failed.finished_at == "2026-12-16T09:41:07+00:00"
    assert failed.duration_seconds == 6
    assert "PR 监督" in failed.status_reason
    reclaimed = reconcile_newer_claim(
        failed,
        {
            "claim_started_at": "2026-12-16T09:41:08+00:00",
            "lease_updated_at": "2026-12-16T09:41:08+00:00",
            "lease_ttl_seconds": 60,
        },
        reference_time=datetime.fromisoformat("2026-12-16T09:41:09+00:00"),
    )
    assert reclaimed.status is RuntimeTaskStatus.RUNNING
    assert reclaimed.finished_at is None and reclaimed.invocation_run_id is None
    save(
        "08",
        "pr-supervision",
        "fixed",
        state=WorkflowRunState.RUNNING if retry_active else WorkflowRunState.SUCCEEDED,
        pr_branch="topic",
        external_id=653,
    )
    assert reconcile_workflow_checks([task], history, set()) == [task]
    if retry_active:
        return
    save("09", "delivery", "", state=WorkflowRunState.FAILED)
    save("10", "pr-supervision", "base", pr_branch="topic", external_id=653)
    assert store.workflow_children(["01", "09"]) == {("keda", 652, "01"): ["02", "06", "07", "08"]}
    assert history.workflow_check_states(["01", "09"]) == {
        ("keda", 652, "09"): ("failed", "2026-12-16T09:41:09+00:00", "delivery")
    }


def test_queued_task_reconciles_latest_needs_reconciliation_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """claim 切标签前超时导致标签停留在 agent/ready 时，看板应按最新待核对根工作流纠正并露出时间线。"""
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from backend.api.app import app
    from backend.api.routes import agent_runner_console_runs as console_run_routes
    from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
    from backend.core.use_cases.runtime_task_observation import reconcile_workflow_checks
    from backend.core.use_cases.workflow_bound_steps import (
        _delivery_capabilities,
        builtin_delivery_definition,
    )
    from backend.core.use_cases.workflow_execution import WorkflowExecutionService
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    database = tmp_path / "console.db"
    history = SqliteConsoleStore(database)
    workflows = SqliteWorkflowRunStore(database)
    graph = builtin_delivery_definition()
    service = WorkflowExecutionService(workflows, _delivery_capabilities(graph), {})

    reconcile_root = service.start_run(
        repository_id="demo-app",
        issue_number=229,
        workflow_definition=graph,
        selection_source="builtin_default",
        trigger_inputs={"issue_number": 229},
    )
    claim_step = workflows.claim_next_execution(reconcile_root.run_id)
    assert claim_step and claim_step.node_id == "claim"
    claim_attempt = workflows.start_attempt(claim_step.execution_id, None, None)
    workflows.mark_needs_reconciliation(
        claim_step.execution_id,
        "GitHub write outcome is unknown",
        claim_attempt.attempt_id,
    )

    queued_task = RuntimeTask(
        repo_id="demo-app",
        issue_number=229,
        status=RuntimeTaskStatus.WAITING,
        waiting_reason="queued",
        status_reason="当前监控标签：agent/ready",
        labels=("agent/ready",),
        started_at="2026-12-17T10:04:55+00:00",
        finished_at="2026-12-17T11:11:22+00:00",
        invocation_run_id="demo-app#issue-229#20261217T100455Z-old",
    )
    untouched = [
        replace(queued_task, repo_id="other"),
        replace(queued_task, issue_number=230),
        replace(queued_task, executor_is_local=False),
        replace(queued_task, sync_error="timeout"),
    ]
    blocked, *peers = reconcile_workflow_checks([queued_task, *untouched], history, set())
    assert peers == untouched
    assert blocked.status is RuntimeTaskStatus.BLOCKED
    assert blocked.waiting_reason == "needs_reconciliation"
    assert blocked.invocation_run_id == f"workflow:{reconcile_root.run_id}"
    assert blocked.started_at == reconcile_root.created_at
    assert blocked.finished_at is None
    assert blocked.duration_seconds is None

    monkeypatch.setattr(console_run_routes, "create_console_store", lambda: history)
    client = TestClient(app)
    response = client.get(
        "/api/v1/agent-runner/console/runs/attempts",
        params={
            "repo_id": "demo-app",
            "issue_number": 229,
            "started_at": blocked.started_at,
            "invocation_run_id": blocked.invocation_run_id,
        },
    ).json()
    (recorded,) = response["workflow_steps"]
    assert recorded["state"] == "needs_reconciliation"
    assert recorded["reason"] == "GitHub write outcome is unknown"
    assert recorded["name"] == "认领工单"

    # 负控：核对并重排该待核对节点后，该根工作流不再处于 needs_reconciliation，看板不再覆盖 queued 状态。
    reconciled_steps = workflows.list_executions(reconcile_root.run_id)
    workflows.retry_failed_steps(reconciled_steps)
    assert reconcile_workflow_checks([queued_task], history, set()) == [queued_task]


def test_queued_handoff_clears_after_recovery(tmp_path: Path) -> None:
    """恢复存储要求人工处理时覆盖 ready，解除阻塞后恢复正常排队。"""
    from backend.core.shared.models.runner_recovery import (
        RecoveryFailureCategory,
        RecoveryFailureRecord,
    )
    from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
    from backend.core.use_cases.runtime_task_observation import reconcile_workflow_checks
    from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore

    database = tmp_path / "console.db"
    history = SqliteConsoleStore(database)
    recovery = SqliteRunnerRecoveryStore(database)
    queued = RuntimeTask(
        repo_id="demo",
        issue_number=667,
        status=RuntimeTaskStatus.WAITING,
        waiting_reason="queued",
        labels=("agent/ready",),
    )
    failure = RecoveryFailureRecord(
        run_key="repo:demo:issue:667",
        repository_id="demo",
        issue_number=667,
        occurred_at=datetime.now(UTC),
        retry_after=None,
        max_attempts=6,
        budget_seconds=1800,
        category=RecoveryFailureCategory.FATAL_STATE,
        error_summary="disk I/O error",
    )
    recovery.record_failure(failure)
    (blocked,) = reconcile_workflow_checks([queued], history, set())
    assert blocked.status is RuntimeTaskStatus.BLOCKED
    assert blocked.waiting_reason == "needs_reconciliation"
    assert blocked.labels == queued.labels
    recovery.finish_run(failure.run_key)
    assert reconcile_workflow_checks([queued], history, set()) == [queued]
