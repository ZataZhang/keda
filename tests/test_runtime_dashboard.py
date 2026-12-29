"""统一运行时看板摘要用例的测试（PRD FR-1 / FR-2 / rv-4 的单元档）。

数据全部写进**真实的 SQLite store**（监控快照、运行账本、attempt 账本、
生命周期账本共用同一个库），不 mock 存储层；只有「读取抛错」这类故障注入用
最小端口替身，因为真实库里没有稳定的读失败路径。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest

from backend.core.shared.interfaces.runner_console import (
    AttemptRecord,
    InvocationEventRecord,
    MonitorSnapshotEntry,
    PrdLifecycleEventRecord,
    PrdLifecycleRunRecord,
    RunRecord,
)
from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
from backend.core.use_cases.agent_runner_evidence_media import EvidenceMedia
from backend.core.use_cases.monitor_snapshots import get_snapshot_overview
from backend.core.use_cases.runtime_dashboard import (
    LocalMachineIdentity,
    SOURCE_ATTEMPT_LEDGER,
    SOURCE_MONITOR_SNAPSHOT,
    SOURCE_PRD_LIFECYCLE,
    SOURCE_RUN_HISTORY,
    _with_evidence_flags,
    build_runtime_task_summary,
    parse_runtime_timestamp,
    status_for_labels,
)
from backend.infrastructure.persistence.console_store import SqliteConsoleStore

REFERENCE_TIME = datetime(2026, 10, 12, 12, 0, 0, tzinfo=UTC)


@dataclass(frozen=True)
class _FinishedRunScenario:
    """一组运行窗口、Issue 标签与最近监督动作的测试输入。"""

    lifecycle_offset: int | None
    status_label: str
    run_outcome: str
    latest_action: str | None
    expected_status: RuntimeTaskStatus


def _iso(minutes_offset: int) -> str:
    """相对参考时间生成 ISO-8601 UTC 串，避免测试里散落硬编码时间戳。"""
    from datetime import timedelta

    return (REFERENCE_TIME + timedelta(minutes=minutes_offset)).isoformat(timespec="seconds")


def _issue(
    number: int,
    *,
    labels: list[str],
    title: str = "任务标题",
    state: str = "open",
    timeline: list[dict] | None = None,
    anomaly_types: list[str] | None = None,
) -> dict:
    """构造一条与 ``/overview`` 的 ``issues[]`` 元素同形的快照条目。"""
    return {
        "number": number,
        "title": title,
        "url": f"https://example.test/issues/{number}",
        "labels": labels,
        "state": state,
        "timeline": timeline or [],
        "anomaly_types": anomaly_types or [],
    }


def _seed_snapshot(
    store: SqliteConsoleStore,
    repo_id: str,
    issues: list[dict],
    *,
    tracked_issues: list[dict] | None = None,
    scanned_offset: int = -5,
) -> None:
    """把一份 per-repo overview 写入真实快照表。"""
    payload = {
        "repo_id": repo_id,
        "display_name": repo_id.upper(),
        "issues": issues,
        "anomaly_count": 0,
    }
    if tracked_issues is not None:
        payload["tracked_issues"] = tracked_issues
    store.upsert_monitor_snapshot(
        MonitorSnapshotEntry(
            repo_id=repo_id,
            payload_json=json.dumps(payload),
            scanned_at=_iso(scanned_offset),
        )
    )


def _store(tmp_path) -> SqliteConsoleStore:
    """返回一个独立的真实 SQLite store。"""
    return SqliteConsoleStore(tmp_path / "console.db")


def _summary(store: SqliteConsoleStore, repo_ids: list[str], **kwargs):
    """按当前 registry 读取快照并组装摘要，测试里省去重复的胶水参数。"""
    return build_runtime_task_summary(
        snapshot_overview=get_snapshot_overview(store, enabled_repo_ids=repo_ids),
        run_history_store=store,
        prd_lifecycle_store=store,
        enabled_repo_ids=repo_ids,
        now=REFERENCE_TIME,
        **kwargs,
    )


def _runtime_payload(tmp_path, monkeypatch: pytest.MonkeyPatch) -> dict:
    # 穿过生产 HTTP 路由与 JSON 序列化；仅替换 registry 和存储工厂，SQLite 重新打开读取。
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.routes import agent_runner_console_runtime as runtime_routes

    monkeypatch.setattr(runtime_routes, "_enabled_repo_ids", lambda: ["keda"])
    monkeypatch.setattr(runtime_routes, "create_console_store", lambda: _store(tmp_path))
    runtime_app = FastAPI()
    runtime_app.include_router(runtime_routes.router)
    with TestClient(runtime_app) as runtime_client:
        runtime_response = runtime_client.get("/agent-runner/console/runtime/tasks")
    assert runtime_response.status_code == 200
    return runtime_response.json()


def test_parse_runtime_timestamp_keeps_unknown_as_none() -> None:
    """坏时间戳返回 ``None``，不允许被折算成 0 点或当前时间。"""
    assert parse_runtime_timestamp(None) is None
    assert parse_runtime_timestamp("") is None
    assert parse_runtime_timestamp("not-a-time") is None
    naive = parse_runtime_timestamp("2026-10-12T12:00:00")
    assert naive is not None and naive.utcoffset() is not None


def test_status_for_labels_picks_the_most_urgent_bucket() -> None:
    """标签切换窗口内同时命中多个标签时，取最需要盯的分桶。"""
    assert status_for_labels(["agent/review"]) is RuntimeTaskStatus.WAITING
    assert status_for_labels(["agent/automated-review-passed"]) is RuntimeTaskStatus.WAITING
    assert status_for_labels(["documentation", "agent/failed"]) is RuntimeTaskStatus.FAILED
    assert status_for_labels(["agent/failed", "agent/running"]) is RuntimeTaskStatus.RUNNING
    assert status_for_labels(["bug"]) is None


def test_evidence_branch_review_page_enables_dashboard_button() -> None:
    """证据分支上的人审页也应让看板显示 Review 按钮。"""
    runtime_task = RuntimeTask(repo_id="keda", issue_number=9)
    branch_evidence = EvidenceMedia(
        page_ref="human-review-checklist.md",
        source="iar-evidence/issue-9",
    )

    task_with_evidence = _with_evidence_flags(runtime_task, branch_evidence)

    assert task_with_evidence.evidence_page_available is True


def test_snapshot_labels_drive_status_and_running_duration(tmp_path) -> None:
    """运行中的任务：状态来自标签，耗时来自 attempt 开始时间到参考时间。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [
            _issue(7, labels=["agent/running"], title="正在跑"),
            _issue(6, labels=["agent/ready"]),
            _issue(5, labels=["agent/blocked"], anomaly_types=["stalled"]),
            _issue(4, labels=["agent/blocked"], state="closed", title="已手动关闭"),
        ],
    )
    store.append_attempt(
        AttemptRecord(
            repo_id="keda",
            issue_number=7,
            agent="qoder",
            attempt_number=2,
            failure_type="",
            recovered=False,
            detail="",
            started_at=_iso(-30),
            finished_at="",
            duration_seconds=0.0,
            preset="qoder-qwen3_8-flash_max",
            model="qwen3.8-flash",
            failure_phase="executing",
        )
    )

    summary = _summary(store, ["keda"])
    tasks = {task.issue_number: task for task in summary.tasks}

    assert tasks[7].status is RuntimeTaskStatus.RUNNING
    assert tasks[7].duration_seconds == pytest.approx(1800.0)
    assert tasks[7].preset == "qoder-qwen3_8-flash_max"
    assert tasks[7].model == "qwen3.8-flash"
    assert tasks[7].attempt_number == 2
    assert tasks[7].phase == "executing"
    assert tasks[6].status is RuntimeTaskStatus.WAITING
    assert tasks[5].status is RuntimeTaskStatus.BLOCKED
    assert tasks[5].status_reason == "当前监控标签：agent/blocked"
    assert tasks[4].status is RuntimeTaskStatus.CLOSED
    assert tasks[4].status_reason == "GitHub Issue 已关闭；关闭原因未记录"
    assert summary.status_counts["running"] == 1
    assert summary.status_counts["closed"] == 1
    # 排序把运行中的任务放在最前，值守者不必翻页去找正在跑的东西。
    assert summary.tasks[0].issue_number == 7


