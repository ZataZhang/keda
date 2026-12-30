"""可配置工作流定义的 CLI 读取与修改命令。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.api import cli as _cli
from backend.api.cli_console import console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_commands.workflow_output import (
    render_workflow_run_result,
    workflow_run_payload,
)
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowEdge, WorkflowNode
from backend.core.use_cases.agent_runner_factory import (
    create_workflow_definition_service,
)
from backend.core.use_cases.workflow_control import (
    WorkflowControlConflictError,
    WorkflowControlRequest,
    WorkflowControlStatus,
)
from backend.core.use_cases.workflow_definitions import (
    AddWorkflowNodeRequest,
    ApplyWorkflowRequest,
    ConnectWorkflowNodesRequest,
    CreateWorkflowRequest,
    UpdateWorkflowNodeRequest,
    WorkflowDefinitionError,
    WorkflowRevisionConflict,
)
from backend.core.use_cases.workflow_node_insert import (
    InsertShortcutRequest,
    InsertWorkflowNodeRequest,
    build_shortcut_node,
    insert_workflow_node,
)


def run_workflow_command(ctx: ParsedCommandContext) -> int:
    """执行一个工作流定义命令并使用统一的人读/JSON 输出。"""
    service = create_workflow_definition_service()
    repository_contexts = _cli._resolve_cli_repository_targets(
        parsed=ctx.parsed,
        runner_settings=ctx.runner_settings,
        repo_id=ctx.repo_id,
        repo_override=ctx.repo_override,
    )
    if len(repository_contexts) != 1:
        raise CliError(
            "kc workflow requires exactly one target repository. Use --repo or --repo-id.",
            code=ExitCode.USAGE,
            suggestion="kc workflow list --repo <path>",
        )
    repository_root = repository_contexts[0].repo_path
    action = ctx.parsed.workflow_action
    workflow_id = getattr(ctx.parsed, "workflow_id", None)

    try:
        if action == "resume":
            payload = _resume_persisted_workflow_run(ctx, repository_contexts[0])
        elif action == "run":
            payload = _start_standalone_workflow_run(ctx, repository_contexts[0])
        elif action == "runs":
            run_store = _workflow_run_store()
            payload = {
                "runs": [
                    workflow_run.model_dump(mode="json")
                    for workflow_run in run_store.list_runs(
                        repository_id=repository_contexts[0].repo_id,
                        workflow_id=ctx.parsed.workflow,
                        state=ctx.parsed.state,
                        standalone=True if ctx.parsed.standalone else None,
                    )
                ]
            }
        elif action == "run-show":
            run_store = _workflow_run_store()
            workflow_run = run_store.get_run(ctx.parsed.run_id)
            if workflow_run is None:
                raise FileNotFoundError(f"找不到工作流运行：{ctx.parsed.run_id}。")
            payload = workflow_run_payload(run_store, workflow_run)
        elif action == "control":
            payload = _control_standalone_workflow_run(ctx, repository_contexts[0])
        elif action == "cancel":
            run_store = _workflow_run_store()
            workflow_run = run_store.get_run(ctx.parsed.run_id)
            if workflow_run is None:
                raise FileNotFoundError(f"找不到工作流运行：{ctx.parsed.run_id}。")
            if workflow_run.repository_id != repository_contexts[0].repo_id:
                raise ValueError("所选仓库与该工作流运行的所属仓库不一致。")
            cancelled_run = run_store.cancel_run(
                ctx.parsed.run_id, reason="操作员通过 workflow cancel 接管并取消自动续跑。"
            )
            payload = workflow_run_payload(run_store, cancelled_run)
        elif action == "respond":
            payload = _respond_to_standalone_workflow_run(ctx, repository_contexts)
        elif action == "capabilities":
            capability_rows = [
                capability.model_dump(mode="json") for capability in service.capabilities.values()
            ]
            payload: Any = {"capabilities": capability_rows}
        elif action == "list":
            workflow_rows = [
                {"definition": definition.model_dump(mode="json"), "source": source}
                for definition, source in service.list(repository_root)
            ]
            payload = {"workflows": workflow_rows}
        elif action == "show":
            definition, source = service.get(repository_root, workflow_id)
            payload = {"definition": definition.model_dump(mode="json"), "source": source}
        elif action == "validate":
            definition = service.validate(repository_root, workflow_id)
            payload = {"valid": True, "id": definition.id, "revision": definition.revision}
        elif action == "create":
            definition = service.create(
                CreateWorkflowRequest(repository_root, workflow_id, ctx.parsed.template_id)
            )
            payload = {"definition": definition.model_dump(mode="json"), "source": "repository"}
        elif action == "apply":
            definition_file = Path(ctx.parsed.file).expanduser().resolve()
            definition = WorkflowDefinition.model_validate_json(
                definition_file.read_text(encoding="utf-8")
            )
            saved_definition = service.apply(
                ApplyWorkflowRequest(
                    repository_root,
                    definition,
                    ctx.parsed.expected_revision,
                    create_if_missing=ctx.parsed.create,
                )
            )
            payload = {
                "definition": saved_definition.model_dump(mode="json"),
                "source": "repository",
            }
        elif action == "node-add":
            node = _load_workflow_node(Path(ctx.parsed.spec))
            definition = service.add_node(
                AddWorkflowNodeRequest(
                    repository_root,
                    workflow_id,
                    node,
                    ctx.parsed.expected_revision,
                )
            )
            payload = {"definition": definition.model_dump(mode="json")}
        elif action == "node-insert":
            spec_node = _load_workflow_node(Path(ctx.parsed.spec)) if ctx.parsed.spec else None
            shortcut = build_shortcut_node(
                InsertShortcutRequest(
                    node_id=ctx.parsed.node_id,
                    node_name=ctx.parsed.node_name,
                    command_text=ctx.parsed.command_text,
                    prompt_text=ctx.parsed.prompt_text,
                    agent_name=ctx.parsed.agent_name,
                    node_type=ctx.parsed.node_type,
                    spec_node=spec_node,
                    continue_on=ctx.parsed.continue_on,
                )
            )
            insert_result = insert_workflow_node(
                service,
                InsertWorkflowNodeRequest(
                    repository_root,
                    workflow_id,
                    shortcut.node,
                    shortcut.continue_on,
                    ctx.parsed.after_node,
                    ctx.parsed.before_node,
                    ctx.parsed.on_result,
                    ctx.parsed.expected_revision,
                ),
            )
            payload = {
                "definition": insert_result.definition.model_dump(mode="json"),
                "source": "repository",
                "replaced_edge": insert_result.replaced_edge.model_dump(mode="json"),
                "inserted_edges": [
                    workflow_edge.model_dump(mode="json")
                    for workflow_edge in insert_result.inserted_edges
                ],
            }
        elif action == "node-update":
            node = _load_workflow_node(Path(ctx.parsed.spec))
            definition = service.update_node(
                UpdateWorkflowNodeRequest(
                    repository_root,
                    workflow_id,
                    ctx.parsed.node_id,
                    node,
                    ctx.parsed.expected_revision,
                )
            )
            payload = {"definition": definition.model_dump(mode="json")}
        elif action == "connect":
            edge = WorkflowEdge(
                source=ctx.parsed.source_node,
                on_result=ctx.parsed.on_result,
                target=ctx.parsed.target_node,
            )
            definition = service.connect(
                ConnectWorkflowNodesRequest(
                    repository_root,
                    workflow_id,
                    edge,
                    ctx.parsed.expected_revision,
                )
            )
            payload = {"definition": definition.model_dump(mode="json")}
        else:
            raise CliError(f"不支持的 workflow 操作：{action}。", code=ExitCode.USAGE)
    except FileNotFoundError as exc:
        raise CliError(str(exc), code=ExitCode.NOT_FOUND) from exc
    except FileExistsError as exc:
        raise CliError(str(exc), code=ExitCode.CONFLICT) from exc
    except WorkflowControlConflictError as exc:
        raise CliError(str(exc), code=ExitCode.CONFLICT) from exc
    except WorkflowRevisionConflict as exc:
        raise CliError(
            str(exc),
            code=ExitCode.CONFLICT,
            suggestion=f"kc workflow show {workflow_id} --repo {repository_root}",
            retryable=True,
        ) from exc
    except (WorkflowDefinitionError, ValueError, json.JSONDecodeError) as exc:
        raise CliError(str(exc), code=ExitCode.USAGE) from exc

    emit(
        payload,
        fmt=ctx.output_format,
        human_renderer=lambda: _render_human_workflow_result(action, payload),
    )
    if action == "control":
        control_status = payload["receipt"]["status"]
        if control_status == WorkflowControlStatus.APPLIED.value:
            return int(ExitCode.SUCCESS)
        if control_status in {
            WorkflowControlStatus.REQUESTED.value,
            WorkflowControlStatus.REJECTED.value,
        }:
            return int(ExitCode.CONFLICT)
        return int(ExitCode.GENERAL)
    if action == "resume":
        resumed_state = payload["run"]["state"]
        if resumed_state == "succeeded":
            return int(ExitCode.SUCCESS)
        if resumed_state in {"waiting", "pending"}:
            return int(ExitCode.CONFLICT)
        return int(ExitCode.GENERAL)
    if action in {"run", "respond"}:
        run_payload = payload.get("run")
        run_state = run_payload.get("state") if isinstance(run_payload, dict) else None
        if run_state == "succeeded":
            return int(ExitCode.SUCCESS)
        if run_state in {"waiting", "pending", "running"}:
            return int(ExitCode.CONFLICT)
        if run_state == "failed":
            return int(ExitCode.GENERAL)
    return int(ExitCode.SUCCESS)


def _workflow_run_store() -> Any:
    """读取与 Console 共用的持久运行存储。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    return create_workflow_run_store()


