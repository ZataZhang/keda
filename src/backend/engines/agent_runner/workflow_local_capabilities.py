"""独立工作流的本地命令、人工等待和 Agent 执行适配。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    WORKFLOW_CHILD_ENV_PROFILE,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_model_preset import resolve_model_selection
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.agent_runner_execution import CommandResult
from backend.core.shared.models.lifecycle_agent import LIFECYCLE_AGENT_KEYS
from backend.core.shared.models.workflow import (
    WorkflowGoal,
    is_safe_workflow_env_allowlist,
    is_safe_workflow_output_path,
    is_safe_workflow_relative_path,
)
from backend.core.use_cases.agent_invocation_tracing import PHASE_UNSPECIFIED
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.agent_runner_resilient_invocation import (
    run_node_agent as run_agent_with_prompt,
)
from backend.core.use_cases.lifecycle_agent_resolution import (
    resolve_lifecycle_agent,
    resolve_lifecycle_model_selection,
)
from backend.core.use_cases.workflow_budget import GoalRemainingBudget, remaining_goal_budget
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_agent_prompt import (
    build_workflow_agent_prompt,
    build_workflow_goal_continuation_prompt,
    workflow_agent_profile,
)
from backend.engines.agent_runner.workflow_capability_results import (
    parse_workflow_agent_output,
    workflow_agent_result,
)
from backend.engines.agent_runner.workflow_runtime import workflow_model_selection
from backend.infrastructure.codex_goal import GOAL_STOP_MARKER, run_codex_managed_turn


def standalone_agent_config(
    context: WorkflowExecutionContext, current_config: AppConfig
) -> dict[str, object]:
    """为无 Issue 生命周期节点解析 Agent 与可选模型预设。"""
    role_name = context.node.parameters.get("role")
    if not isinstance(role_name, str) or not role_name:
        raise ValueError(f"独立 Agent 节点 {context.node.id} 必须设置 role。")
    preset_name = context.node.parameters.get("preset")
    model_selection = (
        resolve_model_selection(preset_name, current_config)
        if isinstance(preset_name, str) and preset_name
        else resolve_lifecycle_model_selection(role_name, current_config)
        if role_name in LIFECYCLE_AGENT_KEYS
        else None
    )
    explicit_agent = context.node.parameters.get("agent")
    builder = context.inputs.get("builder") if role_name == "fix" else None
    builder_agent = builder.get("agent") if isinstance(builder, dict) else None
    if isinstance(explicit_agent, str) and explicit_agent:
        agent_name = explicit_agent
        configuration_source = "node_parameter"
    elif model_selection is not None:
        agent_name = model_selection.agent
        configuration_source = f"preset:{model_selection.preset_name}"
    else:
        agent_name = resolve_lifecycle_agent(
            role_name if role_name in LIFECYCLE_AGENT_KEYS else "implementation",
            current_config,
            selected_agent=builder_agent if isinstance(builder_agent, str) else None,
        )
        configuration_source = "lifecycle_resolution"
    if model_selection is not None and model_selection.agent != agent_name:
        model_selection = None
    if agent_name not in current_config.agents:
        raise ValueError("独立 Agent 节点需要显式 agent、preset 或已配置默认 Agent。")
    return {
        "role": role_name,
        "agent": agent_name,
        "model": model_selection.model if model_selection else None,
        "reasoning_effort": model_selection.reasoning_effort if model_selection else None,
        "preset": model_selection.preset_name if model_selection else None,
        "source": configuration_source,
        "instructions": str(context.node.parameters.get("instructions", "")),
    }


def workflow_usage_output(agent_result: CommandResult) -> dict[str, object]:
    """从进程结果保留可计价用量，覆盖同名的模型自由输出。

    Args:
        agent_result: 已解析协议的进程执行结果。

    Returns:
        与本次节点激活绑定的模型及实报用量，缺测时不填零。
    """
    usage = getattr(agent_result, "token_usage", None)
    return {
        "invocation_usage": {
            "reported_model": getattr(agent_result, "reported_model", None),
            "totals": {**asdict(usage), "total_tokens": usage.total_tokens, "usage_count": 1},
        }
        if usage is not None
        else None,
    }


@dataclass(frozen=True)
class StandaloneAgentDependencies:
    """独立 Agent 与 Goal 共用的真实进程和只读 Issue 依赖。"""

    config: AppConfig
    process_runner: IProcessRunner
    github_client: IGitHubClient | None = None
    goal_mode: bool = False
    codex_managed_app_server: bool = False


def run_standalone_agent(
    context: WorkflowExecutionContext,
    effective_agent_config: dict[str, object],
    current_config: AppConfig,
    process_runner: IProcessRunner,
) -> WorkflowExecutionOutcome:
    """在仓库根目录执行无 Issue Agent，不创建 Issue worktree。

    Args:
        context: 当前持久运行、节点及其输入。
        effective_agent_config: 已解析的 Agent、角色及模型配置。
        current_config: 当前仓库的运行配置。
        process_runner: 用于调用 Agent 的进程端口。

    Returns:
        根据 Agent 角色和结构化输出映射的工作流结果。
    """
    baseline_ref = capture_command_baseline(context, process_runner, ())
    agent_result = _invoke_standalone_agent(
        context,
        effective_agent_config,
        StandaloneAgentDependencies(current_config, process_runner),
    )
    role_name = str(effective_agent_config["role"])
    response_text = extract_agent_response_text(agent_result)
    parsed_output = parse_workflow_agent_output(response_text)
    target_value = context.node.parameters.get("content_target")
    result_name = workflow_agent_result(
        role_name,
        response_text,
        output_payload=parsed_output,
        content_target=target_value if isinstance(target_value, str) else None,
    )
    return WorkflowExecutionOutcome(
        result=result_name,
        outputs={
            **(parsed_output if role_name == "content_generation" else {}),
            **workflow_usage_output(agent_result),
            "response": response_text,
            "effective_agent": effective_agent_config,
            "success": result_name == "success",
            "ready": result_name == "ready",
            "failed": result_name == "failed",
            "needs_human": result_name == "needs_human",
            "baseline_ref": baseline_ref,
        },
    )


def capture_goal_baseline(
    context: WorkflowExecutionContext,
    goal: WorkflowGoal,
    repository_root: Path,
    process_runner: IProcessRunner,
) -> dict[str, object]:
    """在首轮调用前冻结声明文件与文件检查的同一基线。"""
    checked_file_paths = tuple(
        str(check["path"])
        for check in goal.checks
        if check.get("type") == "file" and isinstance(check.get("path"), str)
    )
    baseline_paths = tuple(dict.fromkeys((*goal.expected_outputs, *checked_file_paths)))
    return capture_command_baseline(
        context,
        process_runner,
        tuple((output_path, repository_root / output_path) for output_path in baseline_paths),
    )


def _goal_session_id(context: WorkflowExecutionContext) -> str | None:
    checkpoint = (context.execution.checkpoint or {}).get("goal_budget")
    session_id = checkpoint.get("session_id") if isinstance(checkpoint, dict) else None
    return session_id if isinstance(session_id, str) else None


def run_standalone_goal(
    context: WorkflowExecutionContext,
    effective_agent_config: dict[str, object],
    dependencies: StandaloneAgentDependencies,
) -> WorkflowExecutionOutcome:
    """执行一轮 Goal，按真实证据决定补做、完成、停止或待核对。"""
    from backend.core.use_cases.workflow_budget import (
        GoalBudgetContext,
        GoalTurnObservation,
        goal_output,
        initialize_goal_checkpoint,
        record_goal_turn,
        workflow_goal,
    )
    from backend.core.use_cases.workflow_completion import (
        evaluate_completion,
        validate_goal_completion_checks,
    )
    from backend.engines.agent_runner.workflow_completion_capabilities import (
        CompletionEvaluationRequest,
        run_goal_completion,
    )

    goal = workflow_goal(context.node)
    assert goal is not None
    completion_checks = validate_goal_completion_checks(goal)
    checkpoint_root = dict(getattr(getattr(context, "execution", None), "checkpoint", None) or {})
    budget_checkpoint = checkpoint_root.get("goal_budget")
    budget_context = GoalBudgetContext(
        run=context.run,
        node=context.node,
        execution=context.execution,
        ownership_version=context.ownership_version,
        execution_history=context.execution_history,
    )
    if not isinstance(budget_checkpoint, dict):
        budget_checkpoint = initialize_goal_checkpoint(budget_context)
    baseline_ref = checkpoint_root.get("baseline_ref")
    if not isinstance(baseline_ref, dict):
        baseline_ref = capture_goal_baseline(
            context, goal, context.repository_root, dependencies.process_runner
        )
    requested_session_id = _goal_session_id(context)
    remaining = remaining_goal_budget(budget_context, budget_checkpoint, goal)
    try:
        agent_result = _invoke_standalone_agent(
            context,
            effective_agent_config,
            dependencies,
            budget=remaining,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        raise WorkflowOutcomeUnknownError("Goal 调用中断，请核对原会话和工作树。") from exc
    if not agent_result.session_id:
        raise WorkflowOutcomeUnknownError("Goal 执行器未返回可核对的会话身份。")
    if requested_session_id is not None and agent_result.session_id != requested_session_id:
        raise WorkflowOutcomeUnknownError("Goal 续传返回了不同的会话身份，禁止当作原会话继续。")
    # 进程已返回，先保留可核实的用量。后处理异常不能落入通用重试。
    invocation_usage = None
    response_text = ""
    attempt_error = None
    try:
        reported_usage = workflow_usage_output(agent_result)["invocation_usage"]
        if isinstance(reported_usage, dict):
            invocation_usage = {
                **reported_usage,
                "source": "goal",
                "measurement": "delta",
            }
        response_text = extract_agent_response_text(agent_result)
        completion = run_goal_completion(
            CompletionEvaluationRequest(
                context=context,
                process_runner=dependencies.process_runner,
                github_client=dependencies.github_client,
                completion_checks=completion_checks,
                baseline_ref=baseline_ref,
            )
        )
    except Exception as exc:  # noqa: BLE001 - 已调用的轮次必须落账，证据未知时禁止重放。
        attempt_error = f"Goal 调用后处理异常（{type(exc).__name__}），请核对本轮结果。"
        completion = evaluate_completion(completion_checks, (), baseline_ref=baseline_ref)
    decision = record_goal_turn(
        budget_context,
        budget_checkpoint,
        GoalTurnObservation(
            completion=completion,
            invocation_usage=invocation_usage,
            event_id=f"{context.execution.execution_id}:{context.attempt_index}",
            session_id=agent_result.session_id,
        ),
    )
    checkpoint_root["baseline_ref"] = baseline_ref
    checkpoint_root["goal_budget"] = decision.checkpoint
    outputs = {
        "response": response_text,
        "invocation_usage": invocation_usage,
        "completion": completion,
        "goal": goal_output(decision),
        "success": completion["verdict"] == "complete",
        "ready": completion["verdict"] == "complete",
        "failed": bool(decision.stop_reasons),
        "needs_human": completion["verdict"] == "blocked",
    }
    # 进程失败也已消耗一轮。先落入同一套预算判定，成功标记不能掩盖退出码。
    if agent_result.return_code != 0:
        attempt_error = (
            f"Agent {effective_agent_config['agent']} 返回退出码 {agent_result.return_code}。"
        ) + (attempt_error or "")
    if attempt_error:
        outputs.update(success=False, ready=False, failed=True, error_summary=attempt_error)
    if decision.needs_reconciliation or completion["verdict"] == "unknown":
        return WorkflowExecutionOutcome(
            result="unknown",
            outputs=outputs,
            state="unknown",
            checkpoint=checkpoint_root,
            attempt_error=attempt_error,
        )
    if attempt_error and (
        decision.stop_reasons
        or context.failed_attempts >= context.node.retry_budget
        or completion["verdict"] != "incomplete"
    ):
        return WorkflowExecutionOutcome(
            result="failed",
            outputs=outputs,
            checkpoint=checkpoint_root,
            attempt_error=attempt_error,
        )
    stop_marker = GOAL_STOP_MARKER.search(response_text)
    if stop_marker:
        stop_result = stop_marker.group(1).lower()
        outputs.update(
            success=False,
            ready=False,
            failed=stop_result == "failed",
            needs_human=stop_result == "needs_human",
            goal={**outputs["goal"], "stop_reason": "agent_stopped"},
        )
        return WorkflowExecutionOutcome(
            result=stop_result, outputs=outputs, checkpoint=checkpoint_root
        )
    if completion["verdict"] == "blocked":
        return WorkflowExecutionOutcome(
            result="needs_human", outputs=outputs, checkpoint=checkpoint_root
        )
    if completion["verdict"] == "complete":
        return WorkflowExecutionOutcome(
            result="success", outputs=outputs, checkpoint=checkpoint_root
        )
    if decision.stop_reasons:
        return WorkflowExecutionOutcome(
            result="failed",
            outputs={
                **outputs,
                "error_summary": (
                    f"Goal 已达到 {decision.stop_reasons[0]} 上限；"
                    f"全部停止原因={list(decision.stop_reasons)}。"
                ),
            },
            checkpoint=checkpoint_root,
        )
    return WorkflowExecutionOutcome(
        result="waiting",
        outputs=outputs,
        state="waiting",
        checkpoint=checkpoint_root,
        resume_after=datetime.now(timezone.utc).isoformat(),
        deadline=str(decision.checkpoint["deadline"]),
        attempt_error=attempt_error,
    )


def _invoke_standalone_agent(
    context: WorkflowExecutionContext,
    effective_agent_config: dict[str, object],
    dependencies: StandaloneAgentDependencies,
    budget: GoalRemainingBudget | None = None,
) -> CommandResult:
    """通过同一真实 Agent 入口执行单次或 Goal 的一轮调用。"""
    role_name = str(effective_agent_config["role"])
    agent_name = str(effective_agent_config["agent"])
    resume_session_id = _goal_session_id(context) if budget is not None else None
    prompt_text = (
        build_workflow_goal_continuation_prompt(context, budget)
        if budget is not None and resume_session_id is not None
        else build_workflow_agent_prompt(context, role_name, budget)
    )
    goal_invocation_options = (
        {
            "single_attempt": True,
            "resume_session_id": resume_session_id,
            "require_same_session": resume_session_id is not None,
            "session_phase": f"workflow_{context.node.id}",
            "timeout_seconds": budget.timeout_seconds(dependencies.config.runner.timeout_seconds),
            "cancel_check": context.cancel_check,
            "session_observer": context.session_observer,
        }
        if budget is not None
        else {}
    )
    if dependencies.codex_managed_app_server:
        agent_spec = dependencies.config.agents[agent_name]
        return run_codex_managed_turn(
            {
                "bin": agent_spec.bin,
                "process_runner": dependencies.process_runner,
                "repository_root": context.repository_root,
                "execution_id": context.execution.execution_id,
                "prompt": prompt_text,
                "model": effective_agent_config.get("model"),
                "effort": effective_agent_config.get("reasoning_effort"),
                "session_id": resume_session_id,
                "timeout": (
                    budget.timeout_seconds(dependencies.config.runner.timeout_seconds)
                    if budget is not None
                    else dependencies.config.runner.timeout_seconds
                ),
                "deadline": budget.deadline.isoformat() if budget is not None else None,
                "control_endpoint": (
                    context.repository_root
                    / ".kedacode"
                    / "workflow-control"
                    / f"{context.execution.execution_id}.json"
                ),
                "session_observer": context.session_observer,
                "cancel_check": context.cancel_check,
            }
        )
    agent_result = run_agent_with_prompt(
        agent_name,
        prompt_text,
        context.repository_root,
        dependencies.process_runner,
        config=dependencies.config,
        capture_output=True,
        output_sink=sys.stderr.write,
        issue=None,
        profile=workflow_agent_profile(role_name),
        model_selection=workflow_model_selection(effective_agent_config),
        invocation_phase=PHASE_UNSPECIFIED,
        **goal_invocation_options,
    )
    if agent_result.return_code != 0 and not dependencies.goal_mode:
        raise RuntimeError(f"Agent {agent_name} 返回退出码 {agent_result.return_code}。")
    return agent_result


def inspect_regular_file(
    repository_root: Path, relative_path: str
) -> tuple[Path | None, str | None]:
    """在不跟随符号链接的前提下定位仓库内普通文件。

    Args:
        repository_root: 目标工作树根目录。
        relative_path: 待检查的仓库相对路径。

    Returns:
        普通文件路径或缺失候选路径，以及拒绝原因；缺失文件的原因是 ``None``。
    """
    if not is_safe_workflow_relative_path(relative_path) or not Path(relative_path).parts:
        return None, "路径必须是仓库内相对文件路径"
    resolved_repository_root = repository_root.resolve()
    candidate_path = resolved_repository_root.joinpath(*Path(relative_path).parts)
    current_path = resolved_repository_root
    for path_part in Path(relative_path).parts:
        current_path = current_path / path_part
        try:
            path_status = current_path.lstat()
        except FileNotFoundError:
            return candidate_path, None
        except OSError:
            return None, "路径状态不可读"
        if stat.S_ISLNK(path_status.st_mode):
            return None, "路径包含符号链接"
        if current_path != candidate_path and not stat.S_ISDIR(path_status.st_mode):
            return None, "路径父级不是目录"
    if not stat.S_ISREG(path_status.st_mode):
        return None, "目标不是普通文件"
    try:
        candidate_path.resolve().relative_to(resolved_repository_root)
    except (OSError, ValueError):
        return None, "路径解析到仓库之外"
    return candidate_path, None


def read_regular_file_digest(repository_root: Path, relative_path: str) -> dict[str, object]:
    """读取仓库内普通文件的 SHA-256，拒绝链接和特殊文件。

    Args:
        repository_root: 目标工作树根目录。
        relative_path: 待摘要的仓库相对路径。

    Returns:
        包含 exists、digest 和可选 error 的可序列化快照。
    """
    candidate_path, rejection_reason = inspect_regular_file(repository_root, relative_path)
    if rejection_reason is not None:
        return {"exists": None, "digest": None, "error": rejection_reason}
    if candidate_path is None or not candidate_path.exists():
        return {"exists": False, "digest": None}
    digest_builder = hashlib.sha256()
    try:
        with candidate_path.open("rb") as artifact_file:
            for content_chunk in iter(lambda: artifact_file.read(1024 * 1024), b""):
                digest_builder.update(content_chunk)
        file_size = candidate_path.stat().st_size
    except OSError:
        return {"exists": None, "digest": None, "error": "文件不可读"}
    return {"exists": True, "digest": digest_builder.hexdigest(), "size": file_size}


def capture_command_baseline(
    context: WorkflowExecutionContext,
    process_runner: IProcessRunner,
    expected_artifact_paths: Sequence[tuple[str, Path]],
) -> dict[str, object]:
    """在生产命令执行前保存 HEAD 和声明产物的真实摘要。

    Args:
        context: 当前生产者节点激活。
        process_runner: 本地 Git 进程端口。
        expected_artifact_paths: 声明路径与解析后产物路径的对应关系。

    Returns:
        供完成检查显式引用的生产者基线。
    """
    head_result = process_runner.run(
        ("git", "rev-parse", "HEAD"),
        cwd=context.repository_root,
        check=False,
        capture_output=True,
        timeout=30,
        label=f"workflow-baseline:{context.node.id}",
        env_profile=WORKFLOW_CHILD_ENV_PROFILE,
        env_allow_extra=(),
    )
    resolved_repository_root = context.repository_root.resolve()
    file_snapshots: dict[str, object] = {}
    for declared_path, artifact_path in expected_artifact_paths:
        try:
            baseline_path = artifact_path.relative_to(resolved_repository_root).as_posix()
        except ValueError:
            file_snapshots[declared_path] = {
                "exists": None,
                "digest": None,
                "error": "产物路径在仓库之外",
            }
            continue
        file_snapshots[baseline_path] = read_regular_file_digest(
            resolved_repository_root, baseline_path
        )
    producer_execution = getattr(context, "execution", None)
    return {
        "producer_execution_id": getattr(producer_execution, "execution_id", None),
        "producer_node_id": context.node.id,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "head": head_result.stdout.strip() if head_result.return_code == 0 else None,
        "files": file_snapshots,
    }


@dataclass(frozen=True)
class _LocalCommandSpec:
    """一次逻辑命令及其只读恢复查询的完整解析结果。"""

    argv: tuple[str, ...]
    reconcile_argv: tuple[str, ...] | None
    command_cwd: Path
    timeout_seconds: int
    expected_outputs: tuple[str, ...]
    expected_artifact_paths: tuple[tuple[str, Path], ...]
    env_allowlist: tuple[str, ...]
    operation_id: str


def prepare_local_command(
    context: WorkflowExecutionContext, process_runner: IProcessRunner
) -> WorkflowInvocationPlan:
    """在副作用前解析命令、保存基线并构造稳定操作意图。"""
    raw_argv = context.node.parameters.get("argv")
    if (
        not isinstance(raw_argv, list)
        or not raw_argv
        or any(not isinstance(argument, str) or not argument.strip() for argument in raw_argv)
    ):
        raise ValueError("tool.command argv 必须是非空字符串数组。")
    timeout_seconds = context.node.parameters.get("timeout_seconds", 300)
    if (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or not 1 <= timeout_seconds <= 3600
    ):
        raise ValueError("tool.command timeout_seconds 必须在 1 到 3600 秒之间。")
    cwd_value = context.node.parameters.get("cwd", ".")
    if not isinstance(cwd_value, str) or not is_safe_workflow_relative_path(cwd_value):
        raise ValueError("tool.command cwd 必须是仓库内相对路径。")
    command_cwd = (context.repository_root / cwd_value).resolve()
    try:
        command_cwd.relative_to(context.repository_root.resolve())
    except ValueError as exc:
        raise ValueError("tool.command cwd 必须位于仓库目录内。") from exc
    expected_outputs = context.node.parameters.get("expected_outputs", [])
    if not isinstance(expected_outputs, list) or any(
        not isinstance(output_path, str) or not output_path for output_path in expected_outputs
    ):
        raise ValueError("tool.command expected_outputs 必须是路径字符串数组。")
    existing_operation = (
        getattr(getattr(context, "execution", None), "checkpoint", None) or {}
    ).get("operation")
    existing_operation_id = (
        existing_operation.get("operation_id") if isinstance(existing_operation, dict) else None
    )
    execution_id = getattr(getattr(context, "execution", None), "execution_id", "local-command")
    operation_id = (
        existing_operation_id
        if isinstance(existing_operation_id, str) and existing_operation_id
        else f"{execution_id}:{context.node.id}"
    )
    raw_reconcile_argv = context.node.parameters.get("reconcile_argv")
    if raw_reconcile_argv is not None and (
        not isinstance(raw_reconcile_argv, list)
        or not raw_reconcile_argv
        or any(
            not isinstance(argument, str) or not argument.strip() for argument in raw_reconcile_argv
        )
    ):
        raise ValueError("tool.command reconcile_argv 必须是非空字符串数组。")
    template_operation_id = operation_id if raw_reconcile_argv is not None else None
    argv = tuple(
        _resolve_command_argument(argument, context.inputs, operation_id=template_operation_id)
        for argument in raw_argv
    )
    reconcile_argv = (
        tuple(
            _resolve_command_argument(argument, context.inputs, operation_id=operation_id)
            for argument in raw_reconcile_argv
        )
        if isinstance(raw_reconcile_argv, list)
        else None
    )
    expected_artifact_paths: list[tuple[str, Path]] = []
    for expected_output in expected_outputs:
        if not is_safe_workflow_output_path(expected_output):
            raise ValueError("tool.command expected_outputs 必须是相对路径或输入路径模板。")
        resolved_output = Path(
            _resolve_command_argument(
                expected_output, context.inputs, operation_id=template_operation_id
            )
        )
        artifact_path = (
            resolved_output if resolved_output.is_absolute() else command_cwd / resolved_output
        ).resolve()
        expected_artifact_paths.append((expected_output, artifact_path))
    env_allowlist = context.node.parameters.get("env_allowlist", [])
    if not is_safe_workflow_env_allowlist(env_allowlist):
        raise ValueError("tool.command env_allowlist 必须是环境变量名数组。")
    command_spec = _LocalCommandSpec(
        argv=argv,
        reconcile_argv=reconcile_argv,
        command_cwd=command_cwd,
        timeout_seconds=timeout_seconds,
        expected_outputs=tuple(expected_outputs),
        expected_artifact_paths=tuple(expected_artifact_paths),
        env_allowlist=tuple(env_allowlist),
        operation_id=operation_id,
    )
    if isinstance(existing_operation, dict):
        # 恢复时现场可能已经包含交付物。缺失旧基线时下游只能报告未知。
        original_baseline = existing_operation.get("baseline_ref")
        baseline_ref = original_baseline if isinstance(original_baseline, dict) else {}
    else:
        baseline_ref = capture_command_baseline(context, process_runner, expected_artifact_paths)
    intent_checkpoint = None
    if reconcile_argv is not None and existing_operation is None:
        intent_checkpoint = {
            **(getattr(getattr(context, "execution", None), "checkpoint", None) or {}),
            "operation": {
                "version": 1,
                "operation_id": operation_id,
                "status": "in_flight",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "command_digest": hashlib.sha256(
                    json.dumps(argv, ensure_ascii=False).encode("utf-8")
                ).hexdigest(),
                "baseline_ref": baseline_ref,
            },
        }
    return WorkflowInvocationPlan(
        execute=lambda: _execute_local_command(context, process_runner, command_spec, baseline_ref),
        intent_checkpoint=intent_checkpoint,
    )


def run_local_command(
    context: WorkflowExecutionContext, process_runner: IProcessRunner
) -> WorkflowExecutionOutcome:
    """通过进程端口执行 argv 命令并核验声明产物。"""
    return prepare_local_command(context, process_runner).execute()


def _operation_writer_state_path(repository_root: Path, operation_id: str) -> Path:
    """返回写入端点进程身份的持久化位置（仓库内、gitignore 的运行状态区）。"""
    operation_digest = hashlib.sha256(operation_id.encode("utf-8")).hexdigest()[:32]
    return repository_root / ".kedacode" / "workflow-operations" / f"{operation_digest}.json"


def _record_writer_identity(
    context: WorkflowExecutionContext, command_spec: _LocalCommandSpec, writer_pid: int
) -> None:
    """在子进程启动后立刻原子保存其 PID/PGID、主机与操作标识。"""
    state_path = _operation_writer_state_path(context.repository_root, command_spec.operation_id)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    identity = {
        "version": 1,
        "operation_id": command_spec.operation_id,
        "pid": writer_pid,
        "host": socket.gethostname(),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    temporary_path = state_path.with_suffix(".tmp")
    temporary_path.write_text(json.dumps(identity, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary_path, state_path)


def _assert_original_writer_quiescent(
    context: WorkflowExecutionContext, command_spec: _LocalCommandSpec
) -> None:
    """仅在旧写入进程组已确认静止时允许按 missing 回执重放，否则失败闭合。"""
    if os.name != "posix" or not hasattr(os, "killpg"):
        raise WorkflowOutcomeUnknownError("当前平台无法核实旧写入进程组已静止，禁止自动重放。")
    state_path = _operation_writer_state_path(context.repository_root, command_spec.operation_id)
    try:
        identity = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkflowOutcomeUnknownError("旧写入缺少可核对的进程身份，禁止自动重放。") from exc
    writer_pid = identity.get("pid") if isinstance(identity, dict) else None
    if (
        not isinstance(writer_pid, int)
        or identity.get("operation_id") != command_spec.operation_id
        or isinstance(writer_pid, bool)
        or writer_pid <= 1
        or identity.get("host") != socket.gethostname()
    ):
        raise WorkflowOutcomeUnknownError("旧写入进程身份无法核对，禁止自动重放。")
    if writer_pid == os.getpgrp():
        raise WorkflowOutcomeUnknownError("旧写入进程组归属无法核对，禁止自动重放。")
    try:
        os.killpg(writer_pid, 0)
    except ProcessLookupError:
        return
    except PermissionError:
        pass
    except (OSError, OverflowError) as exc:
        raise WorkflowOutcomeUnknownError(f"旧写入进程组状态读取失败，禁止自动重放：{exc}") from exc
    raise WorkflowOutcomeUnknownError("旧写入进程组仍存活，禁止自动重放。")


def _execute_local_command(
    context: WorkflowExecutionContext,
    process_runner: IProcessRunner,
    command_spec: _LocalCommandSpec,
    baseline_ref: dict[str, object],
) -> WorkflowExecutionOutcome:
    operation = (getattr(getattr(context, "execution", None), "checkpoint", None) or {}).get(
        "operation"
    )
    recovering = isinstance(operation, dict) and operation.get("status") == "in_flight"
    if recovering:
        receipt = _read_operation_receipt(context, process_runner, command_spec)
        if receipt["status"] == "missing":
            _assert_original_writer_quiescent(context, command_spec)
            # 首次查询取样后，旧进程仍可能写完再退出。只使用静止后的回执决定补写。
            receipt = _read_operation_receipt(context, process_runner, command_spec)
        if receipt["status"] == "committed":
            return _committed_operation_outcome(command_spec, baseline_ref, receipt)
    try:
        with ExitStack() as launch:
            if command_spec.reconcile_argv is not None:
                # 只在启动窗口与人工取消互斥，不能跨回执查询或整个命令持有写锁。
                if context.guard_operation_start is None:
                    raise WorkflowOutcomeUnknownError("缺少运行认领，禁止启动写入。")
                try:
                    launch.enter_context(
                        context.guard_operation_start(
                            context.execution.execution_id, context.ownership_version
                        )
                    )
                except RuntimeError as exc:
                    raise WorkflowOutcomeUnknownError(str(exc)) from exc
                if recovering:
                    # 补写启动到 on_spawn 落盘之间若再次中断，不能沿用上一进程的静止证明。
                    try:
                        _operation_writer_state_path(
                            context.repository_root, command_spec.operation_id
                        ).unlink()
                    except OSError as exc:
                        raise WorkflowOutcomeUnknownError(
                            "无法撤销旧写入身份，禁止自动重放。"
                        ) from exc

            def on_spawn(writer_pid: int) -> None:
                try:
                    launch.close()
                    _record_writer_identity(context, command_spec, writer_pid)
                except Exception as exc:
                    # 即使进程被立即终止，也不能排除它已经写入。
                    raise WorkflowOutcomeUnknownError(
                        "写入进程已启动但无法保存进程身份，请核对外部结果。"
                    ) from exc

            command_result = process_runner.run(
                command_spec.argv,
                cwd=command_spec.command_cwd,
                check=False,
                timeout=command_spec.timeout_seconds,
                capture_output=True,
                label=f"workflow:{context.node.id}",
                env_profile=WORKFLOW_CHILD_ENV_PROFILE,
                env_allow_extra=command_spec.env_allowlist,
                on_spawn=on_spawn if command_spec.reconcile_argv is not None else None,
            )
    except subprocess.TimeoutExpired as exc:
        if command_spec.reconcile_argv is not None:
            receipt = _read_operation_receipt(context, process_runner, command_spec)
            if receipt["status"] == "committed":
                return _committed_operation_outcome(command_spec, baseline_ref, receipt)
        stderr_text = exc.stderr or b""
        stdout_text = exc.output or b""
        if isinstance(stderr_text, bytes):
            stderr_text = stderr_text.decode("utf-8", errors="replace")
        if isinstance(stdout_text, bytes):
            stdout_text = stdout_text.decode("utf-8", errors="replace")
        return WorkflowExecutionOutcome(
            result="failed",
            outputs={
                "exit_code": None,
                "stdout_tail": stdout_text[-4096:],
                "stderr_tail": (stderr_text + "\n命令超时").strip()[-4096:],
                "artifacts": [],
                "timed_out": True,
                "baseline_ref": baseline_ref,
            },
        )
    if command_result.return_code != 0 and command_spec.reconcile_argv is not None:
        receipt = _read_operation_receipt(context, process_runner, command_spec)
        if receipt["status"] == "committed":
            return _committed_operation_outcome(command_spec, baseline_ref, receipt)
    artifact_paths = [
        str(artifact_path)
        for _declared_path, artifact_path in command_spec.expected_artifact_paths
        if artifact_path.exists()
    ]
    command_succeeded = command_result.return_code == 0 and len(artifact_paths) == len(
        command_spec.expected_outputs
    )
    operation_checkpoint = None
    if command_spec.reconcile_argv is not None:
        operation_checkpoint = {
            "version": 1,
            "operation_id": command_spec.operation_id,
            "status": "confirmed",
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
            "baseline_ref": baseline_ref,
        }
    return WorkflowExecutionOutcome(
        result="succeeded" if command_succeeded else "failed",
        outputs={
            "exit_code": command_result.return_code,
            "stdout_tail": command_result.stdout[-4096:],
            "stderr_tail": command_result.stderr[-4096:],
            "artifacts": artifact_paths,
            "baseline_ref": baseline_ref,
            "operation_id": (
                command_spec.operation_id if command_spec.reconcile_argv is not None else None
            ),
        },
        checkpoint=(
            {"operation": operation_checkpoint} if operation_checkpoint is not None else None
        ),
    )


def _read_operation_receipt(
    context: WorkflowExecutionContext,
    process_runner: IProcessRunner,
    command_spec: _LocalCommandSpec,
) -> dict[str, object]:
    """只读查询同一逻辑操作，任何不确定响应都失败闭合。"""
    if command_spec.reconcile_argv is None:
        raise WorkflowOutcomeUnknownError("该命令没有声明只读回执查询，禁止自动重放。")
    try:
        receipt_result = process_runner.run(
            command_spec.reconcile_argv,
            cwd=command_spec.command_cwd,
            check=False,
            timeout=command_spec.timeout_seconds,
            capture_output=True,
            label=f"workflow-reconcile:{context.node.id}",
            env_profile=WORKFLOW_CHILD_ENV_PROFILE,
            env_allow_extra=command_spec.env_allowlist,
        )
    except Exception as exc:
        raise WorkflowOutcomeUnknownError(f"操作回执查询失败：{exc}") from exc
    try:
        receipt = json.loads(receipt_result.stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise WorkflowOutcomeUnknownError("操作回执不是可核对的 JSON 对象。") from exc
    if (
        receipt_result.return_code != 0
        or not isinstance(receipt, dict)
        or receipt.get("operation_id") != command_spec.operation_id
        or receipt.get("status") not in {"committed", "missing"}
    ):
        raise WorkflowOutcomeUnknownError("操作回执身份或状态无法核对，禁止自动重放。")
    return receipt


def _committed_operation_outcome(
    command_spec: _LocalCommandSpec,
    baseline_ref: dict[str, object],
    receipt: dict[str, object],
) -> WorkflowExecutionOutcome:
    """已确认的写入只补记本地完成，不再次执行原命令。"""
    artifact_paths = [
        str(artifact_path)
        for _declared_path, artifact_path in command_spec.expected_artifact_paths
        if artifact_path.exists()
    ]
    return WorkflowExecutionOutcome(
        result="succeeded",
        outputs={
            "operation_id": command_spec.operation_id,
            "receipt": {
                "operation_id": receipt["operation_id"],
                "status": receipt["status"],
                "confirmed_at": receipt.get("confirmed_at"),
            },
            "artifacts": artifact_paths,
            "baseline_ref": baseline_ref,
            "recovered_without_replay": True,
        },
        checkpoint={
            "operation": {
                "version": 1,
                "operation_id": command_spec.operation_id,
                "status": "confirmed",
                "confirmed_at": receipt.get("confirmed_at")
                or datetime.now(timezone.utc).isoformat(),
                "baseline_ref": baseline_ref,
            }
        },
    )


def wait_for_human_review(context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
    """持久化通用人工确认提示和待确认产物。"""
    review_prompt = context.node.parameters.get("prompt", "请检查工作流产物并选择通过或返工。")
    if not isinstance(review_prompt, str):
        raise ValueError("wait.human_review prompt 必须是字符串。")
    waiting_until = datetime.now(timezone.utc) + timedelta(days=3650)
    return WorkflowExecutionOutcome(
        result="waiting",
        outputs={"prompt": review_prompt, "artifacts": context.inputs.get("artifacts", [])},
        state="waiting",
        checkpoint={"kind": "human_review"},
        resume_after=waiting_until.isoformat(),
        deadline=waiting_until.isoformat(),
    )


def _resolve_command_argument(
    argument: str, inputs: dict[str, object], *, operation_id: str | None = None
) -> str:
    """解析输入与稳定操作标识，不展开宿主环境变量。"""
    placeholder_pattern = re.compile(r"\{\{inputs\.([a-zA-Z0-9_.-]+)}}")

    def replace_placeholder(match: re.Match[str]) -> str:
        """按点分路径读取输入值并拒绝复合或缺失值。"""
        input_value: object = inputs
        for key_part in match.group(1).split("."):
            if not isinstance(input_value, dict) or key_part not in input_value:
                raise ValueError(f"tool.command 引用了未知输入占位符：{match.group(0)}。")
            input_value = input_value[key_part]
        if isinstance(input_value, (dict, list)) or input_value is None:
            raise ValueError(f"tool.command 占位符 {match.group(0)} 必须引用标量值。")
        return str(input_value)

    # 仅可核对写入的命令模板声明操作标识，固定命令和输入值中的同名文本保持原样。
    if operation_id is not None:
        argument = argument.replace("{{operation_id}}", operation_id)
    resolved_argument = placeholder_pattern.sub(replace_placeholder, argument)
    if "{{inputs." in resolved_argument:
        raise ValueError("tool.command 存在格式非法的输入占位符。")
    return resolved_argument
