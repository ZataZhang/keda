"""仓库级与本地 Agent Runner 配置覆盖模型及加载器。"""

import logging
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from backend.core.shared.models import product_identity
from backend.core.shared.models.repository_paths import resolve_git_pointer_directory
from backend.core.shared.models.repository_platform import (
    DEFAULT_REPOSITORY_PLATFORM,
    validate_repository_platform,
)
from backend.infrastructure.config.agent_runner_settings_models import (
    AgentRunnerAgentSettings,
    AgentRunnerAutopilotSettings,
    AgentRunnerBacklogSettings,
    AgentRunnerPrdSettings,
    AgentRunnerDaemonSettings,
    AgentRunnerDeliberationSettings,
    AgentRunnerGitSettings,
    AgentRunnerInteractiveDecisionSettings,
    AgentRunnerLabelSettings,
    AgentRunnerLifecycleAgentsSettings,
    AgentRunnerLifecyclePresetsSettings,
    AgentRunnerMemorySettings,
    AgentRunnerPostPrSupervisorSettings,
    AgentRunnerPrePrReviewSettings,
    AgentRunnerPresetSettings,
    AgentRunnerPromptSettings,
    AgentRunnerReplSettings,
    AgentRunnerRunnerSettings,
    AgentRunnerSafetySettings,
    AgentRunnerStallSupervisorSettings,
    AgentRunnerValidationSettings,
    AgentRunnerWorktreeSettings,
    AgentSessionSettings,
)
from backend.infrastructure.config.agent_runner_generated_content_settings import (
    AgentRunnerGeneratedContentSettings,
    GENERATED_CONTENT_TARGET_NAMES,
)

logger = logging.getLogger("backend.infrastructure.config.agent_runner_settings")


def _validate_github_repo_format(value: str | None) -> str | None:
    """校验可选 GitHub 仓库标识必须是 ``owner/name``。"""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Invalid github_repo: must be a non-empty 'owner/name' string or null.")
    if "/" not in value or value.startswith("/") or value.endswith("/"):
        raise ValueError(f"Invalid github_repo {value!r}; expected 'owner/name' format.")
    owner_part, _, name_part = value.partition("/")
    if not owner_part or not name_part or "/" in name_part:
        raise ValueError(f"Invalid github_repo {value!r}; expected 'owner/name' format.")
    return value


class AgentRunnerRepositoryMetadataSettings(BaseModel):
    """从仓库本地 KedaCode 配置读取的仓库身份信息。"""

    id: str | None = None
    enabled: bool = True
    display_name: str | None = None
    # Optional ``owner/name`` string passed to ``gh pr list --repo`` so the
    # PR column on ``kc issue list`` is populated. Omitting it is allowed
    # — the PR column then stays empty with a one-shot stderr warning.
    github_repo: str | None = None
    platform: str = DEFAULT_REPOSITORY_PLATFORM

    @field_validator("platform", mode="before")
    @classmethod
    def _validate_platform(cls, value: object) -> str:
        """严格校验仓库身份段中的平台名称。"""
        return validate_repository_platform(value)

    @field_validator("github_repo")
    @classmethod
    def _validate_github_repo_format(cls, value: str | None) -> str | None:
        """Reject malformed ``github_repo`` values at config load time.

        Format: ``owner/name`` with non-empty owner / name and no leading
        or trailing slash. ``None`` and empty string are accepted (the
        field is optional).
        """
        return _validate_github_repo_format(value)


class AgentRunnerWorkflowSettings(BaseModel):
    """仓库本地工作流默认项。"""

    default: str | None = None

    @field_validator("default")
    @classmethod
    def _validate_default(cls, value: str | None) -> str | None:
        """拒绝空白默认项，避免与未配置语义混淆。"""
        if value is not None and not value.strip():
            raise ValueError("workflow.default 不能是空字符串；删除该键以恢复原流程。")
        return value


