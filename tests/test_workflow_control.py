"""Agent 会话控制的版本、去重、暂停恢复与真实协议回执回归。"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowNode,
    WorkflowNodeExecution,
    WorkflowNodeKind,
    WorkflowRunState,
    WorkflowWaitingCheckpoint,
)
from backend.core.use_cases.workflow_control import (
    WorkflowControlConflictError,
    WorkflowControlOutcome,
    WorkflowControlRequest,
    WorkflowControlService,
    WorkflowControlStatus,
)
from backend.core.use_cases.workflow_execution import WorkflowExecutionService
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_goal import WorkflowGoalControlAdapter
from backend.infrastructure.agent_stream_usage import StreamUsageCollector
from backend.infrastructure.codex_goal import CodexControlSession
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore


def _definition() -> WorkflowDefinition:
    return WorkflowDefinition(
        id="control-demo",
        revision="revision-1",
        trigger="manual",
        nodes=(
            WorkflowNode(
                id="write",
                name="写入",
                kind=WorkflowNodeKind.AGENT,
                capability="agent.lifecycle",
                parameters={"role": "writer"},
            ),
        ),
    )


def _active_execution(tmp_path: Path):
    store = SqliteWorkflowRunStore(tmp_path / "control.db")
    service = WorkflowExecutionService(store, workflow_capability_catalog(), {})
    run = service.start_run(
        repository_id="repo-1", workflow_definition=_definition(), trigger_inputs={}
    )
    assert store.claim_run(run.run_id)
    execution = store.claim_next_execution(run.run_id)
    assert execution is not None
    attempt = store.start_attempt(execution.execution_id, {"agent": "codex"}, "workflow:test")
    return store, run, execution, attempt


def _request(
    execution: WorkflowNodeExecution,
    attempt_id: str,
    *,
    action: str = "steer",
    request_id: str = "request-1",
    version: str | None = None,
    message: str | None = "排除草稿",
) -> WorkflowControlRequest:
    return WorkflowControlRequest(
        action=action,
        execution_id=execution.execution_id,
        attempt_id=attempt_id,
        expected_state_version=version or execution.updated_at,
        request_id=request_id,
        operator="local",
        message=message,
    )


def test_request_replay_conflict_and_version_are_atomic(tmp_path: Path) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    request = _request(execution, attempt.attempt_id)
    registration = store.register_workflow_control(
        request, run_id=run.run_id, repository_id=run.repository_id
    )
    assert registration.deliver and registration.receipt.delivery_count == 1
    replay = store.register_workflow_control(
        request, run_id=run.run_id, repository_id=run.repository_id
    )
    assert not replay.deliver and replay.receipt == registration.receipt
    with pytest.raises(WorkflowControlConflictError, match="不同内容"):
        store.register_workflow_control(
            _request(
                execution,
                attempt.attempt_id,
                message="不同文本",
            ),
            run_id=run.run_id,
            repository_id=run.repository_id,
        )
    with pytest.raises(WorkflowControlConflictError, match="版本已过期"):
        store.register_workflow_control(
            _request(execution, attempt.attempt_id, request_id="request-2"),
            run_id=run.run_id,
            repository_id=run.repository_id,
        )
    store.complete_workflow_control(
        registration.receipt.receipt_id, status="applied", detail="已进入原会话。"
    )
    next_request = _request(
        execution,
        attempt.attempt_id,
        request_id="request-2",
        version=registration.receipt.receipt_id,
    )
    store.register_workflow_control(
        next_request, run_id=run.run_id, repository_id=run.repository_id
    )
    with pytest.raises(WorkflowControlConflictError, match="工作流运行不一致"):
        store.register_workflow_control(
            _request(execution, attempt.attempt_id, request_id="request-3"),
            run_id=run.run_id,
            repository_id="other-repo",
        )


def test_pause_gate_requires_explicit_resume(tmp_path: Path) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    pause = _request(execution, attempt.attempt_id, action="pause", message=None)
    registration = store.register_workflow_control(
        pause, run_id=run.run_id, repository_id=run.repository_id
    )
    store.complete_workflow_control(
        registration.receipt.receipt_id, status="applied", detail="轮次已停止。"
    )
    waiting_until = datetime.now(timezone.utc) + timedelta(days=1)
    store.save_waiting_checkpoint(
        WorkflowWaitingCheckpoint(
            execution_id=execution.execution_id,
            checkpoint={"goal_budget": {"deadline": waiting_until.isoformat()}},
            resume_after=waiting_until.isoformat(),
            deadline=waiting_until.isoformat(),
            result="waiting",
            outputs={},
            attempt_id=attempt.attempt_id,
            attempt_state="failed",
            error_summary="人工暂停",
        )
    )
    assert store.claim_next_execution(run.run_id, force_waiting=True) is None
    resume = _request(
        execution,
        attempt.attempt_id,
        action="resume",
        request_id="resume-1",
        version=registration.receipt.receipt_id,
        message=None,
    )
    resumed = store.register_workflow_control(
        resume, run_id=run.run_id, repository_id=run.repository_id
    )
    store.complete_workflow_control(
        resumed.receipt.receipt_id, status="applied", detail="已交还原工作流。"
    )
    assert store.claim_next_execution(run.run_id, force_waiting=True) is not None


@pytest.mark.parametrize("fork_status", ["requested", "unknown", "applied", "rejected"])
def test_fork_preserves_pause_gate_and_resume_rules(tmp_path: Path, fork_status: str) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    pause = _request(execution, attempt.attempt_id, action="pause", message=None)
    pause_registration = store.register_workflow_control(
        pause, run_id=run.run_id, repository_id=run.repository_id
    )
    store.complete_workflow_control(
        pause_registration.receipt.receipt_id, status="applied", detail="轮次已停止。"
    )
    resume_after = datetime.now(timezone.utc) - timedelta(seconds=1)
    deadline = datetime.now(timezone.utc) + timedelta(days=1)
    store.save_waiting_checkpoint(
        WorkflowWaitingCheckpoint(
            execution_id=execution.execution_id,
            checkpoint={"goal_budget": {"deadline": deadline.isoformat()}},
            resume_after=resume_after.isoformat(),
            deadline=deadline.isoformat(),
            result="waiting",
            outputs={},
            attempt_id=attempt.attempt_id,
            attempt_state="failed",
            error_summary="人工暂停",
        )
    )
    fork = _request(
        execution,
        attempt.attempt_id,
        action="fork",
        request_id="fork-1",
        version=pause_registration.receipt.receipt_id,
        message=None,
    )
    fork_registration = store.register_workflow_control(
        fork, run_id=run.run_id, repository_id=run.repository_id
    )
    if fork_status != "requested":
        store.complete_workflow_control(
            fork_registration.receipt.receipt_id,
            status=fork_status,
            detail="已创建子会话。" if fork_status == "applied" else "分叉未确认。",
            child_thread_id="thread-child" if fork_status == "applied" else None,
        )

    assert store.claim_next_execution(run.run_id) is None

    resume = _request(
        execution,
        attempt.attempt_id,
        action="resume",
        request_id="resume-after-fork",
        version=fork_registration.receipt.receipt_id,
        message=None,
    )
    if fork_status != "applied":
        with pytest.raises(WorkflowControlConflictError, match="已确认暂停"):
            store.register_workflow_control(
                resume, run_id=run.run_id, repository_id=run.repository_id
            )
        return
    resume_registration = store.register_workflow_control(
        resume, run_id=run.run_id, repository_id=run.repository_id
    )
    store.complete_workflow_control(
        resume_registration.receipt.receipt_id, status="applied", detail="已恢复父会话。"
    )

    assert store.claim_next_execution(run.run_id, force_waiting=True) is not None


def test_service_rejection_unknown_and_resume_callback(tmp_path: Path) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    executor = Mock()
    executor.capability.return_value = {"status": "unsupported", "reason": "不支持暂停"}
    service = WorkflowControlService(
        store, executor, repository_id=run.repository_id, resume=Mock()
    )
    rejected = service.execute(
        _request(execution, attempt.attempt_id, action="pause", message=None),
        run_id=run.run_id,
    )
    assert rejected.status is WorkflowControlStatus.REJECTED
    assert rejected.delivery_count == 0
    executor.dispatch.assert_not_called()

    executor.capability.return_value = {"status": "verified"}
    executor.dispatch.return_value = WorkflowControlOutcome("unknown", "回执丢失")
    unknown = service.execute(
        _request(
            execution,
            attempt.attempt_id,
            action="interrupt",
            request_id="interrupt-1",
            version=rejected.receipt_id,
            message=None,
        ),
        run_id=run.run_id,
    )
    assert unknown.status is WorkflowControlStatus.UNKNOWN
    assert unknown.delivery_count == 1


@pytest.mark.parametrize("confirmed", [True, False])
def test_cancel_waits_for_bound_owner_once(
    tmp_path: Path, confirmed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    store.record_live_session(execution.execution_id, attempt.attempt_id, "thread-1")
    current = store.list_executions(run.run_id)[0]
    runtime = Mock(repository_root=tmp_path)
    runtime.config.agents = {"codex": Mock(bin="codex")}
    executor = WorkflowGoalControlAdapter(runtime)
    monkeypatch.setattr(executor, "capability", lambda _: {"status": "verified"})
    owner = Mock(return_value={"status": "applied", "detail": "已停止"})
    if not confirmed:
        owner.side_effect = TimeoutError
    monkeypatch.setattr("backend.infrastructure.codex_goal.send_codex_control_to_owner", owner)
    service = WorkflowControlService(
        store, executor, repository_id=run.repository_id, resume=Mock()
    )
    request = _request(current, attempt.attempt_id, action="cancel", message=None)
    receipt = service.execute(request, run_id=run.run_id)
    assert store.get_run(run.run_id).state is WorkflowRunState.CANCELLED
    expected = WorkflowControlStatus.APPLIED if confirmed else WorkflowControlStatus.UNKNOWN
    assert receipt.status is expected
    assert service.execute(request, run_id=run.run_id) == receipt
    owner.assert_called_once()
    endpoint, command = owner.call_args.args
    assert endpoint.name == f"{execution.execution_id}.json"
    assert command["thread_id"] == "thread-1"
    assert command["action"] == "interrupt"


def test_cancel_is_terminal_and_preserves_control_history(tmp_path: Path) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    service = WorkflowControlService(store, Mock(), repository_id=run.repository_id, resume=Mock())
    receipt = service.execute(
        _request(execution, attempt.attempt_id, action="cancel", message=None),
        run_id=run.run_id,
    )
    assert receipt.status is WorkflowControlStatus.APPLIED
    assert store.get_run(run.run_id).state is WorkflowRunState.CANCELLED
    replay = service.execute(
        _request(execution, attempt.attempt_id, action="cancel", message=None),
        run_id=run.run_id,
    )
    assert replay.receipt_id == receipt.receipt_id
    assert replay.delivery_count == 1
    with pytest.raises(WorkflowControlConflictError, match="终态"):
        store.register_workflow_control(
            _request(
                execution,
                attempt.attempt_id,
                action="resume",
                request_id="late-resume",
                version=receipt.receipt_id,
                message=None,
            ),
            run_id=run.run_id,
            repository_id=run.repository_id,
        )


def test_live_session_observer_binds_attempt(tmp_path: Path) -> None:
    store, run, execution, attempt = _active_execution(tmp_path)
    collector = StreamUsageCollector(
        session_observer=lambda session_id: store.record_live_session(
            execution.execution_id, attempt.attempt_id, session_id
        )
    )
    collector.observe_line(json.dumps({"type": "thread.started", "thread_id": "thread-1"}))
    collector.observe_line(json.dumps({"type": "thread.started", "thread_id": "thread-1"}))
    stored_execution = store.list_executions(run.run_id)[0]
    assert stored_execution.checkpoint["live_session"] == {
        "attempt_id": attempt.attempt_id,
        "session_id": "thread-1",
    }


class ControlReplay(CodexControlSession):
    """按真实 JSON-RPC 形状回放 Codex 回执，不断言外部服务本身。"""

    def __init__(
        self, action: str, *, drop_interrupt_response: bool = False, active: bool = True
    ) -> None:
        super().__init__(None, {"action": action, "thread_id": "thread-1", "message": "排除草稿"})
        self.drop_interrupt_response = drop_interrupt_response
        self.active = active
        self.deadline = time.monotonic() + 0.2
        self.sent = []

    def _read(self) -> None:
        pass

    def _send(self, packet) -> None:
        self.sent.append(packet)
        method = packet.get("method")
        if method == "initialize":
            self.packets.put({"id": packet["id"], "result": {}})
        elif method == "initialized":
            return
        elif method == "thread/resume":
            self.packets.put(
                {
                    "id": packet["id"],
                    "result": {
                        "thread": {
                            "id": "thread-1",
                            "turns": (
                                [{"id": "turn-1", "status": "inProgress", "items": []}]
                                if self.active
                                else []
                            ),
                        }
                    },
                }
            )
        elif method == "turn/steer":
            self.packets.put({"id": packet["id"], "result": {"turnId": "turn-1"}})
        elif method == "turn/interrupt":
            if not self.drop_interrupt_response:
                self.packets.put({"id": packet["id"], "result": {}})
            self.packets.put(
                {
                    "method": "turn/completed",
                    "params": {
                        "threadId": "thread-1",
                        "turn": {"id": "turn-1", "status": "interrupted"},
                    },
                }
            )
        elif method == "thread/fork":
            self.packets.put(
                {
                    "id": packet["id"],
                    "result": {
                        "thread": {
                            "id": "thread-child",
                            "forkedFromId": "thread-1",
                            "turns": [],
                        }
                    },
                }
            )
        else:
            pytest.fail(f"意外 RPC：{method}")


def test_codex_steer_pause_and_fork_receipts() -> None:
    steer = ControlReplay("steer").run()
    assert steer["status"] == "applied"
    pause_session = ControlReplay("pause")
    pause = pause_session.run()
    assert pause["status"] == "applied"
    interrupt_calls = [
        packet for packet in pause_session.sent if packet.get("method") == "turn/interrupt"
    ]
    assert interrupt_calls[0]["params"] == {"threadId": "thread-1", "turnId": "turn-1"}
    fork_session = ControlReplay("fork", active=False)
    fork = fork_session.run()
    assert fork["status"] == "applied" and fork["child_thread_id"] == "thread-child"
    fork_call = next(
        packet for packet in fork_session.sent if packet.get("method") == "thread/fork"
    )
    assert fork_call["params"]["sandbox"] == "read-only"
    assert fork_call["params"]["approvalPolicy"] == "never"


def test_codex_lost_interrupt_response_stays_unknown() -> None:
    report = ControlReplay("interrupt", drop_interrupt_response=True).run()
    assert report["status"] == "unknown"
    assert "未确认" in report["detail"]


def test_managed_cancel_probe_stays_with_supervisor(tmp_path: Path) -> None:
    """线程尚未绑定时也要传递取消探针，且不得把回调写进 JSON。"""
    from backend.infrastructure.codex_goal import run_codex_managed_turn

    runner = Mock()
    runner.run.side_effect = InterruptedError
    cancelled = Mock(return_value=True)
    with pytest.raises(InterruptedError):
        run_codex_managed_turn(
            {
                "process_runner": runner,
                "repository_root": tmp_path,
                "timeout": 30,
                "execution_id": "pending",
                "cancel_check": cancelled,
            }
        )
    options = runner.run.call_args.kwargs
    assert options["cancel_check"] is cancelled
    assert "cancel_check" not in json.loads(options["input_text"])["managed"]
