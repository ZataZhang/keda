"""Agent Runner infrastructure adapter and factory.

This module is a thin backward-compatible facade over the line-split
factory sub-modules:

- :mod:`backend.engines.agent_runner.factory_config_builder` — pydantic
  settings → frozen ``AppConfig`` conversion.
- :mod:`backend.engines.agent_runner.factory_config_merge` — repository
  override merge helpers and :func:`merge_repository_config`.
- :mod:`backend.engines.agent_runner.factory_repository_resolver` —
  :func:`resolve_repository_targets`, ``_RepositoryMatchResult``, and the
  supporting context construction helpers.
- :mod:`backend.engines.agent_runner.factories` — ``create_*`` /
  ``resolve_*`` entrypoints that bridge ``core/`` to ``infrastructure/``.

The legacy public symbols (``build_app_config``,
``merge_repository_config``, ``create_github_client``, …) remain
importable from this module so callers do not need to migrate their
``from backend.engines.agent_runner.factory import …`` lines.
"""

from __future__ import annotations

from backend.engines.agent_runner.factories import (
    build_app_config,
    build_deliberation_config_from_settings,
    create_backlog_store,
    create_console_store,
    create_runner_recovery_store,
    create_workflow_run_store,
    create_content_generator,
    create_event_sink,
    create_foreground_session_launcher,
    create_github_api_budget,
    create_github_client,
    create_machine_identity_store,
    create_loop_clock,
    create_loop_state_store,
    create_planner_runner,
    create_preview_process_manager,
    create_process_runner,
    create_process_supervisor,
    create_registry_editor,
    create_repl_command_executor,
    create_repository_autopilot_settings_editor,
    create_transcript_runner,
    get_agent_runner_settings,
    get_agent_runner_status_data,
    load_fresh_agent_runner_settings,
    logger,
    resolve_console_spawn_cwd,
    resolve_issue_from_prd_target,
    write_deliberation_outputs,
)
from backend.engines.agent_runner.factories.content_generators import (
    SafePlannerContentGenerator,
    SubprocessContentGenerator,
)
from backend.engines.agent_runner.factory_config_builder import (
    _build_deliberation_config,
    _build_generated_content_config,
    _build_generated_content_target_config,
    _build_memory_config,
    _build_repl_config,
    build_app_config_from_settings,
)
from backend.engines.agent_runner.factory_config_merge import (
    _merge_label_config,
    _merge_optional_model,
    _merge_prompt_config,
    merge_repository_config,
)
from backend.engines.agent_runner.factory_repository_resolver import (
    RepositoryResolutionFailure,
    _anchor_memory_config,
    _build_merged_repository_context,
    _build_repository_context_from_settings,
    _load_enabled_repository_local_settings,
    _merge_repositories_dict,
    _repository_identity_key,
    _repository_settings_for_path,
    _resolve_anchor_path,
    collect_repository_own_presets,
    find_repository_match_for_path,
    resolve_repository_targets,
    resolve_repository_targets_with_diagnostics,
)
from backend.engines.agent_runner.interactive_agent_session import (
    NativeSessionPreparation,
    build_operator_bootstrap,
    prepare_native_session_plan,
)
from backend.engines.agent_runner.lifecycle_editor import (
    TomlLifecycleSettingsEditor,
    create_lifecycle_settings_editor,
)
from backend.infrastructure.config.agent_runner_repository_settings import (
    load_local_override_lifecycle_preset_stages,
)
from backend.infrastructure.config.settings import (
    resolve_project_root_path,
    resolve_registry_config_toml_path,
)
from backend.infrastructure.executable_path import ensure_standard_executable_path
from backend.infrastructure.logging.logger import daily_log_path

__all__ = [
    "NativeSessionPreparation",
    "RepositoryResolutionFailure",
    "SafePlannerContentGenerator",
    "SubprocessContentGenerator",
    "TomlLifecycleSettingsEditor",
    "_anchor_memory_config",
    "_build_deliberation_config",
    "_build_generated_content_config",
    "_build_generated_content_target_config",
    "_build_memory_config",
    "_build_merged_repository_context",
    "_build_repl_config",
    "_build_repository_context_from_settings",
    "_load_enabled_repository_local_settings",
    "_merge_label_config",
    "_merge_optional_model",
    "_merge_prompt_config",
    "_merge_repositories_dict",
    "_repository_identity_key",
    "_repository_settings_for_path",
    "_resolve_anchor_path",
    "build_app_config",
    "build_app_config_from_settings",
    "build_deliberation_config_from_settings",
    "build_operator_bootstrap",
    "collect_repository_own_presets",
    "create_backlog_store",
    "create_console_store",
    "create_runner_recovery_store",
    "create_workflow_run_store",
    "create_content_generator",
    "create_event_sink",
    "create_foreground_session_launcher",
    "create_github_client",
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
    "create_repl_command_executor",
    "create_repository_autopilot_settings_editor",
    "create_transcript_runner",
    "daily_log_path",
    "ensure_standard_executable_path",
    "find_repository_match_for_path",
    "get_agent_runner_settings",
    "get_agent_runner_status_data",
    "load_fresh_agent_runner_settings",
    "load_local_override_lifecycle_preset_stages",
    "logger",
    "merge_repository_config",
    "prepare_native_session_plan",
    "resolve_console_spawn_cwd",
    "resolve_issue_from_prd_target",
    "resolve_project_root_path",
    "resolve_registry_config_toml_path",
    "resolve_repository_targets",
    "resolve_repository_targets_with_diagnostics",
    "write_deliberation_outputs",
]
