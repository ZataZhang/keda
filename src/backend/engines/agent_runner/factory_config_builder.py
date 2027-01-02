"""Agent Runner config builders.

Module-level functions that convert pydantic-settings models from
:mod:`backend.infrastructure.config.settings` into the frozen dataclasses
defined in :mod:`backend.core.shared.models.agent_runner`. Split out of
:mod:`backend.engines.agent_runner.factory` so the factories sub-package
can stay focused on object construction.
"""

from __future__ import annotations

from backend.core.shared.models.agent_decision import (
    InteractiveDecisionConfig,
    ReplConfig,
)
from backend.core.shared.models.agent_deliberation import (
    DeliberationAgentProfile,
    DeliberationConfig,
)
from backend.core.shared.models.agent_model_preset import AgentModelPreset
from backend.core.shared.models.agent_runner import (
    AgentFallbackCandidate,
    AppConfig,
    AutopilotConfig,
    BacklogConfig,
    BrowserE2EVerificationCommand,
    DaemonConfig,
    E2EVerificationArtifact,
    GeneratedContentConfig,
    GeneratedContentTargetConfig,
    GitConfig,
    LabelConfig,
    MemoryConfig,
    PostPrSupervisorConfig,
    PrePrReviewConfig,
    PromptConfig,
    RunnerConfig,
    SafetyConfig,
    ValidationConfig,
    VerificationCommand,
    WorktreeConfig,
)
from backend.core.shared.models.agent_session import (
    AgentSessionConfig,
    PreviewProfile,
)
from backend.core.shared.models.agent_spec import (
    AGENT_PROFILES,
    BUILTIN_AGENT_SPECS,
    INTERACTIVE_PROMPT_DELIVERIES,
    NON_INTERACTIVE_PROMPT_DELIVERIES,
    PROMPT_DELIVERIES,
    PROMPT_DELIVERY_NONE,
    AgentCapacityRules,
    AgentProfileSpec,
    AgentSpec,
)
from backend.core.shared.models.agent_stall import StallSupervisorConfig
from backend.core.shared.models.lifecycle_agent import (
    LIFECYCLE_AGENT_KEYS,
    LifecycleAgentsConfig,
    LifecyclePresetsConfig,
    concrete_declared_agent,
)
from backend.infrastructure.config.agent_runner_settings import (
    AgentRunnerE2eVerificationCommandSettings,
)
from backend.infrastructure.config.settings import (
    AgentRunnerAgentCapacityRulesSettings,
    AgentRunnerAgentProfileSettings,
    AgentRunnerAgentSettings,
    AgentRunnerDeliberationSettings,
    AgentRunnerGeneratedContentSettings,
    AgentRunnerGeneratedContentTargetSettings,
    AgentRunnerLifecycleAgentsSettings,
    AgentRunnerLifecyclePresetsSettings,
    AgentRunnerMemorySettings,
    AgentRunnerPresetSettings,
    AgentRunnerReplSettings,
    AgentRunnerSettings,
    AgentRunnerStallSupervisorSettings,
    AgentSessionSettings,
)


def _build_generated_content_target_config(
    target_settings: AgentRunnerGeneratedContentTargetSettings,
) -> GeneratedContentTargetConfig:
    """Convert pydantic target settings to frozen core config."""
    return GeneratedContentTargetConfig(
        enabled=target_settings.enabled,
        mode=target_settings.mode,
        output=target_settings.output,
        title_template=target_settings.title_template,
        body_template=target_settings.body_template,
        agent=target_settings.agent,
        timeout_seconds=target_settings.timeout_seconds,
        prompt=target_settings.prompt,
        include_commit_log=target_settings.include_commit_log,
        include_diff_stat=target_settings.include_diff_stat,
    )


def _build_generated_content_config(
    gc_settings: AgentRunnerGeneratedContentSettings,
    *,
    lifecycle_default_agent: str | None = None,
) -> GeneratedContentConfig:
    """Convert pydantic generated-content settings to frozen core config.

    ``lifecycle_default_agent`` 是生命周期矩阵 ``content_generation`` 显式声明的
    具体 agent（装配期派生），非空时优先于 ``default_agent``。
    """
    return GeneratedContentConfig(
        enabled=gc_settings.enabled,
        fallback=gc_settings.fallback,
        max_input_chars=gc_settings.max_input_chars,
        default_agent=gc_settings.default_agent,
        lifecycle_default_agent=lifecycle_default_agent,
        issue_from_prd=_build_generated_content_target_config(gc_settings.issue_from_prd),
        issue_from_prompt=_build_generated_content_target_config(gc_settings.issue_from_prompt),
        draft_pr=_build_generated_content_target_config(gc_settings.draft_pr),
        prd_from_issue=_build_generated_content_target_config(gc_settings.prd_from_issue),
    )