def _start_standalone_workflow_run(
    ctx: ParsedCommandContext, repository_context: Any
) -> dict[str, Any]:
    """从真实 CLI 入口创建并可选推进无 Issue 工作流运行。"""
    raw_input = ctx.parsed.input_json or "{}"
    if raw_input.startswith("@"):
        input_path = Path(raw_input[1:]).expanduser()
        trigger_inputs = json.loads(input_path.read_text(encoding="utf-8"))
    else:
        trigger_inputs = json.loads(raw_input)
    if not isinstance(trigger_inputs, dict):
        raise ValueError("workflow --input 必须是 JSON 对象或 @JSON 文件。")
    from backend.api.cli_parsed_commands.runner import _with_lifecycle_reload
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_content_generator,
        create_runner_recovery_store,
        create_workflow_definition_service,
        create_workflow_execution_service,
    )
    from backend.core.use_cases.workflow_completion import definition_uses_issue_checks

    runtime_config = _with_lifecycle_reload(repository_context, ctx).config
    workflow_definition = create_workflow_definition_service().validate(
        repository_context.repo_path,
        ctx.parsed.workflow_id,
    )
    github_client = (
        ctx.github_client_factory(repository_context.repo_path)
        if definition_uses_issue_checks(workflow_definition)
        else None
    )
    runtime_context = WorkflowRuntimeContext(
        repository_id=repository_context.repo_id,
        repository_root=repository_context.repo_path,
        config=runtime_config,
        issue=None,
        github_client=github_client,
        process_runner=ctx.process_runner,
        recovery_store=create_runner_recovery_store(),
        content_generator=create_content_generator(ctx.process_runner, config=runtime_config),
    )
    execution_service = create_workflow_execution_service(runtime_context)
    max_nodes = getattr(ctx.parsed, "max_nodes", 100)
    if max_nodes < 1:
        raise ValueError("max_nodes 必须为正数。")
    workflow_run = execution_service.start_run(
        repository_id=repository_context.repo_id,
        issue_number=None,
        workflow_definition=workflow_definition,
        trigger_inputs=trigger_inputs,
    )
    if not ctx.parsed.detach:
        workflow_run = execution_service.process_run(
            workflow_run.run_id,
            repository_context.repo_path,
            max_nodes=max_nodes,
        )
    return workflow_run_payload(_workflow_run_store(), workflow_run)