def test_run_ledger_fills_issues_the_snapshot_no_longer_lists(tmp_path) -> None:
    """快照里没有、账本里有的 Issue 仍然出现，身份来自账本，未知字段保持未知。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(7, labels=["agent/running"])])
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=3,
            trigger="console_run",
            agent="claude",
            outcome="completed",
            error_summary=None,
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200.0,
            issue_title="历史任务",
            issue_url="https://example.test/issues/3",
        )
    )

    summary = _summary(store, ["keda"])
    completed = next(task for task in summary.tasks if task.issue_number == 3)
    assert completed.status is RuntimeTaskStatus.COMPLETED
    assert completed.repo_display_name == "KEDA"
    assert completed.issue_title == "历史任务"
    assert completed.last_outcome == "completed"


def test_snapshot_pr_identity_is_exposed_for_row_links(tmp_path) -> None:
    """草稿与旧快照不传播标签误报，Ready PR 告警保留人读原因。"""
    store = _store(tmp_path)
    warning_message = "PR #42 已转为 Ready，Issue 当前标签仍为「运行中」（agent/running）。"
    legacy_issue = {
        **_issue(9, labels=["agent/running"], anomaly_types=["label_pr_mismatch"]),
        "anomalies": [{"type": "label_pr_mismatch", "message": warning_message}],
    }
    pr_identity = {
        "url": "https://github.com/example/repo/pull/42",
        "number": 42,
        "head_sha": "a123456",
    }
    _seed_snapshot(
        store,
        "keda",
        [
            {**legacy_issue, "pr": pr_identity},
            _issue(10, labels=["agent/running"]),
            {**legacy_issue, "number": 11, "pr": {**pr_identity, "is_draft": True}},
            {**legacy_issue, "number": 12, "pr": {**pr_identity, "is_draft": False}},
        ],
    )

    summary = _summary(store, ["keda"])
    tasks = {task.issue_number: task for task in summary.tasks}
    assert tasks[9].pr_url == "https://github.com/example/repo/pull/42"
    assert tasks[9].pr_number == 42
    assert tasks[9].head_sha == "a123456"
    assert tasks[10].head_sha is None
    assert tasks[10].pr_url is None
    assert tasks[10].pr_number is None
    assert tasks[9].pr_is_draft is None
    assert not tasks[9].anomaly_types
    assert tasks[11].pr_is_draft is True
    assert not tasks[11].anomaly_types
    assert tasks[12].pr_is_draft is False
    assert tasks[12].pr_label_warning == warning_message


def test_unobserved_tracked_issue_is_not_a_runtime_task(tmp_path) -> None:
    """仅被本地单卡刷新、没有任何执行证据的未入队 Issue 不进入值守看板。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [],
        tracked_issues=[_issue(9, labels=["status/backlog", "source/prd"])],
    )

    summary = _summary(store, ["keda"])

    assert summary.tasks == ()
    assert summary.status_counts["unknown"] == 0