class _AgentRunnerRepositoryOverrideSettings(BaseModel):
    """Optional Agent Runner overrides shared by registry and local config."""

    labels: AgentRunnerLabelSettings | None = None
    workflow: AgentRunnerWorkflowSettings | None = None
    git: AgentRunnerGitSettings | None = None
    worktree: AgentRunnerWorktreeSettings | None = None
    runner: AgentRunnerRunnerSettings | None = None
    memory: AgentRunnerMemorySettings | None = None
    safety: AgentRunnerSafetySettings | None = None
    autopilot: AgentRunnerAutopilotSettings | None = None
    prd: AgentRunnerPrdSettings | None = None
    backlog: AgentRunnerBacklogSettings | None = None
    validation: AgentRunnerValidationSettings | None = None
    prompts: AgentRunnerPromptSettings | None = None
    pre_pr_review: AgentRunnerPrePrReviewSettings | None = None
    post_pr_supervisor: AgentRunnerPostPrSupervisorSettings | None = None
    daemon: AgentRunnerDaemonSettings | None = None
    generated_content: AgentRunnerGeneratedContentSettings | None = None
    interactive_decision: AgentRunnerInteractiveDecisionSettings | None = None
    deliberation: AgentRunnerDeliberationSettings | None = None
    repl: AgentRunnerReplSettings | None = None
    # 仓库级 ``[agent_runner.stall_supervisor]`` 覆盖（在全局段之内，故随本模型）。
    # ``[agent_session]`` 不在此列：它在仓库配置文件里同样是**顶层**段，由
    # :class:`AgentRunnerRepositorySettings.session` 承载，见
    # :func:`load_agent_runner_local_settings`。
    stall_supervisor: AgentRunnerStallSupervisorSettings | None = None
    lifecycle_agents: AgentRunnerLifecycleAgentsSettings | None = None
    presets: dict[str, AgentRunnerPresetSettings] = Field(default_factory=dict)
    lifecycle_presets: AgentRunnerLifecyclePresetsSettings | None = None
    agents: dict[str, AgentRunnerAgentSettings] = Field(default_factory=dict)


class AgentRunnerRepositorySettings(_AgentRunnerRepositoryOverrideSettings):
    """单个目标仓库的 Agent Runner 配置覆盖。"""

    path: str
    id: str | None = None
    enabled: bool = True
    display_name: str | None = None
    # 仓库配置文件里的**顶层** ``[agent_session]`` 段（与全局 config.toml 同名同形）。
    # 刻意不放进共享的 override 模型：那样 ``[agent_runner.session]`` 会被静默接受，
    # 同一个能力出现两种写法。
    session: AgentSessionSettings | None = None
    # Optional ``owner/name`` string passed to ``gh pr list --repo``.
    # Mirrors the same field on ``AgentRunnerRepositoryMetadataSettings``;
    # the local-config loader propagates the value at merge time. See
    # the field validator on the metadata class for the format contract.
    github_repo: str | None = None
    platform: str = DEFAULT_REPOSITORY_PLATFORM

    @field_validator("platform", mode="before")
    @classmethod
    def _validate_platform(cls, value: object) -> str:
        """严格校验仓库设置中的平台名称。"""
        return validate_repository_platform(value)

    @field_validator("github_repo")
    @classmethod
    def _validate_github_repo_format(cls, value: str | None) -> str | None:
        """Mirror the metadata-level validation for registry entries."""
        return _validate_github_repo_format(value)


class AgentRunnerLocalSettings(_AgentRunnerRepositoryOverrideSettings):
    """Repository-local Agent Runner settings loaded from ``.kedacode.toml``."""

    repository: AgentRunnerRepositoryMetadataSettings = Field(
        default_factory=AgentRunnerRepositoryMetadataSettings
    )


# 已经提示过的 (配置路径, target 名)：daemon 每轮轮询都会重新加载仓库本地配置，
# 同一份配置在一个进程里只提示一次，避免刷屏。
_WARNED_TEMPLATE_PINS: set[tuple[str, tuple[str, ...]]] = set()


def _warn_deprecated_template_mode_pins(
    agent_runner_section: dict[str, Any], local_config_path: Path
) -> None:
    """对显式钉成 ``mode = "template"`` 的 generated_content target 记弃用警告。

    ``template`` 模式已废弃：agent 是默认值，模板渲染只保留为失败兜底。旧版
    ``kc init`` 把当时的默认值 ``template`` 落盘成了显式配置，这类钉值会一直盖过
    新的默认值，所以在加载时指出来，并提示用 ``kc config migrate`` 清理。
    有意使用模板渲染的仓库（自定义了模板）配置仍被接受，只是同样会收到弃用提示。
    """
    generated_content_section = agent_runner_section.get("generated_content")
    if not isinstance(generated_content_section, dict):
        return
    pinned_target_names = tuple(
        target_name
        for target_name in GENERATED_CONTENT_TARGET_NAMES
        if isinstance(generated_content_section.get(target_name), dict)
        and generated_content_section[target_name].get("mode") == "template"
    )
    warning_key = (str(local_config_path), pinned_target_names)
    if not pinned_target_names or warning_key in _WARNED_TEMPLATE_PINS:
        return
    _WARNED_TEMPLATE_PINS.add(warning_key)
    logger.warning(
        '%s pins generated_content.<target>.mode = "template" for: %s. '
        "template mode is deprecated: agent is the default and template rendering stays "
        "only as the failure fallback. If the pin is a leftover of an older `kc init`, "
        "run `kc config migrate` in this repository to drop it.",
        local_config_path,
        ", ".join(pinned_target_names),
    )


# 已经提示过的个人覆盖文件路径：daemon 每轮都会重新加载，同一路径只提示一次。
_ANNOUNCED_LOCAL_OVERRIDES: set[str] = set()