def _runtime_context_for_workflow_run(
    ctx: ParsedCommandContext, repository_context: Any, workflow_run: Any
) -> Any:
    """按运行所属仓库构造执行、控制和人工响应共用的运行时。"""
    from backend.api.cli_parsed_commands.runner import _with_lifecycle_reload
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_content_generator,
        create_runner_recovery_store,
    )

    runtime_config = _with_lifecycle_reload(repository_context, ctx).config
    github_client = None
    issue = None
    if workflow_run.issue_number is not None:
        github_client = ctx.github_client_factory(repository_context.repo_path)
        issue = github_client.get_issue(workflow_run.issue_number)
        if is_human_controlled(issue.labels):
            raise CliError("Issue 已由人工接管，请先交还 Keda。", code=ExitCode.USAGE)
    else:
        from backend.core.use_cases.workflow_completion import definition_uses_issue_checks

        if definition_uses_issue_checks(workflow_run.frozen_definition):
            github_client = ctx.github_client_factory(repository_context.repo_path)
    return WorkflowRuntimeContext(
        repository_id=repository_context.repo_id,
        repository_root=repository_context.repo_path,
        config=runtime_config,
        issue=issue,
        github_client=github_client,
        process_runner=ctx.process_runner,
        recovery_store=create_runner_recovery_store(),
        content_generator=create_content_generator(ctx.process_runner, config=runtime_config),
    )


