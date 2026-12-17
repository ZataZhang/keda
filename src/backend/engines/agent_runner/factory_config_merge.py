"""Agent Runner config-merge helpers.

Holds the ``_merge_*`` helpers and :func:`merge_repository_config` that
fuse a repository-specific override into a global :class:`AppConfig`.
Extracted out of :mod:`backend.engines.agent_runner.factory` so each
helper module stays under the file-line ceiling.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from pydantic import BaseModel

from backend.core.shared.models.agent_deliberation import (
    DeliberationAgentProfile,
    DeliberationConfig,
)
from backend.core.shared.models.agent_model_preset import AgentModelPreset
from backend.core.shared.models.agent_runner import (
    AppConfig,
    DaemonConfig,
    GeneratedContentConfig,
    GeneratedContentTargetConfig,
    LabelConfig,
    PromptConfig,
    RepositoryIdentity,
)
from backend.core.shared.models.agent_session import (
    AgentSessionConfig,
    PreviewProfile,
)
from backend.core.shared.models.agent_spec import AgentSpec
from backend.core.shared.models.lifecycle_agent import (
    LIFECYCLE_AGENT_KEYS,
    LifecycleAgentsConfig,
    LifecyclePresetsConfig,
    concrete_declared_agent,
)
from backend.engines.agent_runner.factory_config_builder import (
    build_agent_registry_from_settings,
)
from backend.infrastructure.config.settings import (
    AgentRunnerAgentSettings,
    AgentRunnerDaemonSettings,
    AgentRunnerDeliberationSettings,
    AgentRunnerGeneratedContentSettings,
    AgentRunnerGeneratedContentTargetSettings,
    AgentRunnerLabelSettings,
    AgentRunnerLifecycleAgentsSettings,
    AgentRunnerLifecyclePresetsSettings,
    AgentRunnerPresetSettings,
    AgentRunnerPromptSettings,
    AgentRunnerRepositorySettings,
    AgentSessionSettings,
)


def _model_to_dict(model: object) -> dict:
    """Convert a pydantic BaseModel or dataclass to a plain dict."""
    if isinstance(model, BaseModel):
        return model.model_dump()
    return dataclasses.asdict(model)


def _pydantic_override_dict(override_model: BaseModel) -> dict:
    """Return only explicitly-set fields from a pydantic override model."""
    return {
        k: v for k, v in override_model.model_dump().items() if k in override_model.model_fields_set
    }


def _merge_agent_session_config(
    base_config: AgentSessionConfig,
    override: AgentSessionSettings | None,
) -> AgentSessionConfig:
    """合并仓库级顶层 ``[agent_session]`` 段。

    预览子表要单独处理：``_merge_optional_model`` 会把 pydantic 的
    ``AgentSessionPreviewSettings`` 整对象塞进期待 ``PreviewProfile`` 的字段里，
    于是 ``argv`` 停在 list、类型也错位。这里按字段逐个覆盖，仓库层只改它显式声明
    过的键（全局层的 preview 仍然生效）。

    Args:
        base_config: 全局层已构建的会话配置。
        override: 仓库层 ``.kedacode.toml`` 顶层 ``[agent_session]`` 声明；
            ``None`` 时原样返回全局层。

    Returns:
        合并后的 :class:`AgentSessionConfig`。
    """
    if override is None:
        return base_config
    merged_data = _model_to_dict(base_config)
    for field_name, field_value in _pydantic_override_dict(override).items():
        if field_name != "preview":
            merged_data[field_name] = field_value
    preview_override = override.preview
    if preview_override is not None:
        merged_preview = _model_to_dict(base_config.preview)
        for preview_field, preview_value in _pydantic_override_dict(preview_override).items():
            merged_preview[preview_field] = (
                tuple(preview_value) if preview_field == "argv" else preview_value
            )
        merged_data["preview"] = PreviewProfile(**merged_preview)
    return AgentSessionConfig(**merged_data)


def _merge_optional_model(base_model, override_model):
    """Merge a pydantic override model into a base model, returning a new base instance."""
    if override_model is None:
        return base_model
    merged_data = {
        **_model_to_dict(base_model),
        **_pydantic_override_dict(override_model),
    }
    return type(base_model)(**merged_data)


def _merge_daemon_config(
    base_config: DaemonConfig,
    override: AgentRunnerDaemonSettings | None,
) -> DaemonConfig:
    """合并仓库级 daemon 对账开关，只取 :class:`DaemonConfig` 实际消费的键。

    ``[agent_runner.daemon]`` 里还有轮询间隔等键，它们由 CLI 边界按全局设置解析
    （daemon 一次服务多仓，间隔无法按仓取值），因此这里不能整段搬运，否则配置视图
    会出现无人消费的字段。
    """
    if override is None:
        return base_config
    merged = _model_to_dict(base_config)
    for key, value in _pydantic_override_dict(override).items():
        if key in merged:
            merged[key] = value
    return DaemonConfig(**merged)


def _merge_label_config(
    base_config: LabelConfig,
    override: AgentRunnerLabelSettings | None,
    *,
    agent_registry: dict[str, AgentSpec],
) -> LabelConfig:
    """Merge repository-specific label overrides into a base ``LabelConfig``.

    agent 路由标签的覆盖键集合来自 agent 注册表（不再写死三个 agent 名）；
    注册表派生的 ``agent_labels`` 顺序即 ``choose_agent`` 的匹配顺序。
    """
    if override is None:
        return base_config
    override_data = _pydantic_override_dict(override)
    # 以全局派生结果为基础（保留全局层的旧 labels 键覆盖与注册顺序），
    # 为仓库级新注册的 agent 补上 spec.label，再应用仓库级旧键覆盖。
    agent_labels = dict(base_config.agent_labels)
    for agent_key, agent_spec in agent_registry.items():
        agent_labels.setdefault(agent_key, agent_spec.label)
    for agent_key in agent_registry:
        if agent_key in override_data and override_data[agent_key] is not None:
            agent_labels[agent_key] = override_data[agent_key]
    return LabelConfig(
        ready=override_data.get("ready", base_config.ready),
        running=override_data.get("running", base_config.running),
        supervising=override_data.get("supervising", base_config.supervising),
        review=override_data.get("review", base_config.review),
        human_review=override_data.get("human_review", base_config.human_review),
        failed=override_data.get("failed", base_config.failed),
        blocked=override_data.get("blocked", base_config.blocked),
        waiting=override_data.get("waiting", base_config.waiting),
        validation_pending=override_data.get("validation_pending", base_config.validation_pending),
        validation_passed=override_data.get("validation_passed", base_config.validation_passed),
        verifier_passed=override_data.get("verifier_passed", base_config.verifier_passed),
        rework_prd=override_data.get("rework_prd", base_config.rework_prd),
        deliberate=override_data.get("deliberate", base_config.deliberate),
        direct_pr=override_data.get("direct_pr", base_config.direct_pr),
        auto_merge=override_data.get("auto_merge", base_config.auto_merge),
        prd_auto_merge=override_data.get("prd_auto_merge", base_config.prd_auto_merge),
        agent_labels=agent_labels,
    )


def _merge_agents(
    base_agents: dict[str, AgentSpec],
    override: dict[str, AgentRunnerAgentSettings] | None,
) -> dict[str, AgentSpec]:
    """Merge repository-level ``[agent_runner.agents.*]`` overrides.

    仓库级声明对全局注册表做逐字段覆盖；覆盖既有 agent 保持其注册顺序，
    仓库级新 agent 追加在末尾。
    """
    if not override:
        return base_agents
    return build_agent_registry_from_settings(override, base_registry=base_agents)


def _merge_prompt_config(
    base_config: PromptConfig, override: AgentRunnerPromptSettings | None
) -> PromptConfig:
    """Merge repository-specific prompt overrides into a base ``PromptConfig``."""
    if override is None:
        return base_config
    override_data = _pydantic_override_dict(override)
    phases = dict(base_config.phases)
    if "phases" in override_data:
        phases.update(override_data["phases"])
    return PromptConfig(
        default_phase=override_data.get("default_phase", base_config.default_phase),
        phases=phases,
    )


def _drop_empty_template_overrides(
    override_data: dict[str, object],
) -> dict[str, object]:
    """Drop empty string template/prompt overrides so base config defaults survive.

    ``.kedacode.toml`` often materializes ``title_template = ""``, ``body_template = ""``
    and ``prompt = ""`` as placeholders. Without this filter, those empty strings
    would wipe out meaningful defaults from ``config.toml``.
    """
    filtered = dict(override_data)
    for key in ("title_template", "body_template", "prompt"):
        if filtered.get(key) == "":
            del filtered[key]
    return filtered


def _merge_generated_content_target_config(
    base_config: GeneratedContentTargetConfig,
    override: AgentRunnerGeneratedContentTargetSettings | None,
) -> GeneratedContentTargetConfig:
    """Merge repository-specific generated-content target overrides."""
    if override is None:
        return base_config
    override_data = _drop_empty_template_overrides(_pydantic_override_dict(override))
    return GeneratedContentTargetConfig(
        enabled=override_data.get("enabled", base_config.enabled),
        mode=override_data.get("mode", base_config.mode),
        output=override_data.get("output", base_config.output),
        title_template=override_data.get("title_template", base_config.title_template),
        body_template=override_data.get("body_template", base_config.body_template),
        agent=override_data.get("agent", base_config.agent),
        timeout_seconds=override_data.get("timeout_seconds", base_config.timeout_seconds),
        prompt=override_data.get("prompt", base_config.prompt),
        include_commit_log=override_data.get("include_commit_log", base_config.include_commit_log),
        include_diff_stat=override_data.get("include_diff_stat", base_config.include_diff_stat),
    )


def _merge_generated_content_config(
    base_config: GeneratedContentConfig,
    override: AgentRunnerGeneratedContentSettings | None,
) -> GeneratedContentConfig:
    """Merge repository-specific generated-content overrides."""
    if override is None:
        return base_config
    override_data = _pydantic_override_dict(override)
    return GeneratedContentConfig(
        enabled=override_data.get("enabled", base_config.enabled),
        fallback=override_data.get("fallback", base_config.fallback),
        max_input_chars=override_data.get("max_input_chars", base_config.max_input_chars),
        default_agent=override_data.get("default_agent", base_config.default_agent),
        issue_from_prd=_merge_generated_content_target_config(
            base_config.issue_from_prd,
            override.issue_from_prd if "issue_from_prd" in override_data else None,
        ),
        issue_from_prompt=_merge_generated_content_target_config(
            base_config.issue_from_prompt,
            override.issue_from_prompt if "issue_from_prompt" in override_data else None,
        ),
        draft_pr=_merge_generated_content_target_config(
            base_config.draft_pr,
            override.draft_pr if "draft_pr" in override_data else None,
        ),
        prd_from_issue=_merge_generated_content_target_config(
            base_config.prd_from_issue,
            override.prd_from_issue if "prd_from_issue" in override_data else None,
        ),
    )


def _merge_deliberation_config(
    base_config: DeliberationConfig,
    override: AgentRunnerDeliberationSettings | None,
) -> DeliberationConfig:
    """Merge repository-specific deliberation overrides into a base config."""
    if override is None:
        return base_config
    override_data = _pydantic_override_dict(override)
    profiles = {profile.profile_id: profile for profile in base_config.profiles}
    if "profiles" in override_data:
        profiles.update(
            {
                profile_id: DeliberationAgentProfile(
                    profile_id=profile_id,
                    agent=profile.agent,
                    role=profile.role,
                    behavior_prompt=profile.behavior_prompt,
                )
                for profile_id, profile in override.profiles.items()
            }
        )
    return DeliberationConfig(
        default_rounds=override_data.get("default_rounds", base_config.default_rounds),
        default_synthesizer=override_data.get(
            "default_synthesizer", base_config.default_synthesizer
        ),
        default_output_dir=override_data.get("default_output_dir", base_config.default_output_dir),
        continue_on_agent_error=override_data.get(
            "continue_on_agent_error", base_config.continue_on_agent_error
        ),
        agent_failure_timeout_seconds=override_data.get(
            "agent_failure_timeout_seconds", base_config.agent_failure_timeout_seconds
        ),
        stale_rounds_before_hint=override_data.get(
            "stale_rounds_before_hint", base_config.stale_rounds_before_hint
        ),
        profiles=tuple(profiles.values()),
    )


def _merge_lifecycle_agents_config(
    base_config: LifecycleAgentsConfig,
    override: AgentRunnerLifecycleAgentsSettings | None,
) -> LifecycleAgentsConfig:
    """合并仓库级 ``[agent_runner.lifecycle_agents]`` 声明。

    全局层声明原样保留，仓库层只收录显式声明过的键；解析时仓库层同键赢过
    全局层（由 :meth:`LifecycleAgentsConfig.declared_value` 保证）。
    """
    if override is None:
        return base_config
    repository_layer = {
        lifecycle_key: getattr(override, lifecycle_key)
        for lifecycle_key in LIFECYCLE_AGENT_KEYS
        if getattr(override, lifecycle_key) is not None
    }
    return LifecycleAgentsConfig(
        global_layer=base_config.global_layer,
        repository_layer=repository_layer,
    )


def _merge_lifecycle_presets_config(
    base_config: LifecyclePresetsConfig,
    override: AgentRunnerLifecyclePresetsSettings | None,
) -> LifecyclePresetsConfig:
    """合并仓库级 ``[agent_runner.lifecycle_presets]`` 绑定。

    全局层绑定原样保留，仓库层只收录显式声明过的键；解析时仓库层同键赢过
    全局层（由 ``declared_value`` 保证，与矩阵绑定同一套两层语义）。
    """
    if override is None:
        return base_config
    repository_layer = {
        lifecycle_key: getattr(override, lifecycle_key)
        for lifecycle_key in LIFECYCLE_AGENT_KEYS
        if getattr(override, lifecycle_key) is not None
    }
    return LifecyclePresetsConfig(
        global_layer=base_config.global_layer,
        repository_layer=repository_layer,
    )


def _merge_agent_presets(
    base_presets: dict[str, AgentModelPreset],
    override: dict[str, AgentRunnerPresetSettings] | None,
) -> dict[str, AgentModelPreset]:
    """合并仓库级 ``[agent_runner.presets.<name>]`` 声明。

    仓库层同键整体替换全局层预设（预设是一个原子声明，不做字段级混合），
    仓库层新预设追加在末尾。
    """
    if not override:
        return base_presets
    merged_presets = dict(base_presets)
    for preset_name, preset_setting in override.items():
        merged_presets[preset_name] = AgentModelPreset(
            agent=preset_setting.agent,
            model=preset_setting.model,
            reasoning_effort=preset_setting.reasoning_effort,
        )
    return merged_presets


def merge_repository_config(
    global_config: AppConfig,
    repo_settings: AgentRunnerRepositorySettings,
    *,
    repo_key: str | None = None,
    skip_identity: bool = False,
) -> AppConfig:
    """Merge repository-specific overrides into a global ``AppConfig``.

    Args:
        global_config: The global application configuration.
        repo_settings: Repository-specific override settings.
        repo_key: Optional explicit key for the ``repositories`` dict
            view. Defaults to ``repo_settings.id`` (if set) or the
            resolved path; the caller is expected to pass the registry
            key (``settings.repositories[<key>]``) for registry paths
            so that ``_repo_label_for`` can look up the identity via
            ``context.repo_id``.
        skip_identity: When ``True`` the caller's identity view is left
            untouched. Used for local ``.kedacode.toml`` overrides whose
            ``github_repo`` should not clobber the registry value.

    Returns:
        A new ``AppConfig`` with per-repository overrides applied.
    """
    agents = _merge_agents(global_config.agents, repo_settings.agents)
    labels = _merge_label_config(global_config.labels, repo_settings.labels, agent_registry=agents)
    default_workflow_id = (
        repo_settings.workflow.default
        if repo_settings.workflow is not None
        else global_config.default_workflow_id
    )
    git = _merge_optional_model(global_config.git, repo_settings.git)
    worktree = _merge_optional_model(global_config.worktree, repo_settings.worktree)
    runner = _merge_optional_model(global_config.runner, repo_settings.runner)
    memory = _merge_optional_model(global_config.memory, repo_settings.memory)
    safety = _merge_optional_model(global_config.safety, repo_settings.safety)
    autopilot = _merge_optional_model(global_config.autopilot, repo_settings.autopilot)
    backlog = _merge_optional_model(global_config.backlog, repo_settings.backlog)
    validation = _merge_optional_model(global_config.validation, repo_settings.validation)
    prompts = _merge_prompt_config(global_config.prompts, repo_settings.prompts)
    pre_pr_review = _merge_optional_model(global_config.pre_pr_review, repo_settings.pre_pr_review)
    post_pr_supervisor = _merge_optional_model(
        global_config.post_pr_supervisor, repo_settings.post_pr_supervisor
    )
    generated_content = _merge_generated_content_config(
        global_config.generated_content, repo_settings.generated_content
    )
    interactive_decision = _merge_optional_model(
        global_config.interactive_decision, repo_settings.interactive_decision
    )
    deliberation = _merge_deliberation_config(
        global_config.deliberation, repo_settings.deliberation
    )
    repl = _merge_optional_model(global_config.repl, repo_settings.repl)
    agent_session = _merge_agent_session_config(global_config.agent_session, repo_settings.session)
    stall_supervisor = _merge_optional_model(
        global_config.stall_supervisor, repo_settings.stall_supervisor
    )
    daemon = _merge_daemon_config(global_config.daemon, repo_settings.daemon)
    lifecycle_agents = _merge_lifecycle_agents_config(
        global_config.lifecycle_agents, repo_settings.lifecycle_agents
    )
    agent_presets = _merge_agent_presets(global_config.agent_presets, repo_settings.presets)
    lifecycle_presets = _merge_lifecycle_presets_config(
        global_config.lifecycle_presets, repo_settings.lifecycle_presets
    )
    # 内容生成阶段的有效默认 agent 由合并后的矩阵派生（仓库层赢全局层）。
    generated_content = dataclasses.replace(
        generated_content,
        lifecycle_default_agent=concrete_declared_agent(lifecycle_agents, "content_generation"),
    )
    repositories = (
        global_config.repositories
        if skip_identity
        else _merge_repositories_dict_minimal(
            global_config.repositories, repo_settings, key_override=repo_key
        )
    )
    return AppConfig(
        agents=agents,
        labels=labels,
        default_workflow_id=default_workflow_id,
        git=git,
        worktree=worktree,
        runner=runner,
        memory=memory,
        safety=safety,
        autopilot=autopilot,
        prd_publish_strategy=(
            repo_settings.prd.publish_strategy
            if repo_settings.prd
            else global_config.prd_publish_strategy
        ),
        backlog=backlog,
        validation=validation,
        prompts=prompts,
        pre_pr_review=pre_pr_review,
        post_pr_supervisor=post_pr_supervisor,
        generated_content=generated_content,
        interactive_decision=interactive_decision,
        repl=repl,
        agent_session=agent_session,
        stall_supervisor=stall_supervisor,
        daemon=daemon,
        deliberation=deliberation,
        lifecycle_agents=lifecycle_agents,
        agent_presets=agent_presets,
        lifecycle_presets=lifecycle_presets,
        repositories=repositories,
    )


def _merge_repositories_dict_minimal(
    base: dict[str, RepositoryIdentity],
    repo_settings: AgentRunnerRepositorySettings,
    *,
    key_override: str | None = None,
) -> dict[str, RepositoryIdentity]:
    """Identity-only variant of ``_merge_repositories_dict`` used by the merge step.

    Kept here so :func:`merge_repository_config` does not depend on
    :mod:`backend.engines.agent_runner.factory_repository_resolver`'s
    identity-key resolution; the heavier registry matching lives there.
    """
    if key_override is not None:
        key = key_override
    elif repo_settings.id:
        key = repo_settings.id
    else:
        key = str(Path(repo_settings.path).resolve())
    identity = RepositoryIdentity(
        id=repo_settings.id,
        path=str(repo_settings.path),
        display_name=repo_settings.display_name,
        github_repo=repo_settings.github_repo,
    )
    merged = dict(base)
    merged[key] = identity
    return merged


__all__ = ["merge_repository_config"]
