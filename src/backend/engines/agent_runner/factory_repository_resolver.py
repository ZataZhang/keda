"""Agent Runner repository resolution.

Holds :func:`resolve_repository_targets`,
:func:`resolve_repository_targets_with_diagnostics`,
:func:`collect_repository_own_presets`, and
:func:`find_repository_match_for_path` plus the supporting helpers used
by the consolidated multi-repo flows. These functions were originally
part of :mod:`backend.engines.agent_runner.factory`.
"""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

from backend.core.shared.models.repository_paths import resolve_main_checkout_root
from backend.core.shared.models.agent_model_preset import AgentModelPreset
from backend.core.shared.models.agent_runner import (
    AppConfig,
    MemoryConfig,
    RepositoryIdentity,
    RepositoryRunContext,
)
from backend.engines.agent_runner.factory_config_builder import (
    build_app_config_from_settings,
)
from backend.engines.agent_runner.factory_config_merge import merge_repository_config
from backend.engines.agent_runner.repository_local import detect_git_repository_root
from backend.core.shared.models import product_identity
from backend.infrastructure.config.settings import (
    AgentRunnerRepositorySettings,
    AgentRunnerSettings,
    load_agent_runner_local_settings,
)
from backend.infrastructure.logging.logger import logger


def _repository_identity_key(repo_settings: AgentRunnerRepositorySettings) -> str:
    """Choose the dict key for a repository under ``AppConfig.repositories``.

    The registry key (when present) takes precedence so that
    ``kc issue list --repo-id foo`` and ``--all-registered`` produce the
    same identity lookup; ad-hoc single-repo flows that only set ``path``
    fall back to the resolved path string.
    """
    if repo_settings.id:
        return repo_settings.id
    return str(Path(repo_settings.path).resolve())


def _merge_repositories_dict(
    base: dict[str, RepositoryIdentity],
    repo_settings: AgentRunnerRepositorySettings,
    *,
    key_override: str | None = None,
) -> dict[str, RepositoryIdentity]:
    """Merge a Pydantic repository entry into the ``repositories`` dict view.

    The base dict is left untouched; a new dict is returned with the
    identity for ``repo_settings`` (converted at the engines/ boundary
    so core/ never sees the Pydantic type) keyed by ``key_override``
    when supplied, otherwise by ``id`` when set, else by resolved path.

    ``key_override`` lets the caller force the registry key
    (e.g. ``"keda-main"``) so that ``_repo_label_for`` can look up
    the identity by ``context.repo_id``.
    """
    if key_override is not None:
        key = key_override
    else:
        key = _repository_identity_key(repo_settings)
    identity = RepositoryIdentity(
        id=repo_settings.id,
        path=str(repo_settings.path),
        display_name=repo_settings.display_name,
        github_repo=repo_settings.github_repo,
    )
    merged = dict(base)
    merged[key] = identity
    return merged


@dataclasses.dataclass(frozen=True)
class _RepositoryMatchResult:
    """Result of matching a local path against the registry."""

    matched_repo_id: str | None
    matched_entry: AgentRunnerRepositorySettings | None
    disabled_repo_id: str | None
    disabled_entry: AgentRunnerRepositorySettings | None
    enabled_candidates: tuple[tuple[str, AgentRunnerRepositorySettings], ...]

    @property
    def is_unique_enabled(self) -> bool:
        return self.matched_repo_id is not None

    @property
    def is_disabled(self) -> bool:
        return self.matched_repo_id is None and self.disabled_repo_id is not None

    @property
    def is_ambiguous(self) -> bool:
        return len(self.enabled_candidates) >= 2

    @property
    def is_no_match(self) -> bool:
        return self.matched_repo_id is None and self.disabled_repo_id is None


