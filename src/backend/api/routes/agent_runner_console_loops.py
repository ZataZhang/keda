"""定时循环任务（Loop）管理终端 API。

向 Agent Runner 管理终端暴露已注册的 ``kc loop`` 列表、暂停/恢复与手动触发能力。
所有状态读写均委托给 ``backend.core.use_cases.loop_*``，保持 CLI 与 Web 共用同一份
``loop-state.json`` 事实源；时间戳按机器契约原样输出 UTC ISO 字符串，由浏览器本地化展示。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.models.loop import LoopFireResult, LoopTask
from backend.core.use_cases.agent_runner_factory import (
    build_app_config,
    create_content_generator,
    create_github_client,
    create_loop_clock,
    create_process_runner,
    load_fresh_agent_runner_settings,
)
from backend.core.use_cases.agent_runner_loop_state import JsonLoopStateStore
from backend.core.use_cases.loop_create import list_loops, set_loop_enabled
from backend.core.use_cases.loop_fire import fire_loop

router = APIRouter(tags=["agent-runner-console-loops"])


class LoopEnabledPayload(BaseModel):
    """切换定时任务启用状态的请求体。"""

    enabled: bool


def _create_loop_state_store() -> ILoopStateStore:
    """创建默认的本地 JSON 定时任务状态存储。"""
    return JsonLoopStateStore()


def _serialize_loop_task(loop_task: LoopTask) -> dict[str, Any]:
    """将领域 :class:`LoopTask` 序列化为管理终端 JSON 负载。"""
    return {
        "id": loop_task.id,
        "repo_id": loop_task.repo_id,
        "recipe_path": str(loop_task.recipe_path),
        "schedule_kind": loop_task.schedule.kind.value,
        "schedule_expression": loop_task.schedule.expression,
        "timezone_name": loop_task.timezone_name,
        "enabled": loop_task.enabled,
        "output": loop_task.output,
        "managed_by": loop_task.managed_by,
        "agent": loop_task.agent,
        "issue_type": loop_task.issue_type,
        "priority": loop_task.priority,
        "labels": list(loop_task.labels),
        "skip_when": loop_task.skip_when,
        "queue_ready": loop_task.queue_ready,
        "created_at": loop_task.created_at,
        "last_fire_at": loop_task.last_fire_at,
        "next_fire_at": loop_task.next_fire_at,
        "fire_count": loop_task.fire_count,
        "last_error": loop_task.last_error,
        "last_skip_reason": loop_task.last_skip_reason,
    }


def _serialize_fire_result(fire_result: LoopFireResult) -> dict[str, Any]:
    """将单次触发结果序列化为管理终端 JSON 负载。"""
    return {
        "loop_id": fire_result.loop_id,
        "status": fire_result.status.value,
        "issue_url": fire_result.issue_url,
        "issue_number": fire_result.issue_number,
        "relative_prd_path": (
            str(fire_result.relative_prd_path) if fire_result.relative_prd_path else None
        ),
        "skipped_reason": fire_result.skipped_reason,
        "next_fire_at": fire_result.next_fire_at,
    }


def _resolve_loop_repo_path(loop_task: LoopTask) -> Path:
    """解析定时任务对应的本地仓库路径，未注册或未启用时抛出 400。"""
    runner_settings = load_fresh_agent_runner_settings()
    repo_entry = runner_settings.repositories.get(loop_task.repo_id)
    if repo_entry is None:
        raise HTTPException(
            status_code=400,
            detail=f"Loop '{loop_task.id}' targets unknown repository '{loop_task.repo_id}'.",
        )
    if not repo_entry.enabled:
        raise HTTPException(
            status_code=400,
            detail=f"Loop '{loop_task.id}' targets disabled repository '{loop_task.repo_id}'.",
        )
    return Path(repo_entry.path).expanduser().resolve()


@router.get("/agent-runner/console/loops")
def list_console_loops() -> dict[str, Any]:
    """列出本机已注册的全部定时循环任务。"""
    state_store = _create_loop_state_store()
    loop_tasks = list_loops(state_store=state_store)
    return {"loops": [_serialize_loop_task(loop_task) for loop_task in loop_tasks]}


@router.patch("/agent-runner/console/loops/{loop_id}")
def update_console_loop_enabled(loop_id: str, payload: LoopEnabledPayload) -> dict[str, Any]:
    """暂停或恢复指定的定时循环任务。"""
    state_store = _create_loop_state_store()
    try:
        updated_task = set_loop_enabled(
            loop_id,
            state_store=state_store,
            enabled=payload.enabled,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"loop": _serialize_loop_task(updated_task)}


@router.post("/agent-runner/console/loops/{loop_id}/run")
def run_console_loop_now(loop_id: str) -> dict[str, Any]:
    """立即手动触发一次指定定时循环任务。"""
    state_store = _create_loop_state_store()
    state_store.load()
    target_task = state_store.get_task(loop_id)
    if target_task is None:
        raise HTTPException(status_code=404, detail=f"Loop '{loop_id}' is not registered.")
    repo_path = _resolve_loop_repo_path(target_task)
    process_runner = create_process_runner()
    github_client = create_github_client(repo_path, process_runner)
    content_generator = create_content_generator(process_runner)
    app_config = build_app_config()
    try:
        fire_result = fire_loop(
            target_task,
            repo_path=repo_path,
            github_client=github_client,
            process_runner=process_runner,
            state_store=state_store,
            clock=create_loop_clock(),
            content_generator=content_generator,
            labels_config=app_config.labels,
            agents=app_config.agents,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    state_store.load()
    refreshed_task = state_store.get_task(loop_id) or target_task
    return {
        "result": _serialize_fire_result(fire_result),
        "loop": _serialize_loop_task(refreshed_task),
    }
