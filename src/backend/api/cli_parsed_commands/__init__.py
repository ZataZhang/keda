"""Per-command handlers extracted from ``backend.api.cli._run_parsed_command``.

The original dispatcher in :mod:`backend.api.cli` was a single ~1060-line
function. The line-split refactor moved each ``if parsed.command == "..."``
block into a focused module here. Each module exposes one or more
``run_<command>_command(ctx: ParsedCommandContext) -> int`` functions.

:func:`dispatch_parsed_command` is the thin orchestrator that maps a
parsed ``argparse.Namespace`` to the matching handler.
"""

from __future__ import annotations

from backend.api.cli_parsed_commands.agent import (
    run_agent_add_command,
    run_agent_doctor_command,
    run_agent_fallback_candidate_add_command,
    run_agent_fallback_candidate_move_command,
    run_agent_fallback_candidate_preset_set_command,
    run_agent_fallback_candidate_preset_unset_command,
    run_agent_fallback_candidate_remove_command,
    run_agent_fallback_list_command,
    run_agent_lifecycle_list_command,
    run_agent_lifecycle_set_command,
    run_agent_lifecycle_unset_command,
    run_agent_list_command,
    run_agent_preset_set_command,
    run_agent_presets_command,
    run_agent_setup_command,
    run_ask_command,
    run_deliberate_command,
    run_repl_command,
    run_session_command,
)
from backend.api.cli_parsed_commands.agent_exec import run_agent_exec_command
from backend.api.cli_parsed_commands.agent_usage import run_agent_usage_command
from backend.api.cli_parsed_commands.aggregate_pr import run_aggregate_pr_command
from backend.api.cli_parsed_commands.backlog import (
    run_backlog_advance_command,
    run_backlog_ci_repair_command,
    run_backlog_ci_status_command,
)
from backend.api.cli_parsed_commands.browser import run_browser_command
from backend.api.cli_parsed_commands.config_migrate import run_config_migrate_command
from backend.api.cli_parsed_commands.coordinated_merge import (
    run_coordinated_merge_cancel,
    run_coordinated_merge_plan,
    run_coordinated_merge_status,
)
from backend.api.cli_parsed_commands.coordinated_merge_actions import run_coordinated_merge_action
from backend.api.cli_parsed_commands.container import (
    run_container_auth_import_command,
    run_container_down_command,
    run_container_gc_command,
    run_container_logs_command,
    run_container_up_command,
)
from backend.api.cli_parsed_commands.handoff import run_handoff_command
from backend.api.cli_parsed_commands.init_workflow_takeover import (
    run_init_command,
    run_takeover_command,
    run_workflow_install_command,
)
from backend.api.cli_parsed_commands.issue_dependencies import run_issue_dependencies_set_command
from backend.api.cli_parsed_commands.labels_issue import (
    run_issue_create_command,
    run_issue_list_command,
    run_labels_command,
)
from backend.api.cli_parsed_commands.logs import run_logs_command
from backend.api.cli_parsed_commands.loop import run_loop_command
from backend.api.cli_parsed_commands.memory import run_memory_command
from backend.api.cli_parsed_commands.peers import run_peers_command
from backend.api.cli_parsed_commands.preview import (
    run_preview_start_command,
    run_preview_status_command,
    run_preview_stop_command,
)
from backend.api.cli_parsed_commands.registry import (
    run_registry_list_command,
    run_registry_reinit_command,
    run_registry_remove_command,
    run_registry_scan_command,
    run_registry_start_command,
    run_registry_stop_command,
    run_registry_sync_command,
)
from backend.api.cli_parsed_commands.runner import (
    run_blocked_continue_command,
    run_daemon_command,
    run_recover_command,
    run_run_command,
)
from backend.api.cli_parsed_commands.skill import (
    run_skill_install_command,
    run_skill_repair_operator_command,
)
from backend.api.cli_parsed_commands.workflow import run_workflow_command
from backend.api.cli_parsed_commands.worktree import run_worktree_command
from backend.api.cli_parsed_context import ParsedCommandContext

__all__ = ["ParsedCommandContext", "dispatch_parsed_command"]