def _read_repository_toml(config_path: Path) -> dict[str, Any]:
    """读取并解析一个仓库级 TOML 配置文件。"""
    try:
        with open(config_path, "rb") as config_file:
            return tomllib.load(config_file)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Invalid KedaCode local config at {config_path}: {exc}") from exc


def _reject_machine_only_settings(
    repository_toml_data: dict[str, Any],
    config_path: Path,
) -> None:
    """禁止仓库和个人覆盖文件指定本机凭据来源或会话读取规则。"""
    agent_runner_section = repository_toml_data.get("agent_runner")
    if isinstance(agent_runner_section, dict) and "usage_rules" in agent_runner_section:
        raise ValueError("[agent_runner.usage_rules] is machine-only; use kc agent usage set")
    if isinstance(agent_runner_section, dict) and "gitea_instances" in agent_runner_section:
        raise ValueError(
            f"Invalid KedaCode local config at {config_path}: "
            "[agent_runner.gitea_instances] is machine-only; register it in the local "
            "KedaCode config.toml instead."
        )


def _main_checkout_root(repo_root_path: Path) -> Path | None:
    """linked worktree 内返回主检出根目录；主检出或无法判断时返回 ``None``。

    只读 ``.git`` 指针文件与 ``commondir``，不起 git 子进程：daemon 每轮轮询都会
    重新加载配置，这里需要足够便宜。
    """
    git_pointer_path = repo_root_path / ".git"
    if not git_pointer_path.is_file():
        return None
    worktree_git_dir = resolve_git_pointer_directory(git_pointer_path, prefix="gitdir:")
    if worktree_git_dir is None:
        return None
    commondir_path = worktree_git_dir / "commondir"
    if not commondir_path.is_file():
        return None
    common_git_dir = resolve_git_pointer_directory(commondir_path)
    if common_git_dir is None or common_git_dir.name != ".git":
        return None
    return common_git_dir.parent


def _find_local_override_path(repo_root_path: Path) -> Path | None:
    """定位个人覆盖文件：先找当前检出，再回落到主检出。

    个人覆盖不进版本库，因此 ``kc`` 创建的 worktree 里不会有副本；回落到主检出
    让 worktree 内的运行与主检出看到同一份个人配置，而不必复制文件。
    """
    candidate_roots = [repo_root_path]
    main_checkout_root = _main_checkout_root(repo_root_path)
    if main_checkout_root is not None:
        candidate_roots.append(main_checkout_root)
    for candidate_root in candidate_roots:
        override_path = candidate_root / product_identity.REPOSITORY_LOCAL_OVERRIDE_FILENAME
        if override_path.is_file():
            return override_path
    return None


def _deep_merge_toml_tables(
    base_table: dict[str, Any], override_table: dict[str, Any]
) -> dict[str, Any]:
    """表按键递归合并，标量与数组整体替换（与 ``.env.local`` 的直觉一致）。"""
    merged_table = dict(base_table)
    for key, override_value in override_table.items():
        base_value = merged_table.get(key)
        if isinstance(base_value, dict) and isinstance(override_value, dict):
            merged_table[key] = _deep_merge_toml_tables(base_value, override_value)
        else:
            merged_table[key] = override_value
    return merged_table


def _apply_local_override(
    repository_toml_data: dict[str, Any], repo_root_path: Path
) -> dict[str, Any]:
    """把 ``.kedacode.local.toml`` 叠加到仓库配置上；没有覆盖文件时原样返回。"""
    override_path = _find_local_override_path(repo_root_path)
    if override_path is None:
        return repository_toml_data
    override_toml_data = _read_repository_toml(override_path)
    _reject_machine_only_settings(override_toml_data, override_path)
    override_agent_runner_section = override_toml_data.get("agent_runner", {})
    if not isinstance(override_agent_runner_section, dict):
        raise ValueError(
            f"Invalid KedaCode local config at {override_path}: [agent_runner] must be a table."
        )
    # 仓库身份（id / github_repo 等）决定 Issue 与 registry 的归属，个人覆盖不得改写。
    if "repository" in override_agent_runner_section:
        raise ValueError(
            f"Invalid KedaCode local config at {override_path}: "
            "[agent_runner.repository] identity cannot be overridden locally; "
            f"edit {product_identity.REPOSITORY_CONFIG_FILENAME} instead."
        )
    if str(override_path) not in _ANNOUNCED_LOCAL_OVERRIDES:
        _ANNOUNCED_LOCAL_OVERRIDES.add(str(override_path))
        logger.info("Applying personal KedaCode overrides from %s", override_path)
    return _deep_merge_toml_tables(repository_toml_data, override_toml_data)