def test_tracked_issue_with_run_record_remains_a_runtime_task(tmp_path) -> None:
    """``tracked_issues`` 里有运行记录的 Issue 仍要展示，即使当前已无生命周期标签。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [],
        tracked_issues=[_issue(10, labels=["status/backlog"])],
    )
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=10,
            trigger="cli_run",
            agent="qoder",
            outcome="failed",
            error_summary="历史错误",
            started_at=_iso(-30),
            finished_at=_iso(-20),
            duration_seconds=600.0,
        )
    )

    summary = _summary(store, ["keda"])
    task = next(task for task in summary.tasks if task.issue_number == 10)

    assert task.status is RuntimeTaskStatus.FAILED
    assert summary.status_counts["failed"] == 1


def test_tracked_issue_with_lifecycle_label_remains_a_runtime_task(tmp_path) -> None:
    """有 ``agent/*`` 生命周期标签的 tracked Issue 仍进入值守看板。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [],
        tracked_issues=[_issue(11, labels=["agent/ready"])],
    )

    summary = _summary(store, ["keda"])
    task = next(task for task in summary.tasks if task.issue_number == 11)

    assert task.status is RuntimeTaskStatus.WAITING


def test_queue_issue_without_labels_remains_unknown(tmp_path) -> None:
    """队列扫描命中的无标签 Issue 仍显示为未知，不按本地观察过滤。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(12, labels=[])])

    summary = _summary(store, ["keda"])
    task = next(task for task in summary.tasks if task.issue_number == 12)

    assert task.status is RuntimeTaskStatus.UNKNOWN


def test_tracked_issue_state_marks_closed_task(tmp_path) -> None:
    """快照入账本外的 Issue 后，已关闭任务不再显示为「状态未知」。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [],
        tracked_issues=[_issue(3, labels=["agent/failed"], state="closed")],
    )
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=3,
            trigger="console_run",
            agent="qoder",
            outcome="failed",
            error_summary="历史错误",
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200.0,
        )
    )

    summary = _summary(store, ["keda"])
    task = next(task for task in summary.tasks if task.issue_number == 3)
    assert task.status is RuntimeTaskStatus.CLOSED
    assert task.status_reason == "GitHub Issue 已关闭；关闭原因未记录"
    assert summary.status_counts["closed"] == 1
    assert summary.status_counts["unknown"] == 0


def test_closed_issue_with_merged_pr_does_not_resume_unfinished_execution(tmp_path) -> None:
    """#448 的本地失败历史仍可查，已确认合并的卡片保持完成。"""
    store = _store(tmp_path)
    issue_snapshot = _issue(448, labels=["agent/running"], state="closed")
    issue_snapshot["pr"] = {"number": 451, "merged": True}
    _seed_snapshot(store, "keda", [], tracked_issues=[issue_snapshot])
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id="patrol",
            repo_id="keda",
            prd_path="",
            issue_number=448,
            trigger="console_run",
            started_at=_iso(-45),
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )
    store.append_lifecycle_event(
        PrdLifecycleEventRecord(
            run_id="patrol",
            event_key="review_failed",
            event_type="review_failed",
            phase="reviewing",
            actor="runner",
            occurred_at=_iso(-30),
            detail_json="{}",
        )
    )

    summary = _summary(store, ["keda"])
    task = summary.tasks[0]
    assert task.status is RuntimeTaskStatus.COMPLETED
    assert task.status_reason == "GitHub Issue 已关闭，关联 PR 已合并；执行记录未收口"
    assert task.finished_at is None
    assert summary.status_counts["running"] == 0
    assert store.list_lifecycle_events(run_id="patrol")[0].event_type == "review_failed"


@pytest.mark.parametrize("outcome", ["failed", "blocked"])
@pytest.mark.parametrize("snapshot_labels", [None, [], ["agent/automated-review-passed"]])
def test_local_failure_fills_missing_snapshot_status(
    tmp_path, monkeypatch: pytest.MonkeyPatch, outcome: str, snapshot_labels: list[str] | None
) -> None:
    """缺少监控状态时呈现本地失败；当前队列状态优先，历史阻塞不推断当前阻塞。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store, "keda", [] if snapshot_labels is None else [_issue(278, labels=snapshot_labels)]
    )
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=278,
            trigger="console_run",
            agent="qoder",
            outcome=outcome,
            error_summary="历史错误",
            started_at=datetime.now(UTC).isoformat(),
            finished_at=datetime.now(UTC).isoformat(),
            duration_seconds=1200.0,
        )
    )

    summary = _summary(store, ["keda"])
    historical_task = summary.tasks[0]
    expected_status = RuntimeTaskStatus.WAITING if snapshot_labels else RuntimeTaskStatus.UNKNOWN
    if not snapshot_labels and outcome == "failed":
        expected_status = RuntimeTaskStatus.FAILED
    assert historical_task.status is expected_status
    assert historical_task.last_outcome == outcome
    assert summary.status_counts["blocked"] == 0
    if expected_status is RuntimeTaskStatus.FAILED:
        assert historical_task.status_reason == "运行账本终态：failed"
        assert summary.status_counts["failed"] == 1
    elif snapshot_labels is None:
        assert historical_task.status_reason == f"缺少当前 Issue 状态；上次运行结果：{outcome}"

    runtime_payload = _runtime_payload(tmp_path, monkeypatch)
    assert runtime_payload["status_counts"]["blocked"] == 0
    assert runtime_payload["tasks"][0]["status"] == expected_status.value
    assert runtime_payload["tasks"][0]["last_outcome"] == outcome


def test_remote_failure_summary_fills_missing_local_error(tmp_path) -> None:
    """在其他机器上失败、本机没有运行账本：失败原因取自快照里的失败评论摘要。"""
    store = _store(tmp_path)
    remote_failed_issue = _issue(366, labels=["agent/failed"])
    remote_failed_issue["latest_failure_summary"] = (
        "Agent Runner Review Failed: ModuleNotFoundError: No module named 'requests'"
    )
    _seed_snapshot(store, "keda", [remote_failed_issue])

    failed_task = _summary(store, ["keda"]).tasks[0]

    assert failed_task.status is RuntimeTaskStatus.FAILED
    assert failed_task.last_error_summary == remote_failed_issue["latest_failure_summary"]


@pytest.mark.parametrize(
    "local, expected",
    [("本机错误", "本机错误"), ("Failed after 6 attempts.", "Agent Runner Failed: remote")],
)
def test_local_error_summary_wins_over_remote_failure_summary(tmp_path, local, expected) -> None:
    """本机已有具体原因时保留，仅次数摘要允许补查。"""
    store = _store(tmp_path)
    failed_issue = _issue(366, labels=["agent/failed"])
    failed_issue["latest_failure_summary"] = "Agent Runner Failed: remote"
    _seed_snapshot(store, "keda", [failed_issue])
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=366,
            trigger="console_run",
            agent="codex",
            outcome="failed",
            error_summary=local,
            started_at=_iso(-20),
            finished_at=_iso(-10),
            duration_seconds=600.0,
        )
    )

    assert _summary(store, ["keda"]).tasks[0].last_error_summary == expected


def test_failed_executor_run_includes_diagnosis_and_failed_executors(tmp_path) -> None:
    """失败看板摘要由实际 invocation 事件填充可读原因与阶段执行器。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(321, labels=["agent/failed"])])
    started_at = _iso(-30)
    finished_at = _iso(-20)
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=321,
            trigger="console_run",
            agent="codex",
            outcome="failed",
            error_summary="verifier request rate limit: 429 too many requests",
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=600,
        )
    )
    invocation_id = "verifier-1"
    for event_type, occurred_at, detail in (
        ("invocation_started", started_at, {}),
        (
            "invocation_finished",
            finished_at,
            {"outcome": "error", "failure_category": "quota_limit"},
        ),
    ):
        store.append_invocation_event(
            InvocationEventRecord(
                run_id="keda#issue-321#run-1",
                event_key=f"{invocation_id}:{event_type}",
                event_type=event_type,
                invocation_id=invocation_id,
                repo_id="keda",
                issue_number=321,
                phase="verification",
                role="verifier",
                agent="claude",
                occurred_at=occurred_at,
                detail_json=json.dumps(detail),
            )
        )

    task = _summary(store, ["keda"]).tasks[0]

    assert task.failure_stage == "verifier"
    assert task.failed_executors == ("claude",)
    assert task.failure_reason is not None
    assert "provider 额度耗尽或请求被限流" in task.failure_reason
    assert "实现执行器：codex" in task.failure_reason


def _append_invocation(
    store: SqliteConsoleStore,
    *,
    issue_number: int,
    invocation_id: str,
    phase: str,
    started_at: str,
    finished_at: str | None,
    agent: str = "codex",
) -> None:
    """按真实事件形状写入一次调用，供阶段选择用例复用。"""
    detail = {"outcome": "ok"} if finished_at else {}
    events = [("invocation_started", started_at, {})]
    if finished_at is not None:
        events.append(("invocation_finished", finished_at, detail))
    for event_type, occurred_at, event_detail in events:
        store.append_invocation_event(
            InvocationEventRecord(
                run_id=f"keda#issue-{issue_number}#run-1",
                event_key=f"{invocation_id}:{event_type}",
                event_type=event_type,
                invocation_id=invocation_id,
                repo_id="keda",
                issue_number=issue_number,
                phase=phase,
                role="implementer",
                agent=agent,
                occurred_at=occurred_at,
                detail_json=json.dumps(event_detail),
            )
        )


def test_human_review_supersedes_an_unfinished_session(tmp_path) -> None:
    """手动补发草稿后，单独的人审标签也能收住历史执行状态。"""
    store = _store(tmp_path)
    review = _issue(29, labels=["human/awaiting-review", "auto-merge"])
    review["pr"] = {"number": 30, "is_draft": True, "url": "https://example.test/pull/30"}
    _seed_snapshot(store, "keda", [], tracked_issues=[review])
    _seed_running_lifecycle(store, 29)
    [task] = _summary(store, ["keda"]).tasks
    assert task.status is RuntimeTaskStatus.WAITING
    assert task.waiting_reason == "human_review" and task.pr_number == 30
    assert (
        status_for_labels(["human/awaiting-review", "agent/blocked"]) is RuntimeTaskStatus.BLOCKED
    )


def _seed_running_lifecycle(store: SqliteConsoleStore, issue_number: int) -> str:
    """铺一条未收口的生命周期会话，返回会话开始时间。"""
    started_at = _iso(-30)
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id=f"run-{issue_number}",
            repo_id="keda",
            prd_path="tasks/pending/P1-FEAT-demo.md",
            issue_number=issue_number,
            trigger="console_run",
            started_at=started_at,
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )
    return started_at


def test_pipeline_stage_falls_back_past_content_generation(tmp_path) -> None:
    """本轮最后一条是不可映射的内容生成调用时，仍显示此前的实现阶段。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [])
    _seed_running_lifecycle(store, 322)
    _append_invocation(
        store,
        issue_number=322,
        invocation_id="impl-1",
        phase="implementation",
        started_at=_iso(-25),
        finished_at=_iso(-10),
    )
    _append_invocation(
        store,
        issue_number=322,
        invocation_id="content-1",
        phase="content_generation",
        started_at=_iso(-9),
        finished_at=_iso(-8),
        agent="codebuddy",
    )

    task = _summary(store, ["keda"]).tasks[0]

    assert task.pipeline_stage == "implementation"


def test_pipeline_stage_stays_empty_without_mappable_invocation(tmp_path) -> None:
    """只有内容生成调用时没有可映射阶段，不能凭空推测环节。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [])
    _seed_running_lifecycle(store, 323)
    _append_invocation(
        store,
        issue_number=323,
        invocation_id="content-1",
        phase="content_generation",
        started_at=_iso(-9),
        finished_at=_iso(-8),
        agent="codebuddy",
    )

    task = _summary(store, ["keda"]).tasks[0]

    assert task.pipeline_stage is None


def test_unclosed_content_generation_keeps_executor_but_not_stage(tmp_path) -> None:
    """未收口的末尾调用仍披露执行器，但阶段回退到最近可映射调用。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(324, labels=["agent/running"])])
    _seed_running_lifecycle(store, 324)
    _append_invocation(
        store,
        issue_number=324,
        invocation_id="impl-1",
        phase="implementation",
        started_at=_iso(-25),
        finished_at=_iso(-10),
    )
    _append_invocation(
        store,
        issue_number=324,
        invocation_id="content-1",
        phase="content_generation",
        started_at=_iso(-9),
        finished_at=None,
        agent="codebuddy",
    )

    task = _summary(store, ["keda"]).tasks[0]

    assert task.pipeline_stage == "implementation"
    assert task.unclosed_invocation_executor == "codebuddy"


def test_unregistered_repository_history_stays_off_the_board(tmp_path) -> None:
    """已注销仓库的历史运行不得带着旧 Issue 身份回到看板（FR-2 数据来源边界）。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(7, labels=["agent/running"])])
    _seed_snapshot(store, "archived-repo", [_issue(9, labels=["agent/ready"])])
    store.append_run(
        RunRecord(
            repo_id="archived-repo",
            repo_path="/tmp/archived",
            issue_number=9,
            trigger="cli_run",
            agent="claude",
            outcome="completed",
            error_summary=None,
            started_at=_iso(-60),
            finished_at=_iso(-50),
            duration_seconds=600.0,
        )
    )

    summary = _summary(store, ["keda"])
    assert [task.repo_id for task in summary.tasks] == ["keda"]


def test_unfinished_lifecycle_run_without_snapshot_stays_unknown(tmp_path) -> None:
    """未收口账本保留任务关联，缺少 GitHub 状态时不判为运行中。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [])
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id="run-1",
            repo_id="keda",
            prd_path="tasks/pending/P1-FEAT-demo.md",
            issue_number=11,
            trigger="console_run",
            started_at=_iso(-45),
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )

    summary = _summary(store, ["keda"])
    assert len(summary.tasks) == 1
    task = summary.tasks[0]
    assert task.status is RuntimeTaskStatus.UNKNOWN
    assert task.duration_seconds is None
    assert task.prd_path == "tasks/pending/P1-FEAT-demo.md"
    assert task.started_at == _iso(-45)


def test_finished_lifecycle_run_only_links_the_prd(tmp_path) -> None:
    """已收口的生命周期 run 不再声称运行中，只把 PRD 关联挂到对应任务上。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(11, labels=["agent/review"])])
    record = PrdLifecycleRunRecord(
        run_id="run-2",
        repo_id="keda",
        prd_path="tasks/pending/P1-FEAT-demo.md",
        issue_number=11,
        trigger="console_run",
        started_at=_iso(-90),
        finished_at=_iso(-80),
        outcome="completed",
        history_complete=True,
    )
    store.upsert_lifecycle_run(record)
    store.finish_lifecycle_run(run_id="run-2", outcome="completed", finished_at=_iso(-80))

    summary = _summary(store, ["keda"])
    assert summary.tasks[0].status is RuntimeTaskStatus.WAITING
    assert summary.tasks[0].prd_path == "tasks/pending/P1-FEAT-demo.md"


def test_pending_first_sync_is_disclosed_as_unavailable_source(tmp_path) -> None:
    """首扫未完成时把快照标为不可信来源，而不是渲染成「零条任务」的成功态。"""
    store = _store(tmp_path)

    summary = _summary(store, ["keda"])
    assert summary.sync_status == "pending_first_sync"
    assert SOURCE_MONITOR_SNAPSHOT in summary.unavailable_sources
    assert summary.missing_repo_ids == ("keda",)
    assert summary.tasks == ()


def test_store_read_failures_degrade_only_the_affected_source(tmp_path) -> None:
    """单个来源读失败只写进 unavailable_sources，不 500、不折叠成空列表。"""

    class _ExplodingStore(SqliteConsoleStore):
        """真实 store 的子类：把指定方法换成抛错，模拟账本读失败。"""

        def __init__(self, db_path, failing: str) -> None:
            super().__init__(db_path)
            self._failing = failing

        def list_recent_runs(self, **kwargs):
            if self._failing == "runs":
                raise RuntimeError("run ledger unreadable")
            return super().list_recent_runs(**kwargs)

        def list_issue_attempts(self, **kwargs):
            if self._failing == "attempts":
                raise RuntimeError("attempt ledger unreadable")
            return super().list_issue_attempts(**kwargs)

        def list_lifecycle_runs(self, **kwargs):
            if self._failing == "lifecycle":
                raise RuntimeError("lifecycle ledger unreadable")
            return super().list_lifecycle_runs(**kwargs)

    for failing, expected in (
        ("runs", SOURCE_RUN_HISTORY),
        ("attempts", SOURCE_ATTEMPT_LEDGER),
        ("lifecycle", SOURCE_PRD_LIFECYCLE),
    ):
        store = _ExplodingStore(tmp_path / f"{failing}.db", failing)
        _seed_snapshot(store, "keda", [_issue(7, labels=["agent/running"])])
        summary = _summary(store, ["keda"])
        assert expected in summary.unavailable_sources, failing
        # 读失败没有把任务变没：快照来源仍在，Issue 7 依然可见。
        assert [task.issue_number for task in summary.tasks] == [7], failing


def test_missing_ports_are_reported_not_silently_empty(tmp_path) -> None:
    """端口为 ``None`` 时同样逐项披露，摘要不假装数据源存在。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(7, labels=["agent/ready"])])
    summary = build_runtime_task_summary(
        snapshot_overview=get_snapshot_overview(store, enabled_repo_ids=["keda"]),
        run_history_store=None,
        prd_lifecycle_store=None,
        enabled_repo_ids=["keda"],
        now=REFERENCE_TIME,
    )
    assert {SOURCE_RUN_HISTORY, SOURCE_PRD_LIFECYCLE} <= set(summary.unavailable_sources)
    assert summary.tasks[0].issue_number == 7


def test_summary_truncates_and_says_so(tmp_path) -> None:
    """超出行数上限时截断并置 ``truncated``，不把「还有更多」藏起来。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store, "keda", [_issue(number, labels=["agent/ready"]) for number in range(1, 6)]
    )

    summary = _summary(store, ["keda"], max_rows=3)
    assert len(summary.tasks) == 3
    assert summary.truncated is True


@pytest.mark.parametrize(
    "scenario",
    [
        _FinishedRunScenario(None, "agent/running", "failed", None, RuntimeTaskStatus.UNKNOWN),
        _FinishedRunScenario(None, "agent/supervising", "failed", None, RuntimeTaskStatus.UNKNOWN),
        _FinishedRunScenario(
            None,
            "agent/supervising",
            "failed",
            "wait_for_checks",
            RuntimeTaskStatus.UNKNOWN,
        ),
        _FinishedRunScenario(-180, "agent/running", "failed", None, RuntimeTaskStatus.UNKNOWN),
        _FinishedRunScenario(-180, "agent/supervising", "failed", None, RuntimeTaskStatus.UNKNOWN),
        _FinishedRunScenario(-30, "agent/running", "failed", None, RuntimeTaskStatus.RUNNING),
        _FinishedRunScenario(-30, "agent/failed", "failed", None, RuntimeTaskStatus.RUNNING),
        _FinishedRunScenario(-30, "agent/supervising", "failed", None, RuntimeTaskStatus.RUNNING),
        _FinishedRunScenario(
            None,
            "agent/supervising",
            "completed",
            "wait_for_checks",
            RuntimeTaskStatus.WAITING,
        ),
        _FinishedRunScenario(
            -30,
            "agent/supervising",
            "completed",
            "wait_for_checks",
            RuntimeTaskStatus.RUNNING,
        ),
    ],
)
def test_finished_run_is_not_live_unless_a_new_lifecycle_started(
    tmp_path, monkeypatch, scenario: _FinishedRunScenario
) -> None:
    """区分已结束的运行、监督器等待检查和新一轮未收口会话。"""
    lifecycle_offset = scenario.lifecycle_offset
    run_outcome = scenario.run_outcome
    store = _store(tmp_path)
    timeline = (
        [{"phase": "post_pr_supervisor", "action": scenario.latest_action}]
        if scenario.latest_action
        else []
    )
    _seed_snapshot(
        store,
        "keda",
        [_issue(7, labels=[scenario.status_label], timeline=timeline)],
        scanned_offset=-60 if scenario.status_label == "agent/failed" else -5,
    )
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=7,
            trigger="console_run",
            agent="old-agent",
            outcome=run_outcome,
            error_summary="旧失败" if run_outcome == "failed" else None,
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200,
        )
    )
    if lifecycle_offset is not None:
        store.upsert_lifecycle_run(
            PrdLifecycleRunRecord(
                run_id="active",
                repo_id="keda",
                issue_number=7,
                prd_path="tasks/pending/demo.md",
                trigger="console_run",
                started_at=_iso(lifecycle_offset),
                finished_at=None,
                outcome=None,
                history_complete=True,
            )
        )
    store.append_attempt(
        AttemptRecord(
            repo_id="keda",
            issue_number=7,
            agent="old-agent",
            attempt_number=1,
            failure_type="error",
            recovered=False,
            detail="旧失败",
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200,
            failure_phase="agent",
            preset="old",
        )
    )
    task = _summary(store, ["keda"]).tasks[0]
    if scenario.expected_status is RuntimeTaskStatus.RUNNING:
        assert task.status is RuntimeTaskStatus.RUNNING
        assert task.started_at == _iso(-30)
        assert task.finished_at is None
        assert task.last_outcome is None
        assert task.agent is None
        assert task.preset is None
        assert task.phase is None
        assert task.duration_seconds == 1800
        assert task.waiting_reason is None
    elif scenario.expected_status is RuntimeTaskStatus.WAITING:
        assert task.status is RuntimeTaskStatus.WAITING
        assert task.waiting_reason == "ci"
        assert task.status_reason == "最近一轮 PR 监督正在等待 CI 检查结果"
        assert task.duration_seconds == 1200
        assert task.finished_at == _iso(-100)
        assert task.last_outcome == "completed"
    else:
        assert task.status is RuntimeTaskStatus.UNKNOWN
        assert "最近运行已结束" in task.status_reason
        assert task.duration_seconds == 1200
        assert task.finished_at == _iso(-100)
        assert task.last_outcome == "failed"

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.routes import agent_runner_console_runtime as runtime_routes

    monkeypatch.setattr(runtime_routes, "_enabled_repo_ids", lambda: ["keda"])
    monkeypatch.setattr(runtime_routes, "create_console_store", lambda: _store(tmp_path))
    runtime_app = FastAPI()
    runtime_app.include_router(runtime_routes.router)
    with TestClient(runtime_app) as runtime_client:
        response = runtime_client.get("/agent-runner/console/runtime/tasks")
    assert response.status_code == 200
    payload = response.json()
    assert payload["tasks"][0]["status"] == task.status.value
    assert payload["tasks"][0]["finished_at"] == task.finished_at
    assert payload["tasks"][0]["waiting_reason"] == task.waiting_reason
    if scenario.expected_status is not RuntimeTaskStatus.RUNNING:
        assert payload["tasks"][0]["duration_seconds"] == 1200


@pytest.mark.parametrize("status_label", ["agent/review", "agent/failed", "agent/running"])
def test_attempt_enrichment_keeps_the_run_window_and_waiting_reason(tmp_path, status_label) -> None:
    """同一运行补齐阶段且保留等待原因，不能丢失状态字段或重算历史耗时。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [
            _issue(
                7,
                labels=[status_label],
                timeline=[
                    {"action": "approve_for_human_review", "phase": "post_pr_supervisor"},
                ],
            )
        ],
    )
    store.append_attempt(
        AttemptRecord(
            repo_id="keda",
            issue_number=7,
            agent="codex",
            attempt_number=1,
            failure_type="",
            recovered=False,
            detail="",
            started_at=_iso(-10),
            finished_at="",
            duration_seconds=0,
            failure_phase="agent",
        )
    )
    task = _summary(store, ["keda"]).tasks[0]
    assert task.phase == "agent"
    if status_label == "agent/review":
        assert task.waiting_reason == "human_review"
    if status_label == "agent/running":
        assert task.duration_seconds == 600


def test_closed_lifecycle_without_run_history_does_not_imply_live_process(tmp_path) -> None:
    """运行账本缺失时，生命周期终态仍足以识别残留运行标签。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(7, labels=["agent/running"])])
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id="finished",
            repo_id="keda",
            issue_number=7,
            prd_path="tasks/pending/demo.md",
            trigger="console_run",
            started_at=_iso(-30),
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )
    store.finish_lifecycle_run(run_id="finished", outcome="completed", finished_at=_iso(-20))
    task = _summary(store, ["keda"]).tasks[0]
    assert task.status is RuntimeTaskStatus.UNKNOWN
    assert task.finished_at == _iso(-20)
    assert task.duration_seconds == 600


def test_unknown_tasks_remain_ahead_of_history_when_truncated(tmp_path) -> None:
    """状态待核实的任务不能被历史任务挤出摘要行数上限。"""
    store = _store(tmp_path)
    _seed_snapshot(
        store,
        "keda",
        [
            _issue(1, labels=["agent/running"], state="closed"),
            _issue(2, labels=[]),
            _issue(3, labels=["agent/ready"]),
        ],
    )
    summary = _summary(store, ["keda"], max_rows=2)
    assert [task.issue_number for task in summary.tasks] == [3, 2]
    assert summary.truncated


@pytest.mark.parametrize("has_terminal", [False, True])
def test_reused_lifecycle_uses_the_new_session_events(tmp_path, has_terminal: bool) -> None:
    """真实写侧会复用同一个生命周期身份；新会话应从 started 事件识别。"""
    store = _store(tmp_path)
    _seed_snapshot(store, "keda", [_issue(7, labels=["agent/running"])])
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=7,
            trigger="console_run",
            agent="old-agent",
            outcome="failed",
            error_summary="旧失败",
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200,
        )
    )
    store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id="reused",
            repo_id="keda",
            issue_number=7,
            prd_path="tasks/pending/demo.md",
            trigger="console_run",
            started_at=_iso(-180),
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )
    for event_type, phase, minute in [
        ("started", "executing", -30),
        *(([("failed", "failed", -20)]) if has_terminal else []),
        ("agent_token_usage", "none", -10),
    ]:
        store.append_lifecycle_event(
            PrdLifecycleEventRecord(
                run_id="reused",
                event_key=f"{event_type}@{minute}",
                event_type=event_type,
                phase=phase,
                actor="runner",
                occurred_at=_iso(minute),
                detail_json='{"invocation_run":"current-session"}',
            )
        )
    task = _summary(store, ["keda"]).tasks[0]
    assert task.started_at == _iso(-30)
    assert task.invocation_run_id == "current-session"
    assert task.agent is None
    if has_terminal:
        assert task.status is RuntimeTaskStatus.UNKNOWN
        assert task.finished_at == _iso(-20)
        assert task.duration_seconds == 600
    else:
        assert task.status is RuntimeTaskStatus.RUNNING
        assert task.finished_at is None
        assert task.duration_seconds == 1800
        assert task.phase == "executing"


def test_dependency_wait_preserves_upstream_identity(tmp_path) -> None:
    """等待依赖不能伪装为等待领取，摘要保留声明的上游编号。"""
    store = _store(tmp_path)
    waiting_issue = _issue(199, labels=["agent/waiting"])
    waiting_issue["dependency_issues"] = [198]
    waiting_issue["dependency_sequence"] = "stack"
    _seed_snapshot(store, "keda", [waiting_issue])
    summary = _summary(store, ["keda"])
    waiting_task = summary.tasks[0]
    assert waiting_task.status is RuntimeTaskStatus.WAITING
    assert waiting_task.waiting_reason == "dependency"
    assert waiting_task.dependency_issues == (198,)
    assert waiting_task.dependency_sequence == "stack"


@pytest.mark.parametrize(
    "claim_scenario",
    [
        (-10, -1, 1200, RuntimeTaskStatus.RUNNING),
        (-110, -1, 1200, RuntimeTaskStatus.UNKNOWN),
        (-10, -30, 1200, RuntimeTaskStatus.WAITING),
        (-10, -1, None, RuntimeTaskStatus.WAITING),
        (10, -1, 1200, RuntimeTaskStatus.UNKNOWN),
    ],
)
def test_new_supervisor_claim_replaces_finished_implementation(tmp_path, claim_scenario) -> None:
    """同机监督修复的新租约开启新窗口；旧认领、过期和缺失租约不冒充运行。"""
    claim_offset, lease_offset, lease_ttl, expected_status = claim_scenario
    store = _store(tmp_path)
    issue_snapshot = _issue(
        7,
        labels=["agent/supervising"],
        timeline=[{"phase": "post_pr_rework_requested", "action": "repair_pr_branch"}],
    )
    issue_snapshot["claim_holder"] = {
        "host": "local-host",
        "machine_id": "local-machine",
        "claim_started_at": _iso(claim_offset),
        "lease_updated_at": _iso(lease_offset),
        "lease_ttl_seconds": lease_ttl,
    }
    _seed_snapshot(store, "keda", [issue_snapshot])
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=7,
            trigger="cli_daemon",
            agent="old-agent",
            outcome="completed",
            error_summary=None,
            started_at=_iso(-120),
            finished_at=_iso(-100),
            duration_seconds=1200,
        )
    )
    task = _summary(
        store,
        ["keda"],
        local_identity=LocalMachineIdentity(machine_id="local-machine", host="local-host"),
    ).tasks[0]
    assert task.status is expected_status
    if expected_status is RuntimeTaskStatus.RUNNING:
        assert task.started_at == _iso(-10)
        assert task.finished_at is None
        assert task.duration_seconds == 600
        assert task.agent is None
        assert task.last_outcome is None
        assert task.waiting_reason is None
    elif expected_status is RuntimeTaskStatus.WAITING:
        assert task.finished_at is None
        assert task.agent is None
        assert task.last_outcome is None
        assert task.duration_seconds is None
        assert task.waiting_reason == "claim_sync"
    else:
        assert task.finished_at == _iso(-100)
        assert task.agent == "old-agent"


def test_supervising_after_completed_pr_without_supervisor_action_shows_waiting(
    tmp_path,
) -> None:
    """PR 刚创建进入 agent/supervising 且尚未有监督动作时应显示 waiting，而非 unknown。"""
    store = _store(tmp_path)
    issue_snapshot = _issue(563, labels=["agent/supervising"], timeline=[])
    _seed_snapshot(store, "keda", [issue_snapshot])
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=563,
            trigger="cli_daemon",
            agent="codex-nosandbox",
            outcome="completed",
            error_summary=None,
            started_at=_iso(-60),
            finished_at=_iso(-55),
            duration_seconds=300,
        )
    )
    task = _summary(store, ["keda"]).tasks[0]
    assert task.status is RuntimeTaskStatus.WAITING
    assert task.waiting_reason == "supervisor"
    assert task.status_reason == "PR 已创建，等待下一轮监督推进"


def test_monitor_sync_writes_back_closed_state_preventing_failed_resurrection(tmp_path) -> None:
    """GitHub 同步看到 closed Issue 后应回写账本，后续脱离快照时不再复活为 failed。"""
    from backend.core.use_cases.monitor_snapshots import persist_monitoring_result

    store = _store(tmp_path)
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=504,
            trigger="cli_daemon",
            agent="codex-nosandbox",
            outcome="failed",
            error_summary="old failure",
            started_at=_iso(-120),
            finished_at=_iso(-115),
            duration_seconds=300,
        )
    )

    # 第一次同步：快照中包含已关闭的 #504，触发回写。
    closed_issue = _issue(504, state="closed", labels=[])
    persist_monitoring_result(
        store,
        {
            "scanned_at": _iso(-10),
            "repositories": [
                {
                    "repo_id": "keda",
                    "display_name": "KEDA",
                    "scanned_at": _iso(-10),
                    "issues": [closed_issue],
                }
            ],
        },
    )

    # 第二次同步：#504 已脱离快照，但本地账本已回写为 closed，不应再复活为 failed。
    persist_monitoring_result(
        store,
        {
            "scanned_at": _iso(-1),
            "repositories": [
                {
                    "repo_id": "keda",
                    "display_name": "KEDA",
                    "scanned_at": _iso(-1),
                    "issues": [],
                }
            ],
        },
    )

    task = _summary(store, ["keda"]).tasks[0]
    assert task.issue_number == 504
    assert task.status is RuntimeTaskStatus.CLOSED
    assert task.last_outcome == "closed"


def test_writeback_closed_state_for_issue_dropped_from_snapshot(tmp_path) -> None:
    """Issue 标签被移除后脱离快照，回写仍应通过 GitHub 确认并补写 closed。"""
    from dataclasses import dataclass
    from backend.core.use_cases.monitor_snapshots import persist_monitoring_result
    from backend.core.shared.models.agent_runner_config import IssueSummary

    store = _store(tmp_path)
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path="/tmp/keda",
            issue_number=600,
            trigger="cli_daemon",
            agent="codex-nosandbox",
            outcome="failed",
            error_summary="old failure",
            started_at=_iso(-120),
            finished_at=_iso(-115),
            duration_seconds=300,
        )
    )

    @dataclass
    class _FakeGitHub:
        def get_issue(self, issue_number: int) -> IssueSummary:
            return IssueSummary(
                number=issue_number,
                title="已关闭的任务",
                url=f"https://example.test/issues/{issue_number}",
                body="",
                labels=(),
                state="CLOSED",
            )

    # 快照为空：Issue 已脱离队列标签，不在 issues 也不在 tracked_issues。
    persist_monitoring_result(
        store,
        {
            "scanned_at": _iso(-10),
            "repositories": [
                {
                    "repo_id": "keda",
                    "display_name": "KEDA",
                    "scanned_at": _iso(-10),
                    "issues": [],
                }
            ],
        },
        github_client=_FakeGitHub(),  # type: ignore[arg-type]
    )

    task = _summary(store, ["keda"]).tasks[0]
    assert task.issue_number == 600
    assert task.status is RuntimeTaskStatus.CLOSED
    assert task.last_outcome == "closed"


@pytest.mark.parametrize("reported", [True, False])
def test_blocked_dashboard_prefers_recovery_report_and_falls_back_to_local_block(
    tmp_path, reported: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """从监控评论到 SQLite 看板，未送达的报告可以回落到本轮阻塞诊断。"""
    from dataclasses import asdict

    from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
    from backend.core.use_cases.agent_runner_monitor import build_issue_snapshot
    from tests.conftest import FakeGitHubClient, FakeProcessRunner

    store = _store(tmp_path)
    failure = (
        "## Agent Runner Failed\n\n```text\nWorktree database setup failed (exit code 1).\n```"
    )
    report = (
        "# Agent Runner Issue #255 恢复报告\n\n"
        "- 失败步骤：`ready` / `semantic_rejected`\n"
        "- 诊断：No commits between main and issue-255\n"
        "- 下一步：check the branch"
    )
    snapshot = build_issue_snapshot(
        issue=IssueSummary(
            number=255,
            title="巡检",
            url="https://github.com/example/repo/issues/255",
            labels=("agent/blocked",),
            body="",
        ),
        config=AppConfig(),
        github_client=FakeGitHubClient(),
        process_runner=FakeProcessRunner(),
        repo_path=tmp_path,
        comments=[failure, report] if reported else [],
    )
    _seed_snapshot(store, "keda", [asdict(snapshot)])
    store.append_run(
        RunRecord(
            repo_id="keda",
            repo_path=str(tmp_path),
            issue_number=255,
            trigger="console_daemon",
            agent="codex",
            outcome="failed" if reported else "blocked",
            error_summary="Worktree database setup failed" if reported else "permission denied",
            started_at=_iso(-20),
            finished_at=_iso(-10),
            duration_seconds=600.0,
        )
    )
    task = _runtime_payload(tmp_path, monkeypatch)["tasks"][0]
    assert task["status"] == "blocked"
    assert task["blocking_reason"] == (
        "ready / semantic_rejected · No commits between main and issue-255"
        if reported
        else "permission denied"
    )
