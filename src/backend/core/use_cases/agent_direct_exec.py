"""直接调用已注册 AI Agent 执行器的核心用例（脱离 GitHub Issue/PR 流程）。

本模块为 ``kc agent exec`` 提供薄编排：复用仓库唯一的
:func:`~backend.core.use_cases.agent_invocation.build_agent_invocation`
参数拼装器、命名预设解析与 :class:`~backend.core.shared.interfaces.agent_runner.IProcessRunner`
协议中继，在指定工作目录中执行单次或续传对话并返回结构化结果。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_model_preset import (
    ModelSelection,
    resolve_model_selection,
)
from backend.core.shared.models.agent_runner import AppConfig, TokenUsage
from backend.core.shared.models.agent_spec import (
    AGENT_PROFILE_GENERATE,
    AGENT_PROFILE_RUN,
    PROMPT_DELIVERY_STDIN,
)
from backend.core.use_cases.agent_invocation import build_agent_invocation
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.lifecycle_agent_resolution import resolve_lifecycle_agent

__all__ = [
    "AgentExecRequest",
    "AgentExecResult",
    "execute_agent_direct",
    "resolve_direct_exec_selection",
]


@dataclass(frozen=True)
class AgentExecRequest:
    """单次直接调用 Agent 执行器的请求参数。

    Attributes:
        prompt: 提示词正文（不能为空白）。
        cwd: 子进程工作目录（必须已存在且为目录）。
        agent_name: 显式指定的已注册 agent 名；``None`` 时从预设或默认实现阶段解析。
        read_only: 是否走只读用途（``generate`` profile）；默认 ``False`` 走可写 ``run`` profile。
        preset_name: 可选命名模型预设名。
        model_override: 可选一次性模型 ID 覆盖值。
        effort_override: 可选一次性推理深度覆盖值。
        resume_session_id: 可选会话续传 ID。
        timeout_seconds: 可选总超时秒数；``None`` 时沿用 ``config.runner.timeout_seconds``。
        inactivity_timeout_seconds: 可选无输出卡死超时秒数；``None`` 时沿用配置默认值。
    """

    prompt: str
    cwd: Path
    agent_name: str | None = None
    read_only: bool = False
    preset_name: str | None = None
    model_override: str | None = None
    effort_override: str | None = None
    resume_session_id: str | None = None
    timeout_seconds: int | None = None
    inactivity_timeout_seconds: int | None = None


@dataclass(frozen=True)
class AgentExecResult:
    """直接调用 Agent 执行器的结构化返回结果。

    Attributes:
        agent: 实际执行的 agent 注册名。
        profile: 使用的调用用途（``run`` 或 ``generate``）。
        read_only: 本次调用是否为只读模式。
        cwd: 规范化后的子进程工作目录路径字符串。
        exit_code: 子进程退出码（0 表示成功）。
        text: 提取后的最终回复文本。
        stderr: 子进程标准错误输出。
        duration_seconds: 墙钟耗时（秒）。
        session_id: 执行器自报的会话 ID（可用于后续 ``--resume``）。
        resumed_session_id: 本次实际注入的续传会话 ID；未续传时为 ``None``。
        reported_model: 执行器自报的实际模型名。
        preset: 命中的命名预设名（未使用预设时为 ``None``）。
        requested_model: 请求的模型 ID（未指定时为 ``None``）。
        requested_reasoning_effort: 请求的推理深度（未指定时为 ``None``）。
        token_usage: 输出自报的 token 用量；无法获取时为 ``None``。
    """

    agent: str
    profile: str
    read_only: bool
    cwd: str
    exit_code: int
    text: str
    stderr: str
    duration_seconds: float
    session_id: str | None = None
    resumed_session_id: str | None = None
    reported_model: str | None = None
    preset: str | None = None
    requested_model: str | None = None
    requested_reasoning_effort: str | None = None
    token_usage: TokenUsage | None = None
    usage_observation: dict[str, object] | None = None

    def to_dict(self) -> dict[str, Any]:
        """序列化为稳定的机读字典（供 ``--json`` 输出）。

        Returns:
            包含执行结果、会话标识、模型观测与用量的 JSON 友好字典。
        """
        usage_payload: dict[str, int | None] | None = None
        if self.token_usage is not None:
            usage_payload = {
                "input_tokens": self.token_usage.input_tokens,
                "output_tokens": self.token_usage.output_tokens,
                "cache_read_input_tokens": self.token_usage.cache_read_input_tokens,
                "cache_creation_input_tokens": self.token_usage.cache_creation_input_tokens,
                "total_tokens": self.token_usage.total_tokens,
            }
            if self.usage_observation is not None:
                usage_payload["reasoning_tokens"] = self.token_usage.reasoning_tokens
        return {
            **({"usage_observation": self.usage_observation} if self.usage_observation else {}),
            "agent": self.agent,
            "profile": self.profile,
            "read_only": self.read_only,
            "cwd": self.cwd,
            "exit_code": self.exit_code,
            "text": self.text,
            "stderr": self.stderr,
            "duration_seconds": self.duration_seconds,
            "session_id": self.session_id,
            "resumed_session_id": self.resumed_session_id,
            "reported_model": self.reported_model,
            "preset": self.preset,
            "requested_model": self.requested_model,
            "requested_reasoning_effort": self.requested_reasoning_effort,
            "usage": usage_payload,
        }


def resolve_direct_exec_selection(
    request: AgentExecRequest,
    config: AppConfig,
) -> tuple[str, ModelSelection | None]:
    """解析直调请求的最终 agent 名称与模型选择。

    优先级：
    1. 传入 ``preset_name`` 时，先按预设解析 ``ModelSelection``；若同时显式
       指定了不同的 ``agent_name``，直接 fail-fast 报错，避免错配模型与执行器。
    2. 未传 ``preset_name`` 时，``agent_name`` 缺省则回退到配置中的
       ``implementation`` 生命周期默认 agent；若指定了 ``model_override`` 或
       ``effort_override``，直接构造一次性 ``ModelSelection``。

    Args:
        request: 直调请求参数。
        config: 应用配置。

    Returns:
        ``(resolved_agent_name, model_selection)`` 二元组。

    Raises:
        ValueError: 预设未定义，或显式 ``agent_name`` 与预设绑定的 agent 冲突。
    """
    if request.preset_name:
        preset_selection = resolve_model_selection(
            request.preset_name,
            config,
            model_override=request.model_override,
            effort_override=request.effort_override,
        )
        if request.agent_name and request.agent_name != preset_selection.agent:
            raise ValueError(
                f"Agent '{request.agent_name}' conflicts with preset '{request.preset_name}' "
                f"(which targets agent '{preset_selection.agent}'). "
                "Omit --agent or choose a preset for that agent."
            )
        return preset_selection.agent, preset_selection

    resolved_agent = request.agent_name or resolve_lifecycle_agent("implementation", config)
    if request.model_override is not None or request.effort_override is not None:
        return resolved_agent, ModelSelection(
            agent=resolved_agent,
            model=request.model_override,
            reasoning_effort=request.effort_override,
            preset_name="",
        )
    return resolved_agent, None


def execute_agent_direct(
    request: AgentExecRequest,
    *,
    config: AppConfig,
    process_runner: IProcessRunner,
    output_sink: Callable[[str], None] | None = None,
) -> AgentExecResult:
    """在指定目录中直接执行一次已注册 Agent，并返回结构化结果。

    Args:
        request: 直调请求参数。
        config: 应用配置（提供 agent 注册表、模型预设与默认超时）。
        process_runner: 进程执行器（含输出协议路由）。
        output_sink: 可选实时输出回调（用于人读模式流式打印）。

    Returns:
        包含回复文本、退出码、会话 ID 与 token 用量的 :class:`AgentExecResult`。

    Raises:
        ValueError: 提示词为空、工作目录无效、预设/agent 配置错误或模型模板不支持。
    """
    if not request.prompt.strip():
        raise ValueError("Prompt must not be empty.")
    resolved_cwd = request.cwd.expanduser().resolve()
    if not resolved_cwd.exists() or not resolved_cwd.is_dir():
        raise ValueError(f"Working directory does not exist or is not a directory: {resolved_cwd}")

    resolved_agent, model_selection = resolve_direct_exec_selection(request, config)
    profile_name = AGENT_PROFILE_GENERATE if request.read_only else AGENT_PROFILE_RUN

    invocation = build_agent_invocation(
        agent_name=resolved_agent,
        profile=profile_name,
        prompt=request.prompt,
        worktree_path=resolved_cwd,
        config=config,
        model_selection=model_selection,
        resume_session_id=request.resume_session_id,
    )

    stdin_prompt = request.prompt if invocation.prompt_delivery == PROMPT_DELIVERY_STDIN else None
    effective_timeout = (
        request.timeout_seconds
        if request.timeout_seconds is not None
        else config.runner.timeout_seconds
    )
    effective_inactivity_timeout = (
        request.inactivity_timeout_seconds
        if request.inactivity_timeout_seconds is not None
        else config.runner.inactivity_timeout_seconds
    )

    from backend.core.use_cases.agent_runner_factory import run_with_usage

    command_result = run_with_usage(
        resolved_agent,
        resolved_cwd,
        lambda: process_runner.run(
            invocation.argv,
            cwd=resolved_cwd,
            check=False,
            timeout=effective_timeout,
            inactivity_timeout=effective_inactivity_timeout,
            capture_output=True,
            input_text=stdin_prompt,
            label=f"agent exec ({resolved_agent})",
            output_sink=output_sink,
            output_protocol=invocation.output_protocol,
        ),
    )

    response_text = extract_agent_response_text(command_result)
    return AgentExecResult(
        agent=resolved_agent,
        profile=profile_name,
        read_only=invocation.read_only,
        cwd=str(resolved_cwd),
        exit_code=command_result.return_code,
        text=response_text,
        stderr=command_result.stderr,
        duration_seconds=command_result.duration_seconds,
        session_id=command_result.session_id,
        resumed_session_id=invocation.resumed_session_id,
        reported_model=command_result.reported_model,
        preset=model_selection.preset_name or None if model_selection is not None else None,
        requested_model=model_selection.model if model_selection is not None else None,
        requested_reasoning_effort=(
            model_selection.reasoning_effort if model_selection is not None else None
        ),
        token_usage=command_result.token_usage,
        usage_observation=command_result.usage_observation,
    )
