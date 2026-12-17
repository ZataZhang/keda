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

from backend.core.shared.interfaces.loop_memory import ILoopMemoryStore, LoopMemoryScope
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.interfaces.runner_console import RunnerProcessKind
from backend.core.shared.models.loop import LoopFireResult, LoopTask
from backend.core.use_cases.agent_runner_factory import (
    build_app_config,
    create_console_store,
    create_content_generator,
    create_github_client,
    create_loop_clock,
    create_process_runner,
    create_process_supervisor,
    load_fresh_agent_runner_settings,
    resolve_repository_targets,
)
from backend.core.use_cases.agent_runner_loop_state import JsonLoopStateStore
from backend.core.use_cases.loop_create import list_loops, set_loop_enabled
from backend.core.use_cases.loop_fire import fire_loop
from backend.core.use_cases.loop_memory import (
    MemoryEntryNotFoundError,
    MemoryRevisionConflictError,
    loop_memory_view_payload,
    repository_identity_for_path,
    revise_loop_memory_entry,
    update_loop_memory_settings,
)
from backend.core.use_cases.loop_recipe import preview_registered_recipe

router = APIRouter(tags=["agent-runner-console-loops"])


class LoopEnabledPayload(BaseModel):
    """切换定时任务启用状态的请求体。"""

    enabled: bool


class LoopMemoryEntryPayload(BaseModel):
    """基于客户端所见 revision 更正或停用记忆条目。"""

    expected_revision: int
    action: str
    text: str | None = None


class LoopMemorySettingsPayload(BaseModel):
    """独立修改 loop memory 的学习与使用开关。"""

    expected_revision: int
    learning_enabled: bool | None = None
    use_enabled: bool | None = None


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


def _memory_scope(loop_task: LoopTask) -> tuple[ILoopMemoryStore, object]:
    """从注册 loop 身份解析本机 scope；HTTP 不接受物理路径或 repository_identity。"""
    repo_path = _resolve_loop_repo_path(loop_task)
    memory_store = create_console_store()
    scope = memory_store.ensure_loop_memory_scope(
        LoopMemoryScope(
            repository_identity=repository_identity_for_path(str(repo_path)),
            repo_id=loop_task.repo_id,
            scope_id=loop_task.memory_scope_id,
            loop_id=loop_task.id,
            created_at=loop_task.created_at,
            updated_at=loop_task.created_at,
        )
    )
    return memory_store, scope


def _registered_loop(loop_id: str, state_store: ILoopStateStore) -> LoopTask:
    """从本机注册表按 ID 查找任务。"""
    state_store.load()
    loop_task = state_store.get_task(loop_id)
    if loop_task is None:
        raise HTTPException(status_code=404, detail=f"Loop '{loop_id}' is not registered.")
    return loop_task


def _memory_scope_for_loop(loop_id: str):
    """只从本机 loop 注册表解析目标 scope。"""
    return _memory_scope(_registered_loop(loop_id, _create_loop_state_store()))


def _memory_view_response(memory_store, scope, loop_id: str) -> dict[str, Any]:
    """读取并序列化指定 loop 当前的本机记忆视图。"""
    view = memory_store.get_loop_memory_view(
        repository_identity=scope.repository_identity,
        scope_id=scope.scope_id,
    )
    if view is None:
        raise HTTPException(status_code=404, detail=f"Loop '{loop_id}' memory is unavailable.")
    return _serialize_memory_view(view)


def _revise_memory_entry_response(
    loop_id: str, entry_id: str, payload: LoopMemoryEntryPayload
) -> dict[str, Any]:
    """用 core CAS 规则更改条目，并返回持久化后的统一视图。"""
    memory_store, scope = _memory_scope_for_loop(loop_id)
    try:
        revise_loop_memory_entry(
            store=memory_store,
            repository_identity=scope.repository_identity,
            scope_id=scope.scope_id,
            entry_id=entry_id,
            expected_revision=payload.expected_revision,
            action=payload.action,
            text=payload.text,
        )
    except MemoryRevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except MemoryEntryNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _memory_view_response(memory_store, scope, loop_id)


def _serialize_memory_view(view) -> dict[str, Any]:
    """输出管理 DTO，来源只含标识与类型，不返回原始事件载荷。"""
    return loop_memory_view_payload(view, worker_status=_memory_worker_status())


def _memory_worker_status() -> str:
    """Read the reserved whole-machine memory worker record."""
    records = [
        record
        for record in create_process_supervisor().list_processes()
        if record.repo_id == "__global__"
        and getattr(record.kind, "value", record.kind) == RunnerProcessKind.MEMORY_WORKER.value
    ]
    return records[0].status if records else "stopped"