def _matching_workflow_run(ctx: ParsedCommandContext, repository_context: Any) -> Any:
    """读取目标运行并核对当前仓库归属。"""
    workflow_run = _workflow_run_store().get_run(ctx.parsed.run_id)
    if workflow_run is None:
        raise FileNotFoundError(f"找不到工作流运行：{ctx.parsed.run_id}。")
    if workflow_run.repository_id != repository_context.repo_id:
        raise WorkflowControlConflictError("所选仓库与该工作流运行的所属仓库不一致。")
    return workflow_run


def _respond_to_standalone_workflow_run(
    ctx: ParsedCommandContext, repository_contexts: list[Any]
) -> dict[str, Any]:
    """提交人工响应，并在相同仓库配置下继续推进运行。"""
    workflow_run = _matching_workflow_run(ctx, repository_contexts[0])
    runtime_context = _runtime_context_for_workflow_run(ctx, repository_contexts[0], workflow_run)
    from backend.core.use_cases.agent_runner_factory import create_workflow_execution_service

    updated_run = create_workflow_execution_service(runtime_context).submit_human_review(
        workflow_run.run_id,
        runtime_context.repository_root,
        decision=ctx.parsed.decision,
        feedback=ctx.parsed.feedback,
    )
    return workflow_run_payload(_workflow_run_store(), updated_run)


def _control_standalone_workflow_run(
    ctx: ParsedCommandContext, repository_context: Any
) -> dict[str, Any]:
    """通过同一 Core 用例投递控制并回读运行和真实回执。"""
    workflow_run = _matching_workflow_run(ctx, repository_context)
    runtime_context = _runtime_context_for_workflow_run(ctx, repository_context, workflow_run)
    from backend.core.use_cases.agent_runner_factory import create_workflow_control_service

    receipt = create_workflow_control_service(runtime_context).execute(
        WorkflowControlRequest(
            action=ctx.parsed.action,
            execution_id=ctx.parsed.execution_id,
            attempt_id=ctx.parsed.attempt_id,
            expected_state_version=ctx.parsed.expected_state_version,
            request_id=ctx.parsed.request_id,
            operator=ctx.parsed.operator,
            message=ctx.parsed.message,
        ),
        run_id=workflow_run.run_id,
    )
    run_store = _workflow_run_store()
    return {
        **workflow_run_payload(run_store, run_store.get_run(workflow_run.run_id)),
        "receipt": receipt.model_dump(mode="json"),
        "controls": [
            control.model_dump(mode="json")
            for control in run_store.list_workflow_controls(workflow_run.run_id)
        ],
    }


def _load_workflow_node(spec_path: Path) -> WorkflowNode:
    """从 UTF-8 JSON 文件解析一个节点实例。"""
    try:
        return WorkflowNode.model_validate_json(spec_path.expanduser().read_text(encoding="utf-8"))
    except OSError as exc:
        raise CliError(f"无法读取节点定义 {spec_path}: {exc}", code=ExitCode.NOT_FOUND) from exc


