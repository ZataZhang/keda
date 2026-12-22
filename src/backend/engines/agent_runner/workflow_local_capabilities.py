"""独立工作流的本地命令、人工等待和 Agent 执行适配。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
import hashlib
import re
import stat
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner, WORKFLOW_CHILD_ENV_PROFILE
from backend.core.shared.models.agent_model_preset import resolve_model_selection
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.agent_runner_execution import CommandResult
from backend.core.shared.models.lifecycle_agent import LIFECYCLE_AGENT_KEYS
from backend.core.shared.models.workflow import (
    is_safe_workflow_env_allowlist,
    is_safe_workflow_output_path,
    is_safe_workflow_relative_path,
)
from backend.core.use_cases.agent_invocation_tracing import PHASE_UNSPECIFIED
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.lifecycle_agent_resolution import (
    resolve_lifecycle_agent,
    resolve_lifecycle_model_selection,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
)
from backend.engines.agent_runner.workflow_agent_prompt import (
    build_workflow_agent_prompt,
    workflow_agent_profile,
)
from backend.engines.agent_runner.workflow_capability_results import (
    parse_workflow_agent_output,
    workflow_agent_result,
)
from backend.engines.agent_runner.workflow_runtime import workflow_model_selection
from backend.core.use_cases.run_agent_once import run_agent_with_prompt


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
    role_name = str(effective_agent_config["role"])
    agent_name = str(effective_agent_config["agent"])
    prompt_text = build_workflow_agent_prompt(context, role_name)
    agent_result = run_agent_with_prompt(
        agent_name,
        prompt_text,
        context.repository_root,
        process_runner,
        config=current_config,
        capture_output=True,
        issue=None,
        profile=workflow_agent_profile(role_name),
        model_selection=workflow_model_selection(effective_agent_config),
        invocation_phase=PHASE_UNSPECIFIED,
    )
    if agent_result.return_code != 0:
        raise RuntimeError(f"Agent {agent_name} 返回退出码 {agent_result.return_code}。")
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
            "success": result_name == "success",
            "ready": result_name == "ready",
            "failed": result_name == "failed",
            "needs_human": result_name == "needs_human",
        },
    )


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


def run_local_command(
    context: WorkflowExecutionContext, process_runner: IProcessRunner
) -> WorkflowExecutionOutcome:
    """通过进程端口执行 argv 命令并核验声明产物。"""
    raw_argv = context.node.parameters.get("argv")
    if (
        not isinstance(raw_argv, list)
        or not raw_argv
        or any(not isinstance(argument, str) or not argument.strip() for argument in raw_argv)
    ):
        raise ValueError("tool.command argv 必须是非空字符串数组。")
    argv = tuple(_resolve_command_argument(argument, context.inputs) for argument in raw_argv)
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
    expected_artifact_paths: list[tuple[str, Path]] = []
    for expected_output in expected_outputs:
        if not is_safe_workflow_output_path(expected_output):
            raise ValueError("tool.command expected_outputs 必须是相对路径或输入路径模板。")
        resolved_output = Path(_resolve_command_argument(expected_output, context.inputs))
        artifact_path = (
            resolved_output if resolved_output.is_absolute() else command_cwd / resolved_output
        ).resolve()
        expected_artifact_paths.append((expected_output, artifact_path))
    baseline_ref = capture_command_baseline(context, process_runner, expected_artifact_paths)
    try:
        env_allowlist = context.node.parameters.get("env_allowlist", [])
        if not is_safe_workflow_env_allowlist(env_allowlist):
            raise ValueError("tool.command env_allowlist 必须是环境变量名数组。")
        command_result = process_runner.run(
            argv,
            cwd=command_cwd,
            check=False,
            timeout=timeout_seconds,
            capture_output=True,
            label=f"workflow:{context.node.id}",
            env_profile=WORKFLOW_CHILD_ENV_PROFILE,
            env_allow_extra=tuple(env_allowlist),
        )
    except subprocess.TimeoutExpired as exc:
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
    artifact_paths = [
        str(artifact_path)
        for _declared_path, artifact_path in expected_artifact_paths
        if artifact_path.exists()
    ]
    command_succeeded = command_result.return_code == 0 and len(artifact_paths) == len(
        expected_outputs
    )
    return WorkflowExecutionOutcome(
        result="succeeded" if command_succeeded else "failed",
        outputs={
            "exit_code": command_result.return_code,
            "stdout_tail": command_result.stdout[-4096:],
            "stderr_tail": command_result.stderr[-4096:],
            "artifacts": artifact_paths,
            "baseline_ref": baseline_ref,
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


def _resolve_command_argument(argument: str, inputs: dict[str, object]) -> str:
    """解析 ``{{inputs.key}}`` 占位符，不展开宿主环境变量。"""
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

    resolved_argument = placeholder_pattern.sub(replace_placeholder, argument)
    if "{{inputs." in resolved_argument:
        raise ValueError("tool.command 存在格式非法的输入占位符。")
    return resolved_argument