def find_repository_match_for_path(
    settings: AgentRunnerSettings,
    candidate_path: Path,
) -> _RepositoryMatchResult:
    """Match a local path against enabled registry entries.

    Args:
        settings: Agent runner settings.
        candidate_path: Path to match (typically the git root of cwd).

    Returns:
        Structured match result indicating unique enabled match, disabled match,
        multiple enabled matches, or no match.
    """
    resolved_candidate = candidate_path.expanduser().resolve()
    # 显式登记（包括禁用或冲突）优先，不能通过主仓回退绕过。
    registry_paths = {
        repo_id: Path(entry.path).expanduser().resolve()
        for repo_id, entry in settings.repositories.items()
    }
    if resolved_candidate not in registry_paths.values():
        try:
            owner_root = resolve_main_checkout_root(resolved_candidate, managed_only=True)
        except (OSError, ValueError, RuntimeError):
            owner_root = None
        if owner_root is not None:
            resolved_candidate = owner_root
    enabled_hits: list[tuple[str, AgentRunnerRepositorySettings]] = []
    disabled_hits: list[tuple[str, AgentRunnerRepositorySettings]] = []
    for repo_id, repo_settings in settings.repositories.items():
        if registry_paths[repo_id] != resolved_candidate:
            continue
        if repo_settings.enabled:
            enabled_hits.append((repo_id, repo_settings))
        else:
            disabled_hits.append((repo_id, repo_settings))
    if len(enabled_hits) == 1 and not disabled_hits:
        matched_repo_id, matched_entry = enabled_hits[0]
        return _RepositoryMatchResult(
            matched_repo_id=matched_repo_id,
            matched_entry=matched_entry,
            disabled_repo_id=None,
            disabled_entry=None,
            enabled_candidates=tuple(enabled_hits),
        )
    if not enabled_hits and len(disabled_hits) == 1:
        disabled_repo_id, disabled_entry = disabled_hits[0]
        return _RepositoryMatchResult(
            matched_repo_id=None,
            matched_entry=None,
            disabled_repo_id=disabled_repo_id,
            disabled_entry=disabled_entry,
            enabled_candidates=(),
        )
    return _RepositoryMatchResult(
        matched_repo_id=None,
        matched_entry=None,
        disabled_repo_id=None,
        disabled_entry=None,
        enabled_candidates=tuple(enabled_hits),
    )


def resolve_repository_targets(
    settings: AgentRunnerSettings,
    *,
    repo_id: str | None = None,
    repo_path_override: str | None = None,
    fallback_path: str = ".",
    all_repositories: bool = False,
) -> list[RepositoryRunContext]:
    """Resolve target repositories for consumer commands.

    Args:
        settings: Agent runner settings.
        repo_id: Optional configured repository ID selector.
        repo_path_override: Optional ad-hoc repository path selector.
        fallback_path: Path to use when no repositories are configured.
        all_repositories: Whether to select all enabled configured repositories.

    Returns:
        List of repository run contexts.

    Raises:
        ValueError: If both ``repo_id`` and ``repo_path_override`` are provided,
            or if selectors are invalid or disabled.
    """
    if repo_path_override is not None and repo_id is not None:
        raise ValueError("--repo and --repo-id are mutually exclusive.")
    if all_repositories and (repo_path_override is not None or repo_id is not None):
        raise ValueError("--all cannot be combined with --repo or --repo-id.")

    global_config = build_app_config_from_settings(settings)

    if repo_path_override is not None:
        repo_root_path = detect_git_repository_root(Path(repo_path_override))
        context = _build_repository_context_from_settings(
            global_config,
            _repository_settings_for_path(repo_root_path),
            fallback_repo_id="ad-hoc",
            prefer_settings_id=True,
        )
        return [_anchor_log_base_to_registered_path(settings, context)]

    if repo_id is not None:
        if repo_id not in settings.repositories:
            raise ValueError(f"Repository '{repo_id}' not found in config.")
        repo_settings = settings.repositories[repo_id]
        if not repo_settings.enabled:
            raise ValueError(f"Repository '{repo_id}' is disabled.")
        repo_root_path = detect_git_repository_root(Path(repo_settings.path))
        repository_settings = [repo_settings]
        local_settings = _load_enabled_repository_local_settings(repo_root_path)
        if local_settings is not None:
            repository_settings.append(local_settings)
        return [
            _build_merged_repository_context(
                global_config,
                tuple(repository_settings),
                fallback_repo_id=repo_id,
                prefer_settings_id=False,
                registry_key=repo_id,
            )
        ]

    if all_repositories:
        enabled_repos = {rid: rcfg for rid, rcfg in settings.repositories.items() if rcfg.enabled}
        if not enabled_repos:
            raise ValueError("--all was provided, but no enabled repositories exist.")
        contexts: list[RepositoryRunContext] = []
        for rid, repo_settings in enabled_repos.items():
            repo_root_path = detect_git_repository_root(Path(repo_settings.path))
            repository_settings = [repo_settings]
            local_settings = _load_enabled_repository_local_settings(repo_root_path)
            if local_settings is not None:
                repository_settings.append(local_settings)
            contexts.append(
                _build_merged_repository_context(
                    global_config,
                    tuple(repository_settings),
                    fallback_repo_id=rid,
                    prefer_settings_id=False,
                    registry_key=rid,
                )
            )
        return contexts

    repo_root_path = detect_git_repository_root(Path(fallback_path))
    context = _build_repository_context_from_settings(
        global_config,
        _repository_settings_for_path(repo_root_path),
        fallback_repo_id=repo_root_path.name,
        prefer_settings_id=True,
    )
    return [_anchor_log_base_to_registered_path(settings, context)]