@router.get("/agent-runner/console/loops")
def list_console_loops() -> dict[str, Any]:
    """列出本机已注册的全部定时循环任务。"""
    state_store = _create_loop_state_store()
    loop_tasks = list_loops(state_store=state_store)
    return {"loops": [_serialize_loop_task(loop_task) for loop_task in loop_tasks]}


@router.get("/agent-runner/console/loops/{loop_id}/detail")
def get_console_loop_detail(loop_id: str) -> dict[str, Any]:
    """按需查看任务模板和 Runner 合并设置，禁止客户端传入文件路径。

    Args:
        loop_id: 本机已注册的任务 ID。

    Returns:
        注册配置、合并策略与未渲染的任务正文，正文不可用时仍返回注册信息。

    Raises:
        HTTPException: 注册表中没有此任务。
    """
    task = _registered_loop(loop_id, _create_loop_state_store())
    config = build_app_config()
    result = {
        "loop": _serialize_loop_task(task),
        "auto_merge": config.safety.auto_merge,
        "autopilot": config.autopilot.enabled,
        "auto_merge_label": config.labels.auto_merge,
        "prd_auto_merge_label": config.labels.prd_auto_merge,
        "body": None,
        "recipe_labels": [],
        "recipe_error": None,
    }
    try:
        recipe = preview_registered_recipe(
            task, _resolve_loop_repo_path(task), agents=config.agents
        )
    except (OSError, ValueError, RuntimeError, HTTPException):
        result["recipe_error"] = "无法预览配方，请检查仓库、文件路径及配方中的任务和仓库 ID。"
    else:
        result["body"] = recipe.body_template
        result["recipe_labels"] = list(recipe.all_labels())
    return result


@router.get("/agent-runner/console/loops/{loop_id}/memory")
def get_console_loop_memory(loop_id: str) -> dict[str, Any]:
    """读取指定注册 loop 的当前本机记忆 revision。"""
    memory_store, scope = _memory_scope_for_loop(loop_id)
    return _memory_view_response(memory_store, scope, loop_id)


@router.patch("/agent-runner/console/loops/{loop_id}/memory/entries/{entry_id}")
def patch_console_loop_memory_entry(
    loop_id: str, entry_id: str, payload: LoopMemoryEntryPayload
) -> dict[str, Any]:
    """按 revision CAS 更正或停用条目。"""
    if payload.action not in {"update", "disable"}:
        raise HTTPException(status_code=422, detail="action must be update or disable.")
    return _revise_memory_entry_response(loop_id, entry_id, payload)


@router.delete("/agent-runner/console/loops/{loop_id}/memory/entries/{entry_id}")
def delete_console_loop_memory_entry(
    loop_id: str, entry_id: str, expected_revision: int
) -> dict[str, Any]:
    """逻辑删除条目并写 tombstone，阻止历史材料自动复活。"""
    payload = LoopMemoryEntryPayload(
        expected_revision=expected_revision,
        action="delete",
    )
    return _revise_memory_entry_response(loop_id, entry_id, payload)


@router.patch("/agent-runner/console/loops/{loop_id}/memory/settings")
def patch_console_loop_memory_settings(
    loop_id: str, payload: LoopMemorySettingsPayload
) -> dict[str, Any]:
    """单独修改学习或使用开关；二者均不暂停业务 loop。"""
    if payload.learning_enabled is None and payload.use_enabled is None:
        raise HTTPException(status_code=422, detail="At least one setting must be provided.")
    memory_store, scope = _memory_scope_for_loop(loop_id)
    try:
        update_loop_memory_settings(
            store=memory_store,
            repository_identity=scope.repository_identity,
            scope_id=scope.scope_id,
            expected_revision=payload.expected_revision,
            learning_enabled=payload.learning_enabled,
            use_enabled=payload.use_enabled,
        )
    except MemoryRevisionConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _memory_view_response(memory_store, scope, loop_id)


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
    target_task = _registered_loop(loop_id, state_store)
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
            memory_enabled=_loop_memory_enabled(target_task),
            publication_config=app_config,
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


def _loop_memory_enabled(loop_task: LoopTask) -> bool:
    """读取 loop 注册仓库的总记忆开关，不接受请求方传入路径。"""
    runner_settings = load_fresh_agent_runner_settings()
    contexts = resolve_repository_targets(runner_settings, repo_id=loop_task.repo_id)
    if not contexts:
        return False
    return contexts[0].config.memory.enabled
