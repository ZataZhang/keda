"""工作流定义和能力目录的只读 Console API。"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field

from backend.core.use_cases.agent_runner_factory import (
    DELIVERY_STEP_NAMES,
    create_workflow_definition_service,
    create_workflow_run_store,
    load_delivery_steps,
    load_fresh_agent_runner_settings,
    open_read_only_console_store,
    resolve_repository_targets_with_diagnostics,
)
from backend.core.use_cases.workflow_control import (
    WorkflowControlConflictError,
    WorkflowControlRequest,
)
from backend.core.use_cases.workflow_definitions import with_workflow_revision
from backend.core.use_cases.workflow_invocations import (
    workflow_child_progress,
    workflow_invocations,
    workflow_issue_number,
)

router = APIRouter(tags=["agent-runner-workflows"])


class WorkflowReviewResponse(BaseModel):
    """工作流人工等待节点的通用响应载荷。"""

    model_config = ConfigDict(extra="forbid")

    decision: str = Field(pattern="^(approved|rework)$")
    feedback: str | None = None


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


def _workflow_runtime_for_run(workflow_run: object) -> object:
    """按运行所属仓库创建控制与人工响应共用的运行时。"""
    repository_contexts, _failures = resolve_repository_targets_with_diagnostics(
        load_fresh_agent_runner_settings()
    )
    repository_context = next(
        (
            context
            for context in repository_contexts
            if context.repo_id == workflow_run.repository_id
        ),
        None,
    )
    if repository_context is None:
        raise HTTPException(status_code=404, detail="该运行所属仓库未启用或不可用。")
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_content_generator,
        create_github_client,
        create_process_runner,
        create_runner_recovery_store,
    )

    process_runner = create_process_runner()
    github_client = None
    issue = None
    if workflow_run.issue_number is not None:
        github_client = create_github_client(repository_context.repo_path, process_runner)
        issue = github_client.get_issue(workflow_run.issue_number)
    return WorkflowRuntimeContext(
        repository_id=repository_context.repo_id,
        repository_root=repository_context.repo_path,
        config=repository_context.config,
        issue=issue,
        github_client=github_client,
        process_runner=process_runner,
        recovery_store=create_runner_recovery_store(),
        content_generator=create_content_generator(
            process_runner, config=repository_context.config
        ),
    )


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
def list_workflows(repo_id: str | None = None, include_system: bool = False) -> dict[str, object]:
    """返回内置模板及目标仓库定义，来源与 revision 随定义一并返回。"""
    definition_service = create_workflow_definition_service()
    try:
        workflow_rows = definition_service.list(_repository_root_for(repo_id))
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # 只读目录按需展示私有图，不能让建单和配置入口把它们作为可选模板。
    if include_system:
        from backend.core.use_cases.agent_runner_supervisor import supervision_graph

        workflow_rows = (
            [
                (with_workflow_revision(load_delivery_steps(name)), "system")
                for name in DELIVERY_STEP_NAMES
            ]
            + [(with_workflow_revision(supervision_graph()), "system")]
            + list(workflow_rows)
        )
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


@router.get("/agent-runner/workflow-runs")
def list_workflow_runs(
    repo_id: str | None = None,
    workflow_id: str | None = None,
    state: str | None = None,
    standalone: bool | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, object]:
    """列出本地工作流任务，可按工作流、状态或独立运行筛选。"""
    try:
        workflow_runs = create_workflow_run_store().list_runs(
            repository_id=repo_id,
            workflow_id=workflow_id,
            state=state,
            standalone=standalone,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "runs": [
            {**jsonable_encoder(run), "display_issue_number": workflow_issue_number(run)}
            for run in workflow_runs
        ]
    }


@router.get("/agent-runner/workflow-runs/{run_id}")
def get_workflow_run(run_id: str) -> dict[str, object]:
    """返回冻结定义、激活轨迹、真实调用配置与等待/核对位置。"""
    workflow_store = create_workflow_run_store()
    workflow_run = workflow_store.get_run(run_id)
    if workflow_run is None:
        raise HTTPException(status_code=404, detail=f"找不到工作流运行 {run_id}。")
    return {
        "children": jsonable_encoder(workflow_child_progress(workflow_run, workflow_store)),
        "run": {
            **jsonable_encoder(workflow_run),
            "display_issue_number": workflow_issue_number(workflow_run),
        },
        "invocations": jsonable_encoder(
            workflow_invocations(
                workflow_run,
                lambda: open_read_only_console_store(
                    load_fresh_agent_runner_settings().console.history_db_path
                ),
            )
        ),
        "executions": jsonable_encoder(workflow_store.list_executions(run_id)),
        "attempts": jsonable_encoder(workflow_store.list_attempts(run_id)),
        "controls": jsonable_encoder(workflow_store.list_workflow_controls(run_id)),
    }


@router.post("/agent-runner/workflow-runs/{run_id}/control")
def control_workflow_run(run_id: str, request: WorkflowControlRequest) -> dict[str, object]:
    """按精确执行身份和状态版本投递控制，返回真实回执。"""
    workflow_store = create_workflow_run_store()
    workflow_run = workflow_store.get_run(run_id)
    if workflow_run is None:
        raise HTTPException(status_code=404, detail=f"找不到工作流运行 {run_id}。")
    from backend.core.use_cases.agent_runner_factory import create_workflow_control_service

    try:
        receipt = create_workflow_control_service(_workflow_runtime_for_run(workflow_run)).execute(
            request, run_id=run_id
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except WorkflowControlConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    current_run = workflow_store.get_run(run_id)
    return {
        "receipt": jsonable_encoder(receipt),
        "run": jsonable_encoder(current_run),
        "executions": jsonable_encoder(workflow_store.list_executions(run_id)),
        "attempts": jsonable_encoder(workflow_store.list_attempts(run_id)),
        "controls": jsonable_encoder(workflow_store.list_workflow_controls(run_id)),
    }


@router.post("/agent-runner/workflow-runs/{run_id}/respond")
def respond_to_workflow_run(
    run_id: str,
    response: WorkflowReviewResponse,
) -> dict[str, object]:
    """提交 approved/rework 人工响应并继续持久化运行。"""
    workflow_store = create_workflow_run_store()
    workflow_run = workflow_store.get_run(run_id)
    if workflow_run is None:
        raise HTTPException(status_code=404, detail=f"找不到工作流运行 {run_id}。")
    from backend.core.use_cases.agent_runner_factory import create_workflow_execution_service

    try:
        runtime = _workflow_runtime_for_run(workflow_run)
        updated_run = create_workflow_execution_service(runtime).submit_human_review(
            run_id,
            runtime.repository_root,
            decision=response.decision,
            feedback=response.feedback,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "run": jsonable_encoder(updated_run),
        "executions": jsonable_encoder(workflow_store.list_executions(run_id)),
        "attempts": jsonable_encoder(workflow_store.list_attempts(run_id)),
    }


__all__ = [
    "control_workflow_run",
    "get_workflow",
    "get_workflow_capabilities",
    "get_workflow_run",
    "list_workflow_runs",
    "list_workflows",
    "respond_to_workflow_run",
    "router",
]
