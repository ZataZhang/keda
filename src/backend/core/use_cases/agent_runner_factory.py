"""agent runner 配置装配 / 工厂能力的 core 编排入口（薄 facade）。

按四层依赖方向（``api → core → engines → infrastructure``），``api/`` 只依赖
``core/``，本模块把下层实现转发给上层。``core/`` 静态依赖 ``engines/`` 是
允许的（见 ``docs/ai-standards/architecture.md``），不再用 ``importlib``
动态加载：依赖因此对检查器、IDE 与类型检查都可见。本模块只做层次归位，
不新增编排逻辑；各名字语义以
:mod:`backend.engines.agent_runner.factory` 为准。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from types import SimpleNamespace

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.workflow import WorkflowCapability, WorkflowNode
from backend.core.use_cases.workflow_control import WorkflowControlService
from backend.core.use_cases.workflow_definitions import WorkflowDefinitionService
from backend.core.use_cases.workflow_execution import (
    IWorkflowCapabilityExecutor,
    WorkflowExecutionService,
)
from backend.engines.agent_runner.factories import (
    RecoveryStorageError,
    open_read_only_console_store,
)
from backend.engines.agent_runner.factory import (
    build_app_config,
    build_app_config_from_settings,
    collect_repository_own_presets,
    create_backlog_store,
    create_console_store,
    create_content_generator,
    create_event_sink,
    create_foreground_session_launcher,
    create_github_api_budget,
    create_github_client,
    create_lifecycle_settings_editor,
    create_loop_clock,
    create_loop_state_store,
    create_machine_identity_store,
    create_planner_runner,
    create_preview_process_manager,
    create_process_runner,
    create_process_supervisor,
    create_registry_editor,
    create_repl_command_executor,
    create_repository_autopilot_settings_editor,
    create_runner_recovery_store,
    create_transcript_runner,
    create_workflow_run_store,
    daily_log_path,
    ensure_standard_executable_path,
    find_repository_match_for_path,
    get_agent_runner_settings,
    get_agent_runner_status_data,
    load_fresh_agent_runner_settings,
    load_local_override_lifecycle_preset_stages,
    logger,
    prepare_native_session_plan,
    resolve_console_spawn_cwd,
    resolve_issue_from_prd_target,
    resolve_project_root_path,
    resolve_registry_config_toml_path,
    resolve_repository_targets,
    resolve_repository_targets_with_diagnostics,
    write_deliberation_outputs,
)
from backend.engines.agent_runner.hosted_console_composition import (
    build_hosted_console_service,
    create_hosted_console_service,
    hosted_console_enabled,
    issue_hosted_bootstrap_code,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_capability_executors import (
    WorkflowRuntimeContext,
    create_workflow_capability_executors,
)
from backend.engines.agent_runner.workflow_goal import (
    GoalCapabilityRequest,
    WorkflowGoalControlAdapter,
    select_goal_driver,
)
from backend.engines.agent_runner.workflow_local_capabilities import standalone_agent_config
from backend.infrastructure import agent_usage_rules
from backend.infrastructure.agent_session_content import (
    SessionWindow,
    read_kimi_usage,
    read_visible_turn,
)
from backend.infrastructure.agent_usage_runtime import run_with_usage
from backend.infrastructure.config.workflow_definitions import (
    DELIVERY_STEP_NAMES,
    JsonWorkflowDefinitionRepository,
    load_delivery_steps,
)
from backend.infrastructure.github_etag_probe import probe_github_etag
from backend.infrastructure.invocation_content_sidecar import (
    InvocationSidecarContent,
    read_invocation_sidecar,
    resolve_sidecar_root,
    write_invocation_sidecar,
)


def create_workflow_definition_service() -> WorkflowDefinitionService:
    """装配 CLI 与 Console 共用的工作流定义服务。

    Returns:
        绑定内置能力目录和 JSON 文件仓库的定义服务。
    """
    return WorkflowDefinitionService(
        repository=JsonWorkflowDefinitionRepository(),
        capabilities=workflow_capability_catalog(),
    )


def preview_workflow_goal(
    runtime: WorkflowRuntimeContext,
    node: WorkflowNode,
    requested_strategy: str,
) -> dict[str, object]:
    """按独立自定义节点的真实配置预览 Goal 驱动。

    Args:
        runtime: 当前注册仓库的配置和真实进程端口。
        node: 待保存的 Agent 节点。
        requested_strategy: 用户选择的 auto、native 或 managed。

    Returns:
        实际 Agent 配置、驱动选择和逐项能力限制。
    """
    current_config = runtime.config.for_next_agent_stage()
    effective_config = standalone_agent_config(
        SimpleNamespace(node=node, inputs={}), current_config
    )
    candidates = ("native", "managed") if requested_strategy == "auto" else (requested_strategy,)
    selection = select_goal_driver(
        GoalCapabilityRequest(
            effective=effective_config,
            config=current_config,
            repository_root=runtime.repository_root,
            process_runner=runtime.process_runner,
            requested_strategy=requested_strategy,
            candidate_drivers=candidates,
        )
    )
    return {**selection.as_dict(), "effective_agent_config": effective_config}


def create_workflow_execution_service(
    runtime: WorkflowRuntimeContext,
    *,
    store: IWorkflowRunStore | None = None,
) -> WorkflowExecutionService:
    """装配使用现有 Agent、工具和持久账本的节点调度器。"""
    from backend.core.use_cases.delivery_supervision import (
        SUPERVISION_CAPABILITY,
        DeliverySupervision,
    )

    return create_workflow_engine(
        {**workflow_capability_catalog(), SUPERVISION_CAPABILITY.id: SUPERVISION_CAPABILITY},
        {
            **create_workflow_capability_executors(runtime),
            SUPERVISION_CAPABILITY.id: DeliverySupervision(runtime),
        },
        store=store,
    )


def create_workflow_control_service(runtime: WorkflowRuntimeContext) -> WorkflowControlService:
    """装配与节点执行器共用存储和恢复入口的会话控制用例。"""
    execution_service = create_workflow_execution_service(runtime)
    return WorkflowControlService(
        create_workflow_run_store(),
        WorkflowGoalControlAdapter(runtime),
        repository_id=runtime.repository_id,
        resume=lambda run_id: execution_service.process_run(
            run_id,
            runtime.repository_root,
            force_waiting=True,
            explicit_resume=True,
            fail_if_claimed=True,
        ),
    )


def create_workflow_engine(
    capabilities: Mapping[str, WorkflowCapability],
    executors: Mapping[str, IWorkflowCapabilityExecutor],
    *,
    store: IWorkflowRunStore | None = None,
) -> WorkflowExecutionService:
    """为所有流程装配相同的运行存储与调用账本。"""
    try:
        invocation_store = create_console_store()
    except Exception:  # noqa: BLE001 - 旁路观测故障不得中断执行或回放。
        logging.getLogger(__name__).warning("工作流调用账本不可用", exc_info=True)
        invocation_store = None
    return WorkflowExecutionService(
        invocation_store=invocation_store,
        store=store if store is not None else create_workflow_run_store(),
        capabilities=capabilities,
        executors=executors,
    )


__all__ = [
    "agent_usage_rules",
    "run_with_usage",
    "SessionWindow",
    "InvocationSidecarContent",
    "read_invocation_sidecar",
    "read_kimi_usage",
    "read_visible_turn",
    "resolve_sidecar_root",
    "write_invocation_sidecar",
    "RecoveryStorageError",
    "build_app_config",
    "build_app_config_from_settings",
    "collect_repository_own_presets",
    "build_hosted_console_service",
    "create_console_store",
    "open_read_only_console_store",
    "create_runner_recovery_store",
    "create_workflow_definition_service",
    "preview_workflow_goal",
    "DELIVERY_STEP_NAMES",
    "load_delivery_steps",
    "create_workflow_execution_service",
    "create_workflow_control_service",
    "create_workflow_engine",
    "create_workflow_run_store",
    "create_content_generator",
    "create_event_sink",
    "create_foreground_session_launcher",
    "create_github_client",
    "create_hosted_console_service",
    "hosted_console_enabled",
    "issue_hosted_bootstrap_code",
    "create_machine_identity_store",
    "create_lifecycle_settings_editor",
    "create_github_api_budget",
    "create_loop_clock",
    "create_loop_state_store",
    "create_planner_runner",
    "create_preview_process_manager",
    "create_process_runner",
    "create_process_supervisor",
    "create_registry_editor",
    "create_repository_autopilot_settings_editor",
    "create_repl_command_executor",
    "create_backlog_store",
    "create_transcript_runner",
    "daily_log_path",
    "ensure_standard_executable_path",
    "find_repository_match_for_path",
    "get_agent_runner_settings",
    "get_agent_runner_status_data",
    "load_fresh_agent_runner_settings",
    "load_local_override_lifecycle_preset_stages",
    "logger",
    "probe_github_etag",
    "prepare_native_session_plan",
    "resolve_console_spawn_cwd",
    "resolve_issue_from_prd_target",
    "resolve_project_root_path",
    "resolve_registry_config_toml_path",
    "resolve_repository_targets",
    "resolve_repository_targets_with_diagnostics",
    "write_deliberation_outputs",
]