def _build_deliberation_config(
    deliberation_settings: AgentRunnerDeliberationSettings,
) -> DeliberationConfig:
    """Convert pydantic deliberation settings to frozen core config."""
    profiles = tuple(
        DeliberationAgentProfile(
            profile_id=profile_id,
            agent=profile.agent,
            role=profile.role,
            behavior_prompt=profile.behavior_prompt,
        )
        for profile_id, profile in deliberation_settings.profiles.items()
    )
    return DeliberationConfig(
        default_rounds=deliberation_settings.default_rounds,
        default_synthesizer=deliberation_settings.default_synthesizer,
        default_output_dir=deliberation_settings.default_output_dir,
        continue_on_agent_error=deliberation_settings.continue_on_agent_error,
        agent_failure_timeout_seconds=deliberation_settings.agent_failure_timeout_seconds,
        stale_rounds_before_hint=deliberation_settings.stale_rounds_before_hint,
        profiles=profiles,
    )


def _build_verification_commands(
    entries: list[str | AgentRunnerE2eVerificationCommandSettings],
) -> tuple[VerificationCommand, ...]:
    """Convert verification command settings to the frozen core view.

    纯字符串条目原样透传（解析与执行行为逐字段不变）；E2E 结构化条目
    转成 :class:`BrowserE2EVerificationCommand`，由验证管线分发执行。
    """
    built: list[VerificationCommand] = []
    for entry in entries:
        if isinstance(entry, str):
            built.append(entry)
            continue
        built.append(
            BrowserE2EVerificationCommand(
                kind=entry.kind,
                script=entry.script,
                app_start=entry.app_start,
                ready_url=entry.ready_url,
                ready_timeout_seconds=entry.ready_timeout_seconds,
                startup_wait_seconds=entry.startup_wait_seconds,
                probe=entry.probe,
                timeout_seconds=entry.timeout_seconds,
                inactivity_timeout_seconds=entry.inactivity_timeout_seconds,
                env_allow=tuple(entry.env_allow),
                artifacts=tuple(
                    E2EVerificationArtifact(
                        path=artifact.path,
                        mime=artifact.mime,
                        min_size=artifact.min_size,
                        key_claim=artifact.key_claim,
                    )
                    for artifact in entry.artifacts
                ),
            )
        )
    return tuple(built)


def _build_memory_config(
    memory_settings: AgentRunnerMemorySettings,
) -> MemoryConfig:
    """Convert pydantic memory settings to frozen core config."""
    return MemoryConfig(
        enabled=memory_settings.enabled,
        base_dir=memory_settings.base_dir,
        skill_drafts_dir=memory_settings.skill_drafts_dir,
        promoted_skills_dirs=tuple(memory_settings.promoted_skills_dirs),
        top_k_skills=memory_settings.top_k_skills,
        top_k_facts=memory_settings.top_k_facts,
        auto_promote=memory_settings.auto_promote,
        auto_promote_threshold=memory_settings.auto_promote_threshold,
        auto_promote_min_success_rate=(memory_settings.auto_promote_min_success_rate),
        learning_agent=memory_settings.learning_agent,
    )


def _build_repl_config(repl_settings: AgentRunnerReplSettings) -> ReplConfig:
    """Convert pydantic REPL settings to frozen core config."""
    return ReplConfig(
        enabled=repl_settings.enabled,
        default_agent=repl_settings.default_agent,
        default_output_dir=repl_settings.default_output_dir,
        max_context_chars=repl_settings.max_context_chars,
        agent_timeout_seconds=repl_settings.agent_timeout_seconds,
        auto_confirm_commands=tuple(repl_settings.auto_confirm_commands),
        confirm_commands=tuple(repl_settings.confirm_commands),
    )