def _resume_persisted_workflow_run(
    ctx: ParsedCommandContext, repository_context: Any
) -> dict[str, Any]:
    """续跑指定仓库中的持久工作流，并重新查询原等待目标。"""
    from backend.api.cli_helpers import _ensure_gh_auth_or_prompt
    from backend.api.cli_parsed_commands.runner import (
        _start_coordination_heartbeat,
        _with_lifecycle_reload,
    )
    from backend.core.use_cases.agent_runner_factory import (
        WorkflowRuntimeContext,
        create_content_generator,
        create_runner_recovery_store,
        create_workflow_execution_service,
        create_workflow_run_store,
    )
    from backend.core.use_cases.workflow_execution import (
        WorkflowResumeBlockedError,
        WorkflowRunClaimedError,
    )

    run_store = create_workflow_run_store()
    workflow_run = run_store.get_run(ctx.parsed.run_id)
    if workflow_run is None:
        raise FileNotFoundError(f"找不到工作流运行：{ctx.parsed.run_id}。")
    if workflow_run.repository_id != repository_context.repo_id:
        raise CliError(
            "The selected repository does not own this workflow run.",
            code=ExitCode.USAGE,
        )
    github_client = None
    issue = None
    if workflow_run.issue_number is not None:
        _cli.require_repository_initialized(repository_context.repo_path, ctx.process_runner)
        _ensure_gh_auth_or_prompt(repository_context.repo_path, ctx.process_runner)
        github_client = ctx.github_client_factory(repository_context.repo_path)
        issue = github_client.get_issue(workflow_run.issue_number)
        if is_human_controlled(issue.labels):
            raise CliError("Issue 已由人工接管，请先交还 Keda。", code=ExitCode.USAGE)
    else:
        from backend.core.use_cases.workflow_completion import definition_uses_issue_checks

        if definition_uses_issue_checks(workflow_run.frozen_definition):
            github_client = ctx.github_client_factory(repository_context.repo_path)
    runtime_config = _with_lifecycle_reload(repository_context, ctx).config
    if issue is not None:
        from backend.core.use_cases.agent_runner_dependencies import can_resume_delivery

        if not can_resume_delivery(issue, github_client, runtime_config.labels):
            raise CliError("上游交付条件尚未满足，保留当前工作流。", code=ExitCode.CONFLICT)
    runtime_context = WorkflowRuntimeContext(
        repository_id=repository_context.repo_id,
        repository_root=repository_context.repo_path,
        config=runtime_config,
        issue=issue,
        github_client=github_client,
        process_runner=ctx.process_runner,
        recovery_store=create_runner_recovery_store(),
        content_generator=create_content_generator(ctx.process_runner, config=runtime_config),
    )
    execution_service = create_workflow_execution_service(runtime_context)
    heartbeat = (
        _start_coordination_heartbeat(ctx, [repository_context], role="run")
        if issue is not None
        else None
    )
    try:
        try:
            resumed_run = execution_service.process_run(
                workflow_run.run_id,
                repository_context.repo_path,
                force_waiting=True,
                explicit_resume=True,
                fail_if_claimed=True,
            )
        except (WorkflowResumeBlockedError, WorkflowRunClaimedError) as exc:
            raise CliError(str(exc), code=ExitCode.CONFLICT, retryable=False) from exc
    finally:
        if heartbeat is not None:
            heartbeat.stop()
    return workflow_run_payload(run_store, resumed_run)


def _render_human_workflow_result(action: str, payload: Any) -> None:
    """将结构化命令结果压缩为人类可读行。"""
    if action == "capabilities":
        for capability in payload["capabilities"]:
            console.print(f"{capability['id']}  {capability['name']}  [{capability['kind']}]")
        return
    if action == "list":
        for workflow_row in payload["workflows"]:
            definition = workflow_row["definition"]
            console.print(
                f"{definition['id']}  revision={definition['revision']}  "
                f"source={workflow_row['source']}  nodes={len(definition['nodes'])}"
            )
        return
    if action == "control":
        receipt = payload["receipt"]
        console.print(
            f"Control {receipt['action']} · status={receipt['status']} · "
            f"request={receipt['request_id']} · state_version={receipt['state_version']}"
        )
        console.print(receipt["detail"])
        render_workflow_run_result(payload)
        return
    if action in {"resume", "run", "run-show", "cancel", "respond"}:
        render_workflow_run_result(payload)
        return
    if action == "runs":
        for run_payload in payload["runs"]:
            console.print(
                f"{run_payload['run_id']}  {run_payload['workflow_id']}  "
                f"state={run_payload['state']}  issue={run_payload['issue_number'] or '—'}"
            )
        return
    definition_payload = payload.get("definition")
    if definition_payload is not None:
        console.print(
            f"{definition_payload['id']}  revision={definition_payload['revision']}  "
            f"nodes={len(definition_payload['nodes'])} edges={len(definition_payload['edges'])}"
        )
        if action == "node-insert":
            replaced_edge = payload["replaced_edge"]
            console.print(
                f"  replaced  {replaced_edge['source']} --{replaced_edge['on_result']}--> "
                f"{replaced_edge['target']}"
            )
            for inserted_edge in payload["inserted_edges"]:
                console.print(
                    f"  inserted  {inserted_edge['source']} --{inserted_edge['on_result']}--> "
                    f"{inserted_edge['target']}"
                )
        if action == "show":
            for workflow_node in definition_payload["nodes"]:
                console.print(
                    f"  {workflow_node['id']} · {workflow_node['name']} "
                    f"[{workflow_node['kind']}] {workflow_node['capability']}"
                )
            for workflow_edge in definition_payload["edges"]:
                console.print(
                    f"  {workflow_edge['source']} --{workflow_edge['on_result']}--> "
                    f"{workflow_edge['target']}"
                )
    elif payload.get("valid"):
        console.print(f"Workflow {payload['id']} is valid (revision {payload['revision']}).")


__all__ = ["run_workflow_command"]
