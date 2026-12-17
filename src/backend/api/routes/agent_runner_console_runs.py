"""运行历史查询 API。"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder

from backend.api.loopback_request_guard import LOOPBACK_HOSTS
from backend.core.use_cases.invocation_content import load_invocation_content
from backend.core.use_cases.agent_runner_factory import create_console_store
from backend.core.use_cases.agent_runner_run_history import (
    RunAttemptWindow,
    load_issue_execution_history,
    load_run_attempt_details,
    load_run_executor_summaries,
    load_run_invocation_details,
    load_workflow_steps,
)

router = APIRouter(tags=["agent-runner-console-runs"])


@router.get("/agent-runner/console/runs")
def list_console_runs(repo_id: str | None = None, limit: int = 100) -> dict:
    """倒序列出最近的运行记录。"""
    bounded_limit = min(max(limit, 1), 500)
    run_history_store = create_console_store()
    runs = run_history_store.list_recent_runs(repo_id=repo_id, limit=bounded_limit)
    executor_summaries = load_run_executor_summaries(
        run_history_store=run_history_store,
        runs=runs,
    )
    run_payloads = jsonable_encoder(runs, exclude={"invocation_run_id"})
    for run_payload, executor_names in zip(run_payloads, executor_summaries, strict=True):
        run_payload["executors"] = executor_names
    return {"runs": run_payloads}


@router.get("/agent-runner/console/runs/issue-history")
def list_issue_execution_history(repo_id: str, issue_number: Annotated[int, Query(gt=0)]) -> dict:
    """按仓库和工单读取历次执行概要，节点详情仍按单轮读取。"""
    return {"runs": load_issue_execution_history(create_console_store(), repo_id, issue_number)}


@router.get("/agent-runner/console/runs/attempts")
def list_console_run_attempts(
    repo_id: str,
    issue_number: int,
    started_at: str,
    finished_at: str | None = None,
    record_id: int | None = None,
    invocation_run_id: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
) -> dict:
    """读取运行窗口内的尝试与进程调用详情，未传结束时间时查询到当前时刻。"""
    if issue_number <= 0:
        raise HTTPException(status_code=400, detail="issue_number must be a positive integer.")
    parsed_started_at = _parse_timestamp(started_at)
    parsed_finished_at = (
        _parse_timestamp(finished_at) if finished_at is not None else datetime.now(timezone.utc)
    )
    if parsed_started_at is None or parsed_finished_at is None:
        raise HTTPException(
            status_code=422,
            detail="started_at and finished_at must be ISO-8601 timestamps with a timezone.",
        )
    if parsed_finished_at < parsed_started_at:
        raise HTTPException(status_code=422, detail="finished_at must not precede started_at.")

    run_history_store = create_console_store()
    run_window = RunAttemptWindow(
        repo_id=repo_id,
        issue_number=issue_number,
        started_at=parsed_started_at,
        finished_at=parsed_finished_at,
        record_id=record_id,
        invocation_run_id=invocation_run_id if record_id is None else None,
    )
    attempts = load_run_attempt_details(
        run_history_store=run_history_store,
        run_window=run_window,
    )
    invocations = load_run_invocation_details(
        run_history_store=run_history_store,
        run_window=run_window,
        open_window=finished_at is None,
    )
    return {
        **(
            {"workflow_steps": load_workflow_steps(run_history_store, run_window)}
            if run_window.invocation_run_id and run_window.invocation_run_id.startswith("workflow:")
            else {}
        ),
        "attempts": jsonable_encoder(attempts),
        "invocations": jsonable_encoder(invocations),
    }


def _parse_timestamp(timestamp: str) -> datetime | None:
    """解析带时区的 ISO-8601 时间戳。"""
    try:
        parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed_timestamp.tzinfo is None:
        return None
    return parsed_timestamp


@router.get("/agent-runner/console/runs/invocation-content")
def get_invocation_content(
    request: Request, repo_id: str, issue_number: int, invocation_id: str
) -> JSONResponse:
    """限定本机同源控制台按调用标识读取可见消息，禁止缓存。"""
    if (
        not request.client
        or request.client.host not in LOOPBACK_HOSTS
        or request.url.hostname not in LOOPBACK_HOSTS
        or request.headers.get("sec-fetch-site") not in (None, "same-origin")
        or request.headers.get("origin") not in (None, str(request.base_url).rstrip("/"))
    ):
        raise HTTPException(status_code=403, detail="仅本机 Console 可读取会话原文。")
    return JSONResponse(
        load_invocation_content(repo_id, issue_number, invocation_id),
        headers={"Cache-Control": "private, no-store"},
    )