def _merge_profile_settings(
    base_profile: AgentProfileSpec | None,
    profile_settings: AgentRunnerAgentProfileSettings | None,
    *,
    agent_name: str,
    profile_name: str,
) -> AgentProfileSpec:
    """把单个用途的稀疏配置覆盖合并到基础 profile spec 上。

    Args:
        base_profile: 内置（或全局层）基础 spec；全新用途时为 ``None``。
        profile_settings: 配置声明；``None`` 时直接返回基础 spec。
        agent_name: 报错上下文用的 agent 名。
        profile_name: 报错上下文用的用途名。

    Returns:
        合并后的 :class:`AgentProfileSpec`。

    Raises:
        ValueError: 用途名不在闭集、``prompt_delivery`` 非法、或全新用途
            缺 ``prompt_delivery`` 等关键字段。
    """
    if profile_name not in AGENT_PROFILES:
        raise ValueError(
            f"agents.{agent_name}.profiles.{profile_name}: unknown profile "
            f"'{profile_name}'. Valid profiles: {', '.join(AGENT_PROFILES)}."
        )
    if profile_settings is None:
        if base_profile is None:
            raise ValueError(
                f"agents.{agent_name}.profiles.{profile_name} is declared empty and "
                f"has no built-in default; declare at least prompt_delivery."
            )
        return base_profile
    declared = profile_settings.model_fields_set
    prompt_delivery = profile_settings.prompt_delivery
    if prompt_delivery is None:
        if base_profile is None:
            raise ValueError(
                f"agents.{agent_name}.profiles.{profile_name}: prompt_delivery is "
                f"required for a new profile. Valid values: {', '.join(PROMPT_DELIVERIES)}."
            )
        prompt_delivery = base_profile.prompt_delivery
    elif prompt_delivery not in PROMPT_DELIVERIES:
        raise ValueError(
            f"agents.{agent_name}.profiles.{profile_name}: invalid prompt_delivery "
            f"'{prompt_delivery}'. Valid values: {', '.join(PROMPT_DELIVERIES)}."
        )
    elif prompt_delivery == PROMPT_DELIVERY_NONE:
        # "none" 只为原生交互入口而存在（那里"不投递"是一个诚实的结论）；非交互
        # 用途声明它等于悄悄把提示词丢掉，agent 会拿到一条空命令。
        raise ValueError(
            f"agents.{agent_name}.profiles.{profile_name}: prompt_delivery='none' is only "
            "valid for the native interactive profile; a non-interactive invocation must "
            f"declare how its prompt is delivered "
            f"({', '.join(NON_INTERACTIVE_PROMPT_DELIVERIES)})."
        )
    if prompt_delivery == "flag" and profile_settings.prompt_flag is None:
        base_prompt_flag = base_profile.prompt_flag if base_profile is not None else None
    else:
        base_prompt_flag = None
    prompt_flag = profile_settings.prompt_flag if "prompt_flag" in declared else base_prompt_flag
    if prompt_delivery == "flag" and not prompt_flag:
        raise ValueError(
            f"agents.{agent_name}.profiles.{profile_name}: prompt_delivery='flag' "
            f"requires prompt_flag."
        )
    # ``read_only_enforced`` 说的是"这串 argv 里有 provider 自己的只读沙箱/禁工具开关"。
    # 因此它跟着 argv 走：配置覆盖了任何一段命令片段，内置默认的强制声明就失效，必须
    # 重新显式声明——否则把 codex 的 ``--sandbox read-only`` 换成别的，调用方仍会
    # 以为这一次写不进工作区。
    argv_overridden = {"args", "tail_args", "expand"} & declared
    inherited_enforced = (
        base_profile.read_only_enforced
        if base_profile is not None and not argv_overridden
        else False
    )
    return AgentProfileSpec(
        args=tuple(
            profile_settings.args
            if profile_settings.args is not None
            else (base_profile.args if base_profile is not None else ())
        ),
        prompt_flag=prompt_flag,
        prompt_delivery=prompt_delivery,
        output_protocol=(
            profile_settings.output_protocol
            if profile_settings.output_protocol is not None
            else (base_profile.output_protocol if base_profile is not None else "plain")
        ),
        tail_args=tuple(
            profile_settings.tail_args
            if profile_settings.tail_args is not None
            else (base_profile.tail_args if base_profile is not None else ())
        ),
        resume_tail_args=tuple(
            profile_settings.resume_tail_args
            if profile_settings.resume_tail_args is not None
            else (base_profile.resume_tail_args if base_profile is not None else ())
        ),
        expand=tuple(
            profile_settings.expand
            if profile_settings.expand is not None
            else (base_profile.expand if base_profile is not None else ())
        ),
        read_only=(
            profile_settings.read_only
            if profile_settings.read_only is not None
            else (base_profile.read_only if base_profile is not None else False)
        ),
        read_only_enforced=(
            profile_settings.read_only_enforced
            if "read_only_enforced" in declared
            else inherited_enforced
        ),
    )