@dataclasses.dataclass(frozen=True)
class RepositoryResolutionFailure:
    """A registry entry that could not be resolved into a run context."""

    repo_id: str
    display_name: str
    configured_path: str
    error: str


def resolve_repository_targets_with_diagnostics(
    settings: AgentRunnerSettings,
    *,
    fallback_path: str = ".",
) -> tuple[list[RepositoryRunContext], list[RepositoryResolutionFailure]]:
    """Resolve all enabled repositories, isolating per-repository failures.

    Unlike :func:`resolve_repository_targets`, a registry entry whose path no
    longer exists (or whose local config is invalid) does not abort the whole
    resolution. This keeps read-only surfaces such as the monitoring console
    available when a single configured repository drifts.

    Args:
        settings: Agent runner settings.
        fallback_path: Path used when no repositories are configured.

    Returns:
        Tuple of (resolved contexts, per-repository resolution failures).
    """
    global_config = build_app_config_from_settings(settings)
    enabled_repos = {rid: rcfg for rid, rcfg in settings.repositories.items() if rcfg.enabled}
    if not enabled_repos:
        return (
            resolve_repository_targets(settings, fallback_path=fallback_path),
            [],
        )

    contexts: list[RepositoryRunContext] = []
    failures: list[RepositoryResolutionFailure] = []
    for rid, repo_settings in enabled_repos.items():
        try:
            repo_root_path = detect_git_repository_root(Path(repo_settings.path))
            repository_settings = [repo_settings]
            local_settings = _load_enabled_repository_local_settings(repo_root_path)
            if local_settings is not None:
                repository_settings.append(local_settings)
            contexts.append(
                _build_merged_repository_context(
                    global_config,
                    tuple(repository_settings),
                    fallback_repo_id=rid,
                    prefer_settings_id=False,
                    registry_key=rid,
                )
            )
        except Exception as exc:  # noqa: BLE001 - isolate broken registry entries.
            logger.warning(
                "Skipping unresolvable repository '%s' (%s): %s",
                rid,
                repo_settings.path,
                exc,
            )
            failures.append(
                RepositoryResolutionFailure(
                    repo_id=rid,
                    display_name=repo_settings.display_name or rid,
                    configured_path=str(repo_settings.path),
                    error=str(exc),
                )
            )
    return contexts, failures


