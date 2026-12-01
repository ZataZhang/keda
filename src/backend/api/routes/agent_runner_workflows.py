"""工作流定义和能力目录的只读 Console API。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder

from backend.core.use_cases.agent_runner_factory import (
    create_workflow_definition_service,
    create_workflow_run_store,
    load_fresh_agent_runner_settings,
    resolve_repository_targets_with_diagnostics,
)

router = APIRouter(tags=["agent-runner-workflows"])


def _repository_root_for(repo_id: str | None) -> Path:
    """解析可选仓库视角；全局视角只读取内置模板。"""
    if repo_id is None:
        return Path.cwd().resolve()
    repository_contexts, _failures = resolve_repository_targets_with_diagnostics(
        load_fresh_agent_runner_settings()
    )
    for repository_context in repository_contexts:
        if repository_context.repo_id == repo_id:
            return repository_context.repo_path
    raise HTTPException(status_code=404, detail=f"仓库 {repo_id} 不存在或未启用。")


@router.get("/agent-runner/workflow-capabilities")
def get_workflow_capabilities() -> dict[str, object]:
    """列出已注册工作流能力与恢复契约。"""
    return {
        "capabilities": [
            capability.model_dump(mode="json")
            for capability in create_workflow_definition_service().capabilities.values()
        ]
    }


@router.get("/agent-runner/workflows")
def list_workflows(repo_id: str | None = None) -> dict[str, object]:
    """返回内置模板及目标仓库定义，来源与 revision 随定义一并返回。"""
    definition_service = create_workflow_definition_service()
    try:
        workflow_rows = definition_service.list(_repository_root_for(repo_id))
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "workflows": [
            {"definition": jsonable_encoder(definition), "source": source}
            for definition, source in workflow_rows
        ]
    }


@router.get("/agent-runner/workflows/{workflow_id}")
def get_workflow(workflow_id: str, repo_id: str | None = None) -> dict[str, object]:
    """按稳定 ID 读取一份工作流定义。"""
    definition_service = create_workflow_definition_service()
    try:
        definition, source = definition_service.get(_repository_root_for(repo_id), workflow_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"definition": jsonable_encoder(definition), "source": source}


@router.get("/agent-runner/workflow-runs/{run_id}")
def get_workflow_run(run_id: str) -> dict[str, object]:
    """返回冻结定义、激活轨迹、真实调用配置与等待/核对位置。"""
    workflow_store = create_workflow_run_store()
    workflow_run = workflow_store.get_run(run_id)
    if workflow_run is None:
        raise HTTPException(status_code=404, detail=f"找不到工作流运行 {run_id}。")
    return {
        "run": jsonable_encoder(workflow_run),
        "executions": jsonable_encoder(workflow_store.list_executions(run_id)),
        "attempts": jsonable_encoder(workflow_store.list_attempts(run_id)),
    }


__all__ = [
    "get_workflow",
    "get_workflow_capabilities",
    "get_workflow_run",
    "list_workflows",
    "router",
]