def _merge_agent_settings(
    agent_name: str,
    agent_settings: AgentRunnerAgentSettings,
    base_spec: AgentSpec | None,
) -> AgentSpec:
    """把一个 ``[agent_runner.agents.<name>]`` 声明合并到基础 spec 上。

    覆盖既有 agent 时未声明字段逐字段回落内置默认；注册全新 agent 时
    ``bin`` / ``label`` 必填。
    """
    if base_spec is None and (agent_settings.bin is None or agent_settings.label is None):
        missing_fields = ", ".join(
            field_name
            for field_name, value in (
                ("bin", agent_settings.bin),
                ("label", agent_settings.label),
            )
            if value is None
        )
        raise ValueError(f"agents.{agent_name}: new agent registration requires {missing_fields}.")
    label_color = agent_settings.label_color
    if label_color is not None and (
        len(label_color) != 6 or any(c not in "0123456789abcdefABCDEF" for c in label_color)
    ):
        raise ValueError(
            f"agents.{agent_name}: label_color must be 6 hex digits (without '#'); "
            f"got {label_color!r}."
        )
    profiles: dict[str, AgentProfileSpec] = {}
    for profile_name in AGENT_PROFILES:
        profile_settings = agent_settings.profiles.get(profile_name)
        base_profile = base_spec.profiles.get(profile_name) if base_spec is not None else None
        # 两侧都没有该用途时直接跳过，不触发"声明为空且无内置默认"的报错。
        # 这既覆盖"全新 agent 只声明部分用途"，也覆盖"内置 spec 本身就缺该用途"
        # 的 agent（例如只提供 run / deliberate / repl 的 agent）——后者若被跳过条件
        # 漏掉，它在 config.toml 里照抄出厂注册块时就会因为"缺某个用途"而无法加载。
        # 显式写空段 `[agents.<name>.profiles.<p>]` 仍会走到下面并正确报错：
        # 那种情况下 ``profile_settings`` 是"存在但为空"的对象，不是 ``None``。
        if profile_settings is None and base_profile is None:
            continue
        merged_profile = _merge_profile_settings(
            base_profile,
            profile_settings,
            agent_name=agent_name,
            profile_name=profile_name,
        )
        if merged_profile is not None:
            profiles[profile_name] = merged_profile
    for profile_name in agent_settings.profiles:
        if profile_name not in AGENT_PROFILES:
            _merge_profile_settings(
                None,
                agent_settings.profiles[profile_name],
                agent_name=agent_name,
                profile_name=profile_name,
            )
    return AgentSpec(
        bin=agent_settings.bin
        if agent_settings.bin is not None
        else (base_spec.bin if base_spec else agent_settings.bin),  # type: ignore[union-attr]
        label=agent_settings.label
        if agent_settings.label is not None
        else (base_spec.label if base_spec else agent_settings.label),  # type: ignore[union-attr]
        label_color=label_color
        if label_color is not None
        else (base_spec.label_color if base_spec else "5319E7"),
        label_description=(
            agent_settings.label_description
            if agent_settings.label_description is not None
            else (base_spec.label_description if base_spec else "")
        ),
        auth_home=(
            agent_settings.auth_home
            if agent_settings.auth_home is not None
            else (base_spec.auth_home if base_spec else None)
        ),
        auth_include=tuple(
            agent_settings.auth_include
            if agent_settings.auth_include is not None
            else (base_spec.auth_include if base_spec else ())
        ),
        auth_exclude=tuple(
            agent_settings.auth_exclude
            if agent_settings.auth_exclude is not None
            else (base_spec.auth_exclude if base_spec else ())
        ),
        project_skills_dir=(
            agent_settings.project_skills_dir
            if agent_settings.project_skills_dir is not None
            else (base_spec.project_skills_dir if base_spec else None)
        ),
        # 模型参数模板：未声明时逐字段回落内置默认（如 claude/codebuddy 的种子模板）。
        model_args=tuple(
            agent_settings.model_args
            if agent_settings.model_args is not None
            else (base_spec.model_args if base_spec else ())
        ),
        reasoning_effort_args=tuple(
            agent_settings.reasoning_effort_args
            if agent_settings.reasoning_effort_args is not None
            else (base_spec.reasoning_effort_args if base_spec else ())
        ),
        # 会话续传能力声明：未声明时回落内置默认。
        supports_resume=(
            agent_settings.supports_resume
            if agent_settings.supports_resume is not None
            else (base_spec.supports_resume if base_spec else False)
        ),
        resume_args=tuple(
            agent_settings.resume_args
            if agent_settings.resume_args is not None
            else (base_spec.resume_args if base_spec else ())
        ),
        goal_capabilities=base_spec.goal_capabilities if base_spec else (),
        profiles=profiles,
        interactive=_merge_interactive_settings(
            agent_name,
            agent_settings.interactive,
            base_spec.interactive if base_spec is not None else None,
        ),
        capacity_rules=_merge_capacity_rules_settings(
            agent_settings.capacity_rules,
            base_spec.capacity_rules if base_spec is not None else AgentCapacityRules(),
        ),
    )


def _merge_capacity_rules_settings(
    capacity_settings: AgentRunnerAgentCapacityRulesSettings | None,
    base_rules: AgentCapacityRules,
) -> AgentCapacityRules:
    """把 ``[agent_runner.agents.<name>.capacity_rules]`` 覆盖合并到内置规则上。"""
    if capacity_settings is None:
        return base_rules
    return AgentCapacityRules(
        quota_limit_patterns=(
            tuple(capacity_settings.quota_limit_patterns)
            if capacity_settings.quota_limit_patterns is not None
            else base_rules.quota_limit_patterns
        ),
        balance_exhausted_patterns=(
            tuple(capacity_settings.balance_exhausted_patterns)
            if capacity_settings.balance_exhausted_patterns is not None
            else base_rules.balance_exhausted_patterns
        ),
        reset_at_patterns=(
            tuple(capacity_settings.reset_at_patterns)
            if capacity_settings.reset_at_patterns is not None
            else base_rules.reset_at_patterns
        ),
    )