def collect_repository_own_presets(
    settings: AgentRunnerSettings,
) -> dict[str, dict[str, AgentModelPreset]]:
    """Return the named presets each enabled repository declares **on its own**.

    Reads ``[agent_runner.presets.<name>]`` from every repository-local config
    file, independent of the global presets. Deleting a global preset needs this
    to tell apart a repository that merely inherits the global preset (the
    binding dangles once the global entry is gone) from a repository that keeps
    its own copy of the same name (the copy still resolves, so the delete is
    safe).

    Failure isolation matches
    :func:`resolve_repository_targets_with_diagnostics`: repositories whose git
    root cannot be detected or whose local config fails to load are skipped with
    a warning instead of aborting the scan. Repositories without a local config
    are absent from the result, so callers can fall back to the merged view.

    Args:
        settings: Agent runner settings (its ``repositories`` registry is scanned).

    Returns:
        Mapping of registry ``repo_id`` to that repository's own preset map
        (preset name -> :class:`AgentModelPreset` triple).
    """
    own_presets_by_repo: dict[str, dict[str, AgentModelPreset]] = {}
    for repo_id, repo_settings in settings.repositories.items():
        if not repo_settings.enabled:
            continue
        try:
            repo_root_path = detect_git_repository_root(Path(repo_settings.path))
            local_settings = _load_enabled_repository_local_settings(repo_root_path)
        except Exception as exc:  # noqa: BLE001 - isolate broken registry entries.
            logger.warning(
                "Skipping repository '%s' (%s) when collecting own presets: %s",
                repo_id,
                repo_settings.path,
                exc,
            )
            continue
        if local_settings is None:
            continue
        own_presets_by_repo[repo_id] = {
            preset_name: AgentModelPreset(
                agent=own_preset.agent,
                model=own_preset.model,
                reasoning_effort=own_preset.reasoning_effort,
            )
            for preset_name, own_preset in local_settings.presets.items()
        }
    return own_presets_by_repo


def _repository_settings_for_path(
    repo_root_path: Path,
) -> AgentRunnerRepositorySettings:
    local_settings = _load_enabled_repository_local_settings(repo_root_path)
    if local_settings is not None:
        return local_settings
    return AgentRunnerRepositorySettings(
        path=str(repo_root_path),
        id=repo_root_path.name,
        display_name=repo_root_path.name,
    )


def _load_enabled_repository_local_settings(
    repo_root_path: Path,
) -> AgentRunnerRepositorySettings | None:
    local_settings = load_agent_runner_local_settings(repo_root_path)
    if local_settings is not None and not local_settings.enabled:
        raise ValueError(
            "Repository-local config at "
            f"'{product_identity.effective_repository_config_path(repo_root_path)}' is disabled."
        )
    return local_settings


def _anchor_memory_config(
    memory: MemoryConfig,
    repo_root_path: Path,
) -> MemoryConfig:
    """把 ``MemoryConfig`` 中的相对路径解析到 ``repo_root_path`` 下。

    由 :func:`_build_merged_repository_context` 在构造
    :class:`RepositoryRunContext` 前调用，确保任何运行时会按"主仓库
    根"解析相对路径，并把``~`` 展开为绝对路径。

    语义：

    - 先对每个字符串调用 :meth:`Path.expanduser`（处理 ``~``）。
    - 剩余为相对路径者，与 ``repo_root_path`` 拼接形成绝对路径。
    - 已经是绝对路径（含 ``expanduser`` 产物）的字符串原样保留。
    - 默认 ``base_dir`` 只让短期记忆移到本机状态目录；长期记忆仍留在仓库中。
      显式自定义 ``base_dir`` 继续同时控制短期与长期记忆。

    ``MemoryConfig`` 是 frozen dataclass，构造替换通过
    :func:`dataclasses.replace` 完成。
    """
    canonical_repo_root = repo_root_path.resolve()
    resolved_base = _resolve_anchor_path(memory.base_dir, canonical_repo_root)
    resolved_drafts = _resolve_anchor_path(memory.skill_drafts_dir, canonical_repo_root)
    resolved_promoted = tuple(
        _resolve_anchor_path(directory, canonical_repo_root)
        for directory in memory.promoted_skills_dirs
    )
    if memory.short_term_base_dir is not None:
        resolved_short_term_base = _resolve_anchor_path(
            memory.short_term_base_dir,
            canonical_repo_root,
        )
    elif memory.base_dir == ".kedacode/memory":
        resolved_short_term_base = str(product_identity.state_home() / "memory")
    else:
        # 自定义 base_dir 仍是短期记忆的显式落点；默认值只改变短期记忆的位置。
        resolved_short_term_base = resolved_base
    repository_local_legacy_base = str(canonical_repo_root / ".kedacode" / "memory")
    if memory.base_dir == ".kedacode/memory":
        default_legacy_base_dirs = (repository_local_legacy_base,)
    else:
        # 自定义路径上的旧 repo_id 分区也要可读；旧默认仓库路径继续只读兼容。
        default_legacy_base_dirs = (resolved_base, repository_local_legacy_base)
    legacy_short_term_base_dirs = memory.legacy_short_term_base_dirs or tuple(
        dict.fromkeys(default_legacy_base_dirs)
    )
    short_term_repository_identity = hashlib.sha256(
        str(canonical_repo_root).encode("utf-8")
    ).hexdigest()
    return dataclasses.replace(
        memory,
        base_dir=resolved_base,
        skill_drafts_dir=resolved_drafts,
        promoted_skills_dirs=resolved_promoted,
        short_term_base_dir=resolved_short_term_base,
        short_term_repository_identity=short_term_repository_identity,
        legacy_short_term_base_dirs=legacy_short_term_base_dirs,
    )


