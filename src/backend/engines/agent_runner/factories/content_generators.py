"""Agent Runner content generators.

Holds :class:`SubprocessContentGenerator`,
:class:`SafePlannerContentGenerator`. Extracted out of
:mod:`backend.engines.agent_runner.factory` so the content-side and
repository-side concerns can live in separate files.

命令构造已全部收敛到 :func:`build_agent_invocation`：只读用途映射到
profile ``"generate"``，REPL 用途映射到 profile ``"repl"``；planner 的
只读门禁读注册表 spec 的 ``read_only`` 字段，不再枚举 agent 名。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.core.use_cases.workflow_agent_policy import agent_timeouts
from backend.core.shared.interfaces.agent_output_protocol import (
    PLAIN_PROTOCOL_ID,
    IAgentOutputProtocolRegistry,
    OutputRelayRequest,
)
from backend.core.shared.interfaces.agent_runner import IContentGenerator
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import AppConfig, CommandResult
from backend.core.shared.models.agent_spec import (
    AGENT_PROFILE_GENERATE,
    AGENT_PROFILE_JUDGE,
    AGENT_PROFILE_REPL,
    PROMPT_DELIVERY_STDIN,
)
from backend.core.use_cases.agent_candidate_fallback import effective_fallback_candidates
from backend.core.use_cases.agent_model_selection import drop_model_selection_for_agent
from backend.core.use_cases.agent_invocation import (
    AgentInvocation,
    UnknownProfileError,
    build_agent_invocation,
    resolve_agent_spec,
    resolve_enforced_read_only_profile,
    resolve_profile_spec,
)
from backend.core.shared.models.agent_model_preset import resolve_model_selection
from backend.infrastructure.child_env import memory_worker_child_environment
from backend.infrastructure.agent_usage_runtime import run_with_usage
from backend.infrastructure.process_runner import SubprocessRunner


class _ContentInvocationRunner:
    """使用统一输出协议执行已构造的 agent 调用。"""

    def __init__(
        self,
        process_runner: SubprocessRunner,
        protocol_registry: IAgentOutputProtocolRegistry,
        config: AppConfig,
    ) -> None:
        self._process_runner = process_runner
        self._protocol_registry = protocol_registry
        self._config = config

    def run(
        self,
        invocation: AgentInvocation,
        prompt: str,
        *,
        timeout: int | None,
        quiet_output: bool = False,
    ) -> CommandResult:
        """运行调用并按 profile 选择结构化协议或普通子进程。"""
        return run_with_usage(
            invocation.agent_name,
            invocation.cwd,
            lambda: self._invoke(invocation, prompt, timeout=timeout, quiet_output=quiet_output),
        )

    def _invoke(
        self, invocation: AgentInvocation, prompt: str, *, timeout: int | None, quiet_output: bool
    ) -> CommandResult:
        timeout, inactivity = agent_timeouts(self._config, "content_generation", timeout, None)
        if invocation.output_protocol != PLAIN_PROTOCOL_ID:
            protocol = self._protocol_registry.resolve(invocation.output_protocol)
            return protocol.relay(
                OutputRelayRequest(
                    argv=invocation.argv,
                    cwd=invocation.cwd,
                    prompt_text=prompt
                    if invocation.prompt_delivery == PROMPT_DELIVERY_STDIN
                    else None,
                    prompt_delivery=invocation.prompt_delivery,
                    timeout=timeout,
                    inactivity_timeout=inactivity,
                    collect_stdout=True,
                    output_sink=_discard_output if quiet_output else None,
                    display_sink=_discard_output if quiet_output else None,
                )
            )
        return self._process_runner.run(
            list(invocation.argv),
            cwd=invocation.cwd,
            capture_output=True,
            timeout=timeout,
            **({"inactivity_timeout": inactivity} if inactivity else {}),
            check=False,
            input_text=prompt if invocation.prompt_delivery == PROMPT_DELIVERY_STDIN else None,
            output_protocol=invocation.output_protocol,
            output_sink=_discard_output if quiet_output else None,
        )


def _create_content_runtime(
    process_runner: SubprocessRunner,
    config: AppConfig | None,
    protocol_registry: IAgentOutputProtocolRegistry | None,
) -> tuple[AppConfig, _ContentInvocationRunner]:
    """为内容生成器解析配置并创建共享调用器。"""
    runtime_config = config or AppConfig()
    if protocol_registry is None:
        from backend.engines.agent_runner.output_protocols import get_output_protocol_registry

        protocol_registry = get_output_protocol_registry()
    return runtime_config, _ContentInvocationRunner(
        process_runner, protocol_registry, runtime_config
    )


class _ContentGeneratorBase:
    """共享内容生成器的配置与调用器初始化。"""

    def __init__(
        self,
        process_runner: SubprocessRunner,
        *,
        config: AppConfig | None = None,
        protocol_registry: IAgentOutputProtocolRegistry | None = None,
    ) -> None:
        """解析运行配置并创建内容调用器。"""
        self._config, self._invocation_runner = _create_content_runtime(
            process_runner, config, protocol_registry
        )


class SubprocessContentGenerator(_ContentGeneratorBase, IContentGenerator):
    """Generate content via a read-only local agent subprocess.

    Implements ``IContentGenerator`` via duck typing.
    """

    def __init__(
        self,
        process_runner: SubprocessRunner,
        *,
        read_only: bool = True,
        config: AppConfig | None = None,
        protocol_registry: IAgentOutputProtocolRegistry | None = None,
    ) -> None:
        """初始化内容生成器。"""
        self._read_only = read_only
        super().__init__(process_runner, config=config, protocol_registry=protocol_registry)

    def generate(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """Run a content generator and return its output.

        When the instance was constructed with ``read_only=True`` (the
        default) the invocation uses the agent's ``generate`` profile
        (declared read-only). The REPL entrypoint constructs the
        generator with ``read_only=False`` so the ``repl`` profile is
        used, allowing file mutations inside the user's confirmation
        model.
        """
        profile = AGENT_PROFILE_REPL if not self._read_only else AGENT_PROFILE_GENERATE
        return self._generate(
            agent_name,
            prompt,
            profile=profile,
            cwd=cwd,
            timeout=timeout,
            model_selection=model_selection,
        )

    def generate_pr_copy(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """在空目录使用禁工具的 profile 生成 PR 文案。

        Args:
            agent_name: 已选择的 Agent。
            prompt: 已内联仓库上下文的提示词。
            cwd: 调用方的仓库目录。
            timeout: 调用超时秒数。
            model_selection: 阶段绑定的模型选择。

        Returns:
            文案生成结果，缺少禁工具 profile 时返回失败。
        """
        try:
            profile = resolve_profile_spec(agent_name, AGENT_PROFILE_JUDGE, self._config)
        except UnknownProfileError as exc:
            return CommandResult((), 1, "", str(exc))
        if not profile.read_only_enforced:
            return CommandResult((), 1, "", f"{agent_name} has no enforced tool-disabled profile")
        with TemporaryDirectory(prefix="kc-pr-copy-") as isolated_dir:
            return self._generate(
                agent_name,
                prompt,
                profile=AGENT_PROFILE_JUDGE,
                cwd=Path(isolated_dir),
                timeout=timeout,
                model_selection=model_selection,
            )

    def generate_isolated_read_only(
        self,
        agent_name: str,
        prompt: str,
        *,
        profile: str,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """在空临时目录中通过强制只读 profile 生成内容。"""
        safe_profile = resolve_enforced_read_only_profile(agent_name, self._config)
        if safe_profile is None or profile != safe_profile:
            return CommandResult(
                (),
                1,
                "",
                f"{agent_name} profile '{profile}' is not the selected enforced read-only profile",
            )
        with TemporaryDirectory(prefix="kc-safe-content-") as isolated_dir:
            return self._generate(
                agent_name,
                prompt,
                profile=safe_profile,
                cwd=Path(isolated_dir),
                timeout=timeout,
                model_selection=model_selection,
            )

    def generate_loop_memory(
        self,
        prompt: str,
        *,
        timeout: int = 120,
    ) -> tuple[str, CommandResult] | None:
        """选择安全执行器，在空临时目录和无凭据环境中生成 loop 记忆建议。

        Args:
            prompt: 已冻结来源与删除抑制约束的 JSON 提示词。
            timeout: 单次后台生成最长秒数。

        Returns:
            ``(agent, result)``，或没有已安装强只读 profile 时返回 ``None``。
        """
        candidates: list[tuple[str, str | None]] = []
        preferred_agent = self._config.memory.learning_agent
        if preferred_agent:
            candidates.append((preferred_agent, None))
        candidates.extend(
            (candidate.agent.strip(), candidate.preset)
            for candidate in effective_fallback_candidates(self._config)
        )
        seen_candidates: set[tuple[str, str | None]] = set()
        for agent_name, preset_name in candidates:
            candidate_key = (agent_name, preset_name)
            if not agent_name or candidate_key in seen_candidates:
                continue
            seen_candidates.add(candidate_key)
            try:
                agent_spec = resolve_agent_spec(agent_name, self._config)
            except ValueError:
                continue
            if shutil.which(agent_spec.bin) is None:
                continue
            safe_profile = self._resolve_enforced_learning_profile(agent_name)
            if safe_profile is None:
                continue
            model_selection = None
            if preset_name is not None:
                try:
                    model_selection = resolve_model_selection(preset_name, self._config)
                except ValueError:
                    continue
                model_selection = drop_model_selection_for_agent(agent_name, model_selection)
            with TemporaryDirectory(prefix="kc-loop-memory-") as isolated_dir:
                with memory_worker_child_environment():
                    result = self._generate(
                        agent_name,
                        prompt,
                        profile=safe_profile,
                        cwd=Path(isolated_dir),
                        timeout=timeout,
                        model_selection=model_selection,
                        quiet_output=True,
                    )
            return agent_name, result
        return None

    def _resolve_enforced_learning_profile(self, agent_name: str) -> str | None:
        """按 judge 优先级寻找注册表明确保障的只读 profile。"""
        for profile_name in (AGENT_PROFILE_JUDGE, AGENT_PROFILE_GENERATE):
            try:
                profile_spec = resolve_profile_spec(agent_name, profile_name, self._config)
            except UnknownProfileError:
                continue
            if profile_spec.read_only_enforced:
                return profile_name
        return None

    def _generate(
        self,
        agent_name: str,
        prompt: str,
        *,
        profile: str,
        cwd: Path,
        timeout: int | None,
        model_selection: ModelSelection | None,
        quiet_output: bool = False,
    ) -> CommandResult:
        """按指定 profile 运行进程并收集输出。"""
        invocation = build_agent_invocation(
            agent_name, profile, prompt, cwd, self._config, model_selection=model_selection
        )
        return self._invocation_runner.run(
            invocation,
            prompt,
            timeout=timeout,
            quiet_output=quiet_output,
        )


def _discard_output(_text: str) -> None:
    """接收后台 worker 的逐字流，避免污染 CLI/worker stdout。"""


class SafePlannerContentGenerator(_ContentGeneratorBase):
    """Generate decision plans via a local agent subprocess.

    The planner runs the agent's ``generate`` profile, which the registry
    must declare ``read_only``——这是只读决策入口（planner / ``kc ask``）
    的 fail-fast 门禁：spec 未声明只读时拒绝启动 agent。Callers are
    responsible for validating and sandboxing the resulting plan.
    """

    def generate(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """Run a planner agent and return its output.

        Raises:
            ValueError: 该 agent 的 ``generate`` profile 未声明
                ``read_only``，不允许作为只读 planner 启动。
        """
        profile_spec = resolve_profile_spec(agent_name, AGENT_PROFILE_GENERATE, self._config)
        if not profile_spec.read_only:
            raise ValueError(
                f"Agent '{agent_name}' profile '{AGENT_PROFILE_GENERATE}' is not declared "
                f"read_only in the agent registry; refusing to start it for read-only "
                f"decision planning. Declare read_only = true for this profile to allow it."
            )
        invocation = build_agent_invocation(
            agent_name,
            AGENT_PROFILE_GENERATE,
            prompt,
            cwd,
            self._config,
            model_selection=model_selection,
        )
        return self._invocation_runner.run(
            invocation,
            prompt,
            timeout=timeout,
        )


def create_planner_runner(
    process_runner: SubprocessRunner | None = None,
    *,
    config: AppConfig | None = None,
    protocol_registry: IAgentOutputProtocolRegistry | None = None,
) -> SafePlannerContentGenerator:
    """Create a safe planner runner instance."""
    return SafePlannerContentGenerator(
        process_runner or SubprocessRunner(),
        config=config,
        protocol_registry=protocol_registry,
    )


def create_content_generator(
    process_runner: SubprocessRunner | None = None,
    *,
    read_only: bool = True,
    config: AppConfig | None = None,
    protocol_registry: IAgentOutputProtocolRegistry | None = None,
) -> SubprocessContentGenerator:
    """Create a content generator instance."""
    return SubprocessContentGenerator(
        process_runner or SubprocessRunner(),
        read_only=read_only,
        config=config,
        protocol_registry=protocol_registry,
    )


__all__ = [
    "SafePlannerContentGenerator",
    "SubprocessContentGenerator",
    "create_content_generator",
    "create_planner_runner",
]