def _merge_interactive_settings(
    agent_name: str,
    interactive_settings: AgentRunnerAgentProfileSettings | None,
    base_interactive: AgentProfileSpec | None,
) -> AgentProfileSpec | None:
    """把 ``[agent_runner.agents.<name>.interactive]`` 覆盖合并到内置交互声明上。

    交互声明不在 :data:`AGENT_PROFILES` 闭集里，因此不能复用
    :func:`_merge_profile_settings`（它会以"用途名不在闭集"拒绝），但它确实需要
    同一套逐字段回落语义：只想补一段交互 argv 的仓库配置不该被迫重抄
    ``prompt_delivery`` / ``output_protocol``。

    交互形态只允许三种 bootstrap 投递方式：``argv_tail``（首个位置参数）、
    ``flag``（provider 自己的 system-prompt flag）、``none``（不投递）。
    ``stdin`` 被排除——交互会话的 stdin 属于用户，KC 往里写等于抢走输入。

    Args:
        agent_name: 报错上下文用的 agent 名。
        interactive_settings: 配置声明；``None`` 时直接返回内置声明。
        base_interactive: 内置基础声明；全新 agent 两侧都可能为空。

    Returns:
        合并后的交互声明；两侧都没声明时返回 ``None``（该 agent 不支持交互入口）。

    Raises:
        ValueError: 投递方式不在交互闭集内，或 ``prompt_delivery="flag"`` 却
            没有声明 ``prompt_flag``。
    """
    if interactive_settings is None:
        return base_interactive
    declared_fields = interactive_settings.model_fields_set
    prompt_delivery = (
        interactive_settings.prompt_delivery
        if interactive_settings.prompt_delivery is not None
        else (base_interactive.prompt_delivery if base_interactive is not None else "argv_tail")
    )
    if prompt_delivery not in INTERACTIVE_PROMPT_DELIVERIES:
        raise ValueError(
            f"agents.{agent_name}.interactive: prompt_delivery='{prompt_delivery}' is not "
            f"valid for the native interactive profile. Valid values: "
            f"{', '.join(INTERACTIVE_PROMPT_DELIVERIES)} ('stdin' belongs to "
            "non-interactive profiles only — an interactive session's stdin is the user's)."
        )
    prompt_flag = (
        interactive_settings.prompt_flag
        if "prompt_flag" in declared_fields
        else (base_interactive.prompt_flag if base_interactive is not None else None)
    )
    if prompt_delivery == "flag" and not prompt_flag:
        raise ValueError(
            f"agents.{agent_name}.interactive: prompt_delivery='flag' requires prompt_flag "
            "(the provider's own system-prompt argument)."
        )
    return AgentProfileSpec(
        args=tuple(
            interactive_settings.args
            if interactive_settings.args is not None
            else (base_interactive.args if base_interactive is not None else ())
        ),
        prompt_flag=prompt_flag,
        prompt_delivery=prompt_delivery,
        output_protocol=(
            interactive_settings.output_protocol
            if interactive_settings.output_protocol is not None
            else (base_interactive.output_protocol if base_interactive is not None else "plain")
        ),
        tail_args=tuple(
            interactive_settings.tail_args
            if interactive_settings.tail_args is not None
            else (base_interactive.tail_args if base_interactive is not None else ())
        ),
        expand=tuple(
            interactive_settings.expand
            if interactive_settings.expand is not None
            else (base_interactive.expand if base_interactive is not None else ())
        ),
        read_only=(
            interactive_settings.read_only
            if interactive_settings.read_only is not None
            else (base_interactive.read_only if base_interactive is not None else False)
        ),
    )


def build_agent_registry_from_settings(
    agent_settings: dict[str, AgentRunnerAgentSettings],
    *,
    base_registry: dict[str, AgentSpec] | None = None,
) -> dict[str, AgentSpec]:
    """从配置的 ``agents`` 声明构建完整 agent 注册表。

    内置默认（``BUILTIN_AGENT_SPECS`` 或调用方给定的基础注册表）在前，
    配置声明逐字段覆盖在后；覆盖既有 agent 保持其原注册顺序，新 agent
    追加在末尾（``choose_agent`` 的标签匹配按先到先得）。
    """
    registry = dict(base_registry if base_registry is not None else BUILTIN_AGENT_SPECS)
    for agent_name, agent_settings in agent_settings.items():
        registry[agent_name] = _merge_agent_settings(
            agent_name, agent_settings, registry.get(agent_name)
        )
    return registry