def _resolve_anchor_path(raw_path: str, repo_root_path: Path) -> str:
    """Expand ``~`` and resolve relative paths against ``repo_root_path``."""

    expanded = Path(str(raw_path)).expanduser()
    if expanded.is_absolute():
        return str(expanded)
    return str(repo_root_path / expanded)


def _anchor_log_base_to_registered_path(
    settings: AgentRunnerSettings,
    context: RepositoryRunContext,
) -> RepositoryRunContext:
    """``--repo`` 或 cwd 指向已注册仓库的其他 checkout 时，把 Issue 日志锚定到登记路径。

    Console 与 ``kc logs --issue`` 只从登记路径读取 Issue 日志；若按 ``--repo``
    路径落盘（如在某个 git worktree 里跑 ``kc run``），运行中的输出会读不到。
    """
    registered = settings.repositories.get(context.repo_id)
    if registered is None or not registered.enabled:
        return context
    registered_path = Path(registered.path).expanduser().resolve()
    if registered_path == context.repo_path or not registered_path.is_dir():
        return context
    return dataclasses.replace(context, log_base=registered_path / "logs")


def _build_repository_context_from_settings(
    global_config: AppConfig,
    repo_settings: AgentRunnerRepositorySettings,
    *,
    fallback_repo_id: str,
    prefer_settings_id: bool,
) -> RepositoryRunContext:
    return _build_merged_repository_context(
        global_config,
        (repo_settings,),
        fallback_repo_id=fallback_repo_id,
        prefer_settings_id=prefer_settings_id,
    )


def _build_merged_repository_context(
    global_config: AppConfig,
    repository_settings: tuple[AgentRunnerRepositorySettings, ...],
    *,
    fallback_repo_id: str,
    prefer_settings_id: bool,
    registry_key: str | None = None,
) -> RepositoryRunContext:
    effective_config = global_config
    effective_repo_id = fallback_repo_id
    effective_display_name = fallback_repo_id
    effective_repo_path = Path(".").resolve()

    for index, repo_settings in enumerate(repository_settings):
        # The first settings entry is the registry entry whose dict key
        # is the caller-supplied ``registry_key`` (typically the
        # ``AgentRunnerSettings.repositories`` key). For ad-hoc cwd
        # paths the caller passes no ``registry_key``; we still want
        # the identity view to be populated using the local entry's
        # own ``id``/path-derived key.
        if index == 0:
            repo_key = registry_key
            skip_identity = False
        else:
            # Subsequent entries (local .kedacode.toml overrides) merge
            # sub-config fields but do not touch the identity view.
            repo_key = None
            skip_identity = True
        effective_config = merge_repository_config(
            effective_config,
            repo_settings,
            repo_key=repo_key,
            skip_identity=skip_identity,
        )
        effective_repo_path = Path(repo_settings.path).resolve()
        if prefer_settings_id and repo_settings.id:
            effective_repo_id = repo_settings.id
        if repo_settings.display_name:
            effective_display_name = repo_settings.display_name

    anchored_memory = _anchor_memory_config(effective_config.memory, effective_repo_path)
    effective_config = dataclasses.replace(effective_config, memory=anchored_memory)

    return RepositoryRunContext(
        repo_id=effective_repo_id,
        display_name=effective_display_name,
        repo_path=effective_repo_path,
        config=effective_config,
    )


__all__ = [
    "RepositoryResolutionFailure",
    "collect_repository_own_presets",
    "find_repository_match_for_path",
    "resolve_repository_targets",
    "resolve_repository_targets_with_diagnostics",
]