_DISPATCH_TABLE: dict[str, callable] = {
    "init": run_init_command,
    "workflow install": run_workflow_install_command,
    "workflow capabilities": run_workflow_command,
    "workflow list": run_workflow_command,
    "workflow show": run_workflow_command,
    "workflow validate": run_workflow_command,
    "workflow create": run_workflow_command,
    "workflow apply": run_workflow_command,
    "workflow run": run_workflow_command,
    "workflow runs": run_workflow_command,
    "workflow run-show": run_workflow_command,
    "workflow cancel": run_workflow_command,
    "workflow control": run_workflow_command,
    "workflow respond": run_workflow_command,
    "workflow node add": run_workflow_command,
    "workflow node insert": run_workflow_command,
    "workflow node update": run_workflow_command,
    "workflow connect": run_workflow_command,
    "workflow resume": run_workflow_command,
    "skill install": run_skill_install_command,
    "skill repair-operator": run_skill_repair_operator_command,
    "takeover": run_takeover_command,
    "registry scan": run_registry_scan_command,
    "registry sync": run_registry_sync_command,
    "registry reinit": run_registry_reinit_command,
    "registry remove": run_registry_remove_command,
    "registry list": run_registry_list_command,
    "registry start": run_registry_start_command,
    "registry stop": run_registry_stop_command,
    "worktree": run_worktree_command,
    "labels": run_labels_command,
    "issue create": run_issue_create_command,
    "issue dependencies set": run_issue_dependencies_set_command,
    "issue list": run_issue_list_command,
    "run": run_run_command,
    "pr aggregate": run_aggregate_pr_command,
    "pr coordinate plan": run_coordinated_merge_plan,
    "pr coordinate status": run_coordinated_merge_status,
    "pr coordinate cancel": run_coordinated_merge_cancel,
    "pr coordinate approve": run_coordinated_merge_action,
    "pr coordinate execute": run_coordinated_merge_action,
    "pr coordinate resume": run_coordinated_merge_action,
    "pr coordinate reconcile": run_coordinated_merge_action,
    "daemon": run_daemon_command,
    "recover": run_recover_command,
    "blocked-continue": run_blocked_continue_command,
    "handoff": run_handoff_command,
    "ask": run_ask_command,
    "session": run_session_command,
    "repl": run_repl_command,
    "browser": run_browser_command,
    "preview start": run_preview_start_command,
    "preview status": run_preview_status_command,
    "preview stop": run_preview_stop_command,
    "deliberate": run_deliberate_command,
    "agent list": run_agent_list_command,
    "agent doctor": run_agent_doctor_command,
    "agent exec": run_agent_exec_command,
    "agent presets": run_agent_presets_command,
    "agent setup": run_agent_setup_command,
    "agent usage template": run_agent_usage_command,
    "agent usage test": run_agent_usage_command,
    "agent usage set": run_agent_usage_command,
    "agent usage show": run_agent_usage_command,
    "agent usage reset": run_agent_usage_command,
    "agent add": run_agent_add_command,
    "agent lifecycle list": run_agent_lifecycle_list_command,
    "agent lifecycle set": run_agent_lifecycle_set_command,
    "agent lifecycle unset": run_agent_lifecycle_unset_command,
    "agent preset set": run_agent_preset_set_command,
    "agent fallback list": run_agent_fallback_list_command,
    "agent fallback candidate add": run_agent_fallback_candidate_add_command,
    "agent fallback candidate remove": run_agent_fallback_candidate_remove_command,
    "agent fallback candidate move": run_agent_fallback_candidate_move_command,
    "agent fallback candidate preset set": run_agent_fallback_candidate_preset_set_command,
    "agent fallback candidate preset unset": run_agent_fallback_candidate_preset_unset_command,
    "logs": run_logs_command,
    "peers": run_peers_command,
    "loop create": run_loop_command,
    "loop list": run_loop_command,
    "loop cancel": run_loop_command,
    "loop run": run_loop_command,
    "loop-daemon": run_loop_command,
    "memory show": run_memory_command,
    "memory update": run_memory_command,
    "memory disable": run_memory_command,
    "memory delete": run_memory_command,
    "memory set": run_memory_command,
    "memory note": run_memory_command,
    "memory process": run_memory_command,
    "memory worker start": run_memory_command,
    "memory worker status": run_memory_command,
    "memory worker stop": run_memory_command,
    "memory worker run": run_memory_command,
    "backlog advance": run_backlog_advance_command,
    "backlog ci status": run_backlog_ci_status_command,
    "backlog ci repair": run_backlog_ci_repair_command,
    "config migrate": run_config_migrate_command,
    "container auth import": run_container_auth_import_command,
    "container up": run_container_up_command,
    "container down": run_container_down_command,
    "container gc": run_container_gc_command,
    "container logs": run_container_logs_command,
}


def dispatch_parsed_command(ctx: ParsedCommandContext) -> int | None:
    """Run the handler matching ``ctx.parsed.command``.

    Returns ``None`` when no handler is registered for the parsed command
    so the caller can fall back to its own default-deny behaviour.
    """
    handler = _DISPATCH_TABLE.get(ctx.parsed.command)
    if handler is None:
        return None
    return handler(ctx)