def build_label_config_from_settings(
    label_settings,
    agent_registry: dict[str, AgentSpec],
) -> LabelConfig:
    """从 agent 注册表派生 ``LabelConfig``，并应用旧版 labels 键的兼容覆盖。

    ``agent_labels`` 由注册表按注册顺序派生（agent 名 -> 路由标签）；
    ``[agent_runner.labels]`` 的 ``codex`` / ``claude`` / ``kimi`` 旧键
    仍作为对应 agent 标签的覆盖来源（FR-12）。
    """
    agent_labels = {name: spec.label for name, spec in agent_registry.items()}
    agent_labels.update(label_settings.legacy_agent_label_overrides())
    return LabelConfig(
        ready=label_settings.ready,
        running=label_settings.running,
        supervising=label_settings.supervising,
        review=label_settings.review,
        human_review=label_settings.human_review,
        failed=label_settings.failed,
        blocked=label_settings.blocked,
        waiting=label_settings.waiting,
        validation_pending=label_settings.validation_pending,
        validation_passed=label_settings.validation_passed,
        verifier_passed=label_settings.verifier_passed,
        rework_prd=label_settings.rework_prd,
        deliberate=label_settings.deliberate,
        direct_pr=label_settings.direct_pr,
        auto_merge=label_settings.auto_merge,
        prd_auto_merge=label_settings.prd_auto_merge,
        agent_labels=agent_labels,
    )


def build_lifecycle_agents_config_from_settings(
    lifecycle_settings: AgentRunnerLifecycleAgentsSettings,
) -> LifecycleAgentsConfig:
    """从 pydantic 设置构建生命周期矩阵的**全局层**声明视图。

    只收录显式声明的键（``None`` 表示未声明，交由解析函数回落）；仓库层的
    声明由 ``merge_repository_config`` 另行合并，因此这里 ``repository_layer``
    恒为空。

    Args:
        lifecycle_settings: ``[agent_runner.lifecycle_agents]`` 段设置。

    Returns:
        仅含全局层声明的 :class:`LifecycleAgentsConfig`。
    """
    global_layer = {
        lifecycle_key: getattr(lifecycle_settings, lifecycle_key)
        for lifecycle_key in LIFECYCLE_AGENT_KEYS
        if getattr(lifecycle_settings, lifecycle_key) is not None
    }
    return LifecycleAgentsConfig(global_layer=global_layer)


def build_agent_presets_from_settings(
    preset_settings: dict[str, AgentRunnerPresetSettings],
) -> dict[str, AgentModelPreset]:
    """从 ``[agent_runner.presets.<name>]`` 配置构建核心层预设清单。

    Args:
        preset_settings: 配置段声明（预设名 -> 字段）。

    Returns:
        预设名 -> :class:`AgentModelPreset`（保持配置声明顺序）。
    """
    return {
        preset_name: AgentModelPreset(
            agent=preset_setting.agent,
            model=preset_setting.model,
            reasoning_effort=preset_setting.reasoning_effort,
        )
        for preset_name, preset_setting in preset_settings.items()
    }


def build_lifecycle_presets_config_from_settings(
    lifecycle_preset_settings: AgentRunnerLifecyclePresetsSettings,
) -> LifecyclePresetsConfig:
    """从 ``[agent_runner.lifecycle_presets]`` 配置构建**全局层**绑定视图。

    只收录显式声明的键；仓库层绑定由 ``merge_repository_config`` 另行合并，
    因此 ``repository_layer`` 恒为空。
    """
    global_layer = {
        lifecycle_key: getattr(lifecycle_preset_settings, lifecycle_key)
        for lifecycle_key in LIFECYCLE_AGENT_KEYS
        if getattr(lifecycle_preset_settings, lifecycle_key) is not None
    }
    return LifecyclePresetsConfig(global_layer=global_layer)


def _build_agent_session_config(
    session_settings: AgentSessionSettings,
) -> AgentSessionConfig:
    """把 ``[agent_session]`` 配置段转换为冻结的领域视图。

    预览 argv 从 list 收敛成 tuple（领域侧一律是不可变序列）；ready URL 的回环
    校验已在配置层完成，这里原样搬运，不再重复判定。
    """
    preview_settings = session_settings.preview
    return AgentSessionConfig(
        default_agent=session_settings.default_agent,
        bootstrap_enabled=session_settings.bootstrap_enabled,
        skill_install_check_enabled=session_settings.skill_install_check_enabled,
        preview=PreviewProfile(
            argv=tuple(preview_settings.argv),
            ready_url=preview_settings.ready_url,
            ready_timeout_seconds=preview_settings.ready_timeout_seconds,
        ),
    )


def _build_stall_supervisor_config(
    supervisor_settings: AgentRunnerStallSupervisorSettings,
) -> StallSupervisorConfig:
    """把 ``[agent_runner.stall_supervisor]`` 配置段转换为冻结的领域视图。"""
    return StallSupervisorConfig(
        enabled=supervisor_settings.enabled,
        check_interval_seconds=supervisor_settings.check_interval_seconds,
        stalled_after_seconds=supervisor_settings.stalled_after_seconds,
        agent=supervisor_settings.agent,
        diagnosis_timeout_seconds=supervisor_settings.diagnosis_timeout_seconds,
        diagnosis_inactivity_timeout_seconds=(
            supervisor_settings.diagnosis_inactivity_timeout_seconds
        ),
    )