def load_local_override_lifecycle_preset_stages(repo_root_path: Path) -> frozenset[str]:
    """返回个人覆盖 ``.kedacode.local.toml`` 里声明了预设绑定的阶段键。

    仓库视角的设置页只能写 ``.kedacode.toml``；这些阶段的生效绑定来自个人覆盖，
    页面需要据此标注来源，而不是让用户对一个写不到的层"解绑"。

    Args:
        repo_root_path: 目标 Git 仓库根目录。

    Returns:
        ``[agent_runner.lifecycle_presets]`` 中声明的阶段键；无覆盖文件或无该表时为空集。

    Raises:
        ValueError: 覆盖文件不是合法 TOML。
    """
    override_path = _find_local_override_path(repo_root_path.resolve())
    if override_path is None:
        return frozenset()
    agent_runner_section = _read_repository_toml(override_path).get("agent_runner")
    if not isinstance(agent_runner_section, dict):
        return frozenset()
    lifecycle_presets_table = agent_runner_section.get("lifecycle_presets")
    if not isinstance(lifecycle_presets_table, dict):
        return frozenset()
    return frozenset(lifecycle_presets_table)


def load_agent_runner_local_settings(
    repo_root_path: Path,
) -> AgentRunnerRepositorySettings | None:
    """Load repository-local KedaCode settings from the repository config file.

    读取 ``.kedacode.toml``，并叠加个人覆盖 ``.kedacode.local.toml``（若存在；
    linked worktree 内回落到主检出的同名文件）。覆盖文件不得改写
    ``[agent_runner.repository]`` 身份段。

    Args:
        repo_root_path: Target Git repository root path.

    Returns:
        Repository settings if the local config exists; otherwise ``None``.

    Raises:
        ValueError: If the local config exists but is invalid.
    """
    resolved_repo_path = repo_root_path.resolve()
    local_config_path = product_identity.effective_repository_config_path(resolved_repo_path)
    if not local_config_path.is_file():
        return None

    repository_toml_data = _read_repository_toml(local_config_path)
    _reject_machine_only_settings(repository_toml_data, local_config_path)
    local_toml_data = _apply_local_override(repository_toml_data, resolved_repo_path)

    agent_runner_section = local_toml_data.get("agent_runner")
    if not isinstance(agent_runner_section, dict):
        raise ValueError(
            f"Invalid KedaCode local config at {local_config_path}: "
            "missing [agent_runner] section."
        )

    try:
        local_settings = AgentRunnerLocalSettings(**agent_runner_section)
    except ValidationError as exc:
        raise ValueError(f"Invalid KedaCode local config at {local_config_path}: {exc}") from exc

    _warn_deprecated_template_mode_pins(agent_runner_section, local_config_path)

    repository_metadata = local_settings.repository
    session_section = local_toml_data.get("agent_session")
    if session_section is not None and not isinstance(session_section, dict):
        raise ValueError(
            f"Invalid KedaCode local config at {local_config_path}: "
            "[agent_session] must be a table."
        )
    try:
        local_session_settings = (
            AgentSessionSettings(**session_section) if session_section is not None else None
        )
    except ValidationError as exc:
        raise ValueError(
            f"Invalid KedaCode local config at {local_config_path}: "
            f"invalid [agent_session] section: {exc}"
        ) from exc
    return AgentRunnerRepositorySettings(
        path=str(resolved_repo_path),
        id=repository_metadata.id,
        enabled=repository_metadata.enabled,
        display_name=repository_metadata.display_name,
        github_repo=repository_metadata.github_repo,
        platform=repository_metadata.platform,
        labels=local_settings.labels,
        workflow=local_settings.workflow,
        agents=local_settings.agents,
        git=local_settings.git,
        worktree=local_settings.worktree,
        memory=local_settings.memory,
        runner=local_settings.runner,
        safety=local_settings.safety,
        autopilot=local_settings.autopilot,
        prd=local_settings.prd,
        backlog=local_settings.backlog,
        validation=local_settings.validation,
        prompts=local_settings.prompts,
        pre_pr_review=local_settings.pre_pr_review,
        post_pr_supervisor=local_settings.post_pr_supervisor,
        daemon=local_settings.daemon,
        generated_content=local_settings.generated_content,
        interactive_decision=local_settings.interactive_decision,
        deliberation=local_settings.deliberation,
        repl=local_settings.repl,
        session=local_session_settings,
        stall_supervisor=local_settings.stall_supervisor,
        lifecycle_agents=local_settings.lifecycle_agents,
        presets=local_settings.presets,
        lifecycle_presets=local_settings.lifecycle_presets,
    )


__all__ = (
    "AgentRunnerRepositoryMetadataSettings",
    "AgentRunnerRepositorySettings",
    "AgentRunnerLocalSettings",
    "load_agent_runner_local_settings",
    "load_local_override_lifecycle_preset_stages",
)