def build_app_config_from_settings(
    agent_runner_settings: AgentRunnerSettings,
) -> AppConfig:
    """Convert pydantic-settings ``AgentRunnerSettings`` to frozen ``AppConfig``."""
    label_settings = agent_runner_settings.labels
    git_settings = agent_runner_settings.git
    worktree_settings = agent_runner_settings.worktree
    runner_settings = agent_runner_settings.runner
    memory_settings = agent_runner_settings.memory
    safety_settings = agent_runner_settings.safety
    autopilot_settings = agent_runner_settings.autopilot
    backlog_settings = agent_runner_settings.backlog
    validation_settings = agent_runner_settings.validation
    prompt_settings = agent_runner_settings.prompts

    pre_pr = agent_runner_settings.pre_pr_review
    post_supervisor = agent_runner_settings.post_pr_supervisor
    lifecycle_agents = build_lifecycle_agents_config_from_settings(
        agent_runner_settings.lifecycle_agents
    )
    generated_content = _build_generated_content_config(
        agent_runner_settings.generated_content,
        lifecycle_default_agent=concrete_declared_agent(lifecycle_agents, "content_generation"),
    )
    interactive_decision = agent_runner_settings.interactive_decision
    repl = _build_repl_config(agent_runner_settings.repl)
    agent_session = _build_agent_session_config(agent_runner_settings.session)
    stall_supervisor = _build_stall_supervisor_config(agent_runner_settings.stall_supervisor)
    deliberation = _build_deliberation_config(agent_runner_settings.deliberation)
    agent_registry = build_agent_registry_from_settings(agent_runner_settings.agents)
    labels = build_label_config_from_settings(label_settings, agent_registry)

    return AppConfig(
        agents=agent_registry,
        labels=labels,
        git=GitConfig(
            remote=git_settings.remote,
            base_branch=git_settings.base_branch,
        ),
        worktree=WorktreeConfig(
            create_command=worktree_settings.create_command,
            reuse_command=worktree_settings.reuse_command,
            path_command=worktree_settings.path_command,
            provision_database=worktree_settings.provision_database,
            base_branch=git_settings.base_branch,
            migration_command=worktree_settings.migration_command,
        ),
        runner=RunnerConfig(
            max_concurrent_issues=runner_settings.max_concurrent_issues,
            claim_authors=tuple(
                login.strip() for login in runner_settings.claim_authors if login.strip()
            ),
            default_agent=runner_settings.default_agent,
            max_recovery_attempts=runner_settings.max_recovery_attempts,
            recovery_retry_delay_seconds=runner_settings.recovery_retry_delay_seconds,
            agent_fallback_order=tuple(runner_settings.agent_fallback_order),
            agent_fallback_candidates=tuple(
                AgentFallbackCandidate(agent=candidate.agent, preset=candidate.preset)
                for candidate in runner_settings.agent_fallback_candidates
            ),
            max_agent_switches=runner_settings.max_agent_switches,
            transient_retry_attempts=runner_settings.transient_retry_attempts,
            transient_retry_delay_seconds=runner_settings.transient_retry_delay_seconds,
            timeout_resume_attempts=runner_settings.timeout_resume_attempts,
            timeout_seconds=runner_settings.timeout_seconds,
            fix_agent_enabled=runner_settings.fix_agent_enabled,
            fix_timeout_seconds=runner_settings.fix_timeout_seconds,
            recovery_timeout_seconds=runner_settings.recovery_timeout_seconds,
            closeout_agent_enabled=runner_settings.closeout_agent_enabled,
            closeout_timeout_seconds=runner_settings.closeout_timeout_seconds,
            closeout_visual_timeout_seconds=runner_settings.closeout_visual_timeout_seconds,
            inactivity_timeout_seconds=runner_settings.inactivity_timeout_seconds,
            verification_commands=_build_verification_commands(
                runner_settings.verification_commands
            ),
            pre_commit_verification_command=runner_settings.pre_commit_verification_command,
        ),
        memory=_build_memory_config(memory_settings),
        safety=SafetyConfig(
            auto_merge=safety_settings.auto_merge,
            forbidden_path_patterns=tuple(safety_settings.forbidden_path_patterns),
            forbidden_path_exceptions=tuple(safety_settings.forbidden_path_exceptions),
        ),
        autopilot=AutopilotConfig(
            enabled=autopilot_settings.enabled,
            merge_method=autopilot_settings.merge_method,
            require_verifier_pass=autopilot_settings.require_verifier_pass,
            auto_sign_off=autopilot_settings.auto_sign_off,
            merge_check_timeout_seconds=autopilot_settings.merge_check_timeout_seconds,
        ),
        prd_publish_strategy=agent_runner_settings.prd.publish_strategy,
        backlog=BacklogConfig(auto_advance=backlog_settings.auto_advance),
        validation=ValidationConfig(
            enabled=validation_settings.enabled,
            evidence_dir=validation_settings.evidence_dir,
            branch_prefix=validation_settings.branch_prefix,
            evidence_format_check=validation_settings.evidence_format_check,
            parse_evidence_format_with_agent=validation_settings.parse_evidence_format_with_agent,
            language=validation_settings.language,
            structured_evidence=validation_settings.structured_evidence,
            require_negative_control=validation_settings.require_negative_control,
            reexecute_commands=validation_settings.reexecute_commands,
            reexecute_timeout_seconds=validation_settings.reexecute_timeout_seconds,
            reexecute_cache_enabled=validation_settings.reexecute_cache_enabled,
            record_only_commands=validation_settings.record_only_commands,
            verifier_enabled=validation_settings.verifier_enabled,
            verifier_agent=validation_settings.verifier_agent,
            verifier_timeout_seconds=validation_settings.verifier_timeout_seconds,
            verifier_inactivity_timeout_seconds=(
                validation_settings.verifier_inactivity_timeout_seconds
            ),
            artifact_health_enabled=validation_settings.artifact_health_enabled,
            frontend_visual_evidence_required=validation_settings.frontend_visual_evidence_required,
            frontend_paths=tuple(validation_settings.frontend_paths),
            visual_review_mode=validation_settings.visual_review_mode,
        ),
        prompts=PromptConfig(
            default_phase=prompt_settings.default_phase,
            phases=dict(prompt_settings.phases),
        ),
        pre_pr_review=PrePrReviewConfig(
            enabled=pre_pr.enabled,
            review_agent=pre_pr.review_agent,
            allow_same_agent=pre_pr.allow_same_agent,
            repair_agent=pre_pr.repair_agent,
            max_attempts=pre_pr.max_attempts,
            timeout_seconds=pre_pr.timeout_seconds,
            inactivity_timeout_seconds=pre_pr.inactivity_timeout_seconds,
            commit_request_reminder_attempts=pre_pr.commit_request_reminder_attempts,
            review_prompt_template=tuple(pre_pr.review_prompt_template),
        ),
        post_pr_supervisor=PostPrSupervisorConfig(
            enabled=post_supervisor.enabled,
            supervisor_agent=post_supervisor.supervisor_agent,
            repair_agent=post_supervisor.repair_agent,
            max_repair_attempts=post_supervisor.max_repair_attempts,
            max_rebase_rounds=post_supervisor.max_rebase_rounds,
            max_agent_crash_retries=post_supervisor.max_agent_crash_retries,
            crash_retry_initial_backoff_seconds=(
                post_supervisor.crash_retry_initial_backoff_seconds
            ),
            crash_retry_max_backoff_seconds=(post_supervisor.crash_retry_max_backoff_seconds),
            key_paths=tuple(post_supervisor.key_paths),
            max_diff_chars=post_supervisor.max_diff_chars,
            previous_findings_injection_enabled=(
                post_supervisor.previous_findings_injection_enabled
            ),
            findings_artifact_dir=post_supervisor.findings_artifact_dir,
        ),
        generated_content=generated_content,
        interactive_decision=InteractiveDecisionConfig(
            enabled=interactive_decision.enabled,
            default_agent=interactive_decision.default_agent,
            default_output_dir=interactive_decision.default_output_dir,
            planner_timeout_seconds=interactive_decision.planner_timeout_seconds,
            max_context_chars=interactive_decision.max_context_chars,
            allow_execute_yes=interactive_decision.allow_execute_yes,
        ),
        repl=repl,
        agent_session=agent_session,
        stall_supervisor=stall_supervisor,
        daemon=DaemonConfig(
            recovery_mode=agent_runner_settings.daemon.recovery_mode,
            hosted_maintenance_enabled=(agent_runner_settings.daemon.hosted_maintenance_enabled),
            disk_low_watermark_bytes=(agent_runner_settings.daemon.disk_low_watermark_bytes),
            disk_resume_watermark_bytes=(agent_runner_settings.daemon.disk_resume_watermark_bytes),
            presence_enabled=agent_runner_settings.daemon.presence_enabled,
            lease_ttl_seconds=agent_runner_settings.daemon.lease_ttl_seconds,
        ),
        deliberation=deliberation,
        lifecycle_agents=lifecycle_agents,
        agent_presets=build_agent_presets_from_settings(agent_runner_settings.presets),
        lifecycle_presets=build_lifecycle_presets_config_from_settings(
            agent_runner_settings.lifecycle_presets
        ),
    )


__all__ = [
    "build_app_config_from_settings",
    "build_lifecycle_agents_config_from_settings",
]
