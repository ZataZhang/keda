"""运维与调度命令树（workflow / container / takeover / loop / loop-daemon / backlog / config）的 parser 构造。

从 :mod:`backend.api.cli_parser` 拆分而来：单文件超过 1000 非空行的 CI
硬上限后，按命令域把命令树搬到这里，行为逐字节不变。
"""

from __future__ import annotations

import argparse

from backend.api.cli_parser_options import (
    add_common_options,
    add_machine_output_options,
)


def add_ops_commands(subparsers: argparse._SubParsersAction) -> None:
    """注册运维与调度命令树（workflow / container / takeover / loop / loop-daemon / backlog / config）。

    Args:
        subparsers: 顶层 parser 的 subparsers action（就地注册，不返回）。
    """
    peers_parser = subparsers.add_parser(
        "peers",
        help="Show KedaCode machines active in one repository.",
    )
    peers_parser.set_defaults(command="peers")
    add_machine_output_options(peers_parser)
    add_common_options(peers_parser)

    workflow_parser = subparsers.add_parser(
        "workflow",
        help="Install and manage bundled workflow templates.",
    )
    workflow_subparsers = workflow_parser.add_subparsers(dest="workflow_command", required=True)
    workflow_install_parser = workflow_subparsers.add_parser(
        "install",
        help="Install a bundled workflow template into the current repository.",
    )
    workflow_install_parser.set_defaults(command="workflow install")
    workflow_install_parser.add_argument("name", help="Workflow template name (e.g. 'preview').")
    workflow_install_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing template files and [preview] section.",
    )
    workflow_install_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the install plan without writing anything.",
    )
    add_common_options(workflow_install_parser)
    _add_workflow_management_commands(workflow_subparsers)

    skill_parser = subparsers.add_parser(
        "skill",
        help="Install and refresh the packaged and remote-template user-level Skills.",
    )
    skill_subparsers = skill_parser.add_subparsers(dest="skill_command", required=True)
    skill_install_parser = skill_subparsers.add_parser(
        "install",
        help="Install or refresh user-level Skills in every detected skill root.",
    )
    skill_install_parser.set_defaults(command="skill install")
    skill_install_parser.add_argument(
        "--force",
        action="store_true",
        help="Replace user-modified skills and delete legacy-named copies outright.",
    )
    skill_install_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the install plan for every skill root without writing anything.",
    )
    add_common_options(skill_install_parser)

    skill_repair_operator_parser = skill_subparsers.add_parser(
        "repair-operator",
        help="Repair one installed packaged operator Skill directory.",
    )
    skill_repair_operator_parser.set_defaults(command="skill repair-operator")
    skill_repair_operator_parser.add_argument(
        "--skill-dir",
        required=True,
        help="Exact absolute path to one installed kedacode-operator skill directory.",
    )
    skill_repair_operator_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite changed managed files in this directory only.",
    )
    skill_repair_operator_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print this directory's repair plan without writing.",
    )
    add_common_options(skill_repair_operator_parser)

    container_parser = subparsers.add_parser(
        "container",
        help="Manage the KedaCode runner container (auth import, up, down, logs, gc).",
    )
    container_subparsers = container_parser.add_subparsers(dest="container_command", required=True)

    container_auth_parser = container_subparsers.add_parser(
        "auth",
        help="Manage the container-side authentication snapshot.",
    )
    container_auth_subparsers = container_auth_parser.add_subparsers(
        dest="container_auth_command", required=True
    )
    container_auth_import_parser = container_auth_subparsers.add_parser(
        "import",
        help=(
            "Snapshot the host's claude / codex / kimi CLI auth + skills into "
            "~/.kedacode/container-auth/ for the runner container to mount."
        ),
    )
    container_auth_import_parser.set_defaults(command="container auth import")

    container_up_parser = container_subparsers.add_parser(
        "up",
        help="Start the KedaCode runner container for the target repository.",
    )
    container_up_parser.set_defaults(command="container up")
    container_up_parser.add_argument(
        "--repo",
        default=None,
        help="Absolute path to the target Git repository to mount.",
    )
    container_up_parser.add_argument(
        "--repo-id",
        default=None,
        help=(
            "Repository registry id. When set, refuses to start if a host "
            "kc daemon is already serving this repo."
        ),
    )
    container_up_parser.add_argument(
        "--gh-token",
        default=None,
        help="GitHub token for the container's `gh` CLI. Falls back to $GH_TOKEN.",
    )
    container_up_parser.add_argument(
        "--build",
        action="store_true",
        help="Pass --build to `docker compose up` to rebuild the runner image.",
    )
    container_up_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the docker compose plan without invoking Docker.",
    )

    container_down_parser = container_subparsers.add_parser(
        "down",
        help="Stop and remove the KedaCode runner container.",
    )
    container_down_parser.set_defaults(command="container down")
    container_down_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the docker compose plan without invoking Docker.",
    )

    container_logs_parser = container_subparsers.add_parser(
        "logs",
        help="Stream the KedaCode runner container's logs to the terminal.",
    )
    container_logs_parser.set_defaults(command="container logs")
    container_logs_parser.add_argument(
        "--no-follow",
        action="store_true",
        help="Dump existing logs and exit instead of streaming.",
    )

    container_gc_parser = container_subparsers.add_parser(
        "gc",
        help="Preview or explicitly apply safe host Docker image and cache cleanup.",
    )
    container_gc_parser.set_defaults(command="container gc")
    container_gc_mode = container_gc_parser.add_mutually_exclusive_group()
    container_gc_mode.add_argument(
        "--apply",
        action="store_true",
        help="Delete only the resources reported as eligible.",
    )
    container_gc_mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview cleanup without deleting (the default).",
    )
    container_gc_parser.add_argument(
        "--cache-retention-days",
        type=int,
        default=90,
        help="Keep build cache used within this many days (default: 90).",
    )

    takeover_parser = subparsers.add_parser(
        "takeover",
        help="Take over GitHub repositories: clone, init, register, and start daemons.",
    )
    takeover_parser.add_argument(
        "--owner",
        default=None,
        help="GitHub user or organization whose repositories to list.",
    )
    takeover_parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum number of repositories to fetch from GitHub (default: 100).",
    )
    takeover_parser.add_argument(
        "--clone-root",
        default=None,
        help="Directory where repositories will be cloned (default: ~/.kedacode/repos).",
    )
    takeover_parser.add_argument(
        "--repos",
        nargs="+",
        default=[],
        help="Non-interactive mode: list of owner/repo names to take over.",
    )
    takeover_parser.add_argument(
        "--no-start",
        action="store_true",
        help="Take over repositories without starting daemon processes.",
    )
    takeover_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the takeover plan without making changes.",
    )

    loop_parser = subparsers.add_parser(
        "loop",
        help="Register and manage recurring task generators.",
    )
    loop_subparsers = loop_parser.add_subparsers(dest="loop_command", required=True)

    loop_create_parser = loop_subparsers.add_parser(
        "create",
        help="Register a loop recipe as a persistent scheduler entry.",
    )
    loop_create_parser.set_defaults(command="loop create")
    loop_create_parser.add_argument(
        "loop_id",
        help="Short kebab-case identifier for the loop.",
    )
    loop_source_group = loop_create_parser.add_mutually_exclusive_group(required=True)
    loop_source_group.add_argument(
        "--recipe",
        help="Path to the loop recipe Markdown file (with YAML frontmatter).",
    )
    loop_source_group.add_argument(
        "--template",
        choices=["blocker-monitor"],
        help="Generate and register a built-in recipe (requires --repo-id).",
    )
    loop_create_parser.add_argument(
        "--cron",
        default=None,
        help="5-field cron expression overriding the recipe's schedule.",
    )
    loop_create_parser.add_argument(
        "--every",
        default=None,
        help="Interval shorthand ('10m', '1h', '1d') overriding the schedule.",
    )
    loop_create_parser.add_argument(
        "--repo-id",
        dest="loop_repo_id",
        default=None,
        help="Override the recipe's repo_id when registering the loop.",
    )
    loop_create_parser.add_argument(
        "--repo",
        dest="loop_repo",
        default=None,
        help="Override the local path of the target repository.",
    )
    loop_create_parser.add_argument(
        "--force",
        action="store_true",
        help="Replace an existing loop entry with the same id.",
    )

    loop_list_parser = loop_subparsers.add_parser(
        "list",
        help="List all registered loops with their schedules and next fires.",
    )
    loop_list_parser.set_defaults(command="loop list")
    add_machine_output_options(loop_list_parser)

    loop_cancel_parser = loop_subparsers.add_parser(
        "cancel",
        help="Remove a loop entry from the local scheduler state.",
    )
    loop_cancel_parser.set_defaults(command="loop cancel")
    loop_cancel_parser.add_argument(
        "loop_id",
        help="Identifier of the loop to cancel.",
    )

    loop_run_parser = loop_subparsers.add_parser(
        "run",
        help="Trigger a loop manually for testing or recovery.",
    )
    loop_run_parser.set_defaults(command="loop run")
    loop_run_parser.add_argument(
        "--now",
        dest="now",
        action="store_true",
        required=True,
        help="Fire the loop once immediately.",
    )
    loop_run_parser.add_argument(
        "loop_id",
        help="Identifier of the loop to fire.",
    )
    loop_run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Render the PRD and report what would happen, no side effects.",
    )
    loop_run_parser.add_argument(
        "--repo-id",
        dest="loop_repo_id",
        default=None,
        help="Override the recipe's repo_id when running the loop.",
    )
    loop_run_parser.add_argument(
        "--repo",
        dest="loop_repo",
        default=None,
        help="Override the local path of the target repository.",
    )

    loop_daemon_parser = subparsers.add_parser(
        "loop-daemon",
        help="Run the loop scheduler continuously (polls ~/.kedacode/loop-state.json).",
    )
    loop_daemon_parser.set_defaults(command="loop-daemon")
    loop_daemon_parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="Seconds between polling passes (default: 60 or $KEDACODE_LOOP_DAEMON_INTERVAL).",
    )
    loop_daemon_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect the next fire plan once and exit without writing anything.",
    )
    loop_daemon_parser.add_argument(
        "--repo-id",
        dest="loop_repo_id",
        default=None,
        help="Override the repository used to resolve all loop targets.",
    )
    loop_daemon_parser.add_argument(
        "--repo",
        dest="loop_repo",
        default=None,
        help="Override the local path of the target repository.",
    )

    backlog_parser = subparsers.add_parser(
        "backlog",
        help="Drive the backlog scheduler manually.",
    )
    backlog_subparsers = backlog_parser.add_subparsers(dest="backlog_command", required=True)

    backlog_advance_parser = backlog_subparsers.add_parser(
        "advance",
        help="Run one continuous-scheduling pass (reconcile + promote + discover).",
    )
    backlog_advance_parser.set_defaults(command="backlog advance")
    backlog_advance_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report the plan for this pass without writing anything.",
    )
    add_common_options(backlog_advance_parser)

    config_parser = subparsers.add_parser(
        "config",
        help="Maintain local configuration and migrate older installations.",
    )
    config_subparsers = config_parser.add_subparsers(dest="config_command", required=True)

    config_migrate_parser = config_subparsers.add_parser(
        "migrate",
        help="Preview or migrate local configuration and GitHub markers.",
    )
    config_migrate_parser.set_defaults(command="config migrate")
    migrate_mode_group = config_migrate_parser.add_mutually_exclusive_group()
    migrate_mode_group.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the migration without writing anything (default).",
    )
    migrate_mode_group.add_argument(
        "--apply",
        action="store_true",
        help="Apply the migration after previewing it.",
    )
    config_migrate_parser.add_argument(
        "--include-closed",
        action="store_true",
        help="Include closed Issues and PRs in GitHub marker migration.",
    )
    add_common_options(config_migrate_parser)


def _add_workflow_management_commands(
    workflow_subparsers: argparse._SubParsersAction,
) -> None:
    """Register definition-oriented workflow commands shared with Typer."""
    command_specs: tuple[tuple[str, str], ...] = (
        ("capabilities", "List registered Agent and tool capabilities."),
        ("list", "List built-in and repository workflow definitions."),
        ("show", "Show one workflow definition."),
        ("validate", "Validate a workflow definition."),
        ("create", "Copy a built-in template into the repository."),
        ("apply", "Atomically apply a complete workflow JSON definition."),
        ("run", "Start a workflow run without requiring a GitHub Issue."),
        ("runs", "List persisted workflow runs."),
        ("run-show", "Show a persisted workflow run and node outputs."),
        ("cancel", "Take over a persisted run and stop automatic continuation."),
        ("control", "Apply an idempotent control action to an active Agent execution."),
        ("respond", "Submit an approved or rework response to human review."),
        ("connect", "Add a result branch between workflow nodes."),
        ("resume", "Resume a persisted workflow run."),
    )
    parser_by_action: dict[str, argparse.ArgumentParser] = {}
    for action_name, help_text in command_specs:
        command_name = action_name.replace("-", " ")
        command_parser = workflow_subparsers.add_parser(action_name, help=help_text)
        command_parser.set_defaults(
            command=f"workflow {command_name}",
            workflow_action=action_name,
        )
        add_machine_output_options(command_parser)
        add_common_options(command_parser)
        parser_by_action[action_name] = command_parser

    node_parser = workflow_subparsers.add_parser(
        "node", help="Add, update, or insert workflow nodes."
    )
    node_subparsers = node_parser.add_subparsers(dest="workflow_node_command", required=True)
    for action_name, help_text in (
        ("add", "Add a node from a JSON specification."),
        ("insert", "Insert a node on one existing edge and save once."),
        ("update", "Update a node from a JSON specification."),
    ):
        node_command_parser = node_subparsers.add_parser(action_name, help=help_text)
        node_command_parser.set_defaults(
            command=f"workflow node {action_name}",
            workflow_action=f"node-{action_name}",
        )
        add_machine_output_options(node_command_parser)
        add_common_options(node_command_parser)
        parser_by_action[f"node-{action_name}"] = node_command_parser

    parser_by_action["show"].add_argument("workflow_id")
    parser_by_action["validate"].add_argument("workflow_id")
    parser_by_action["resume"].add_argument("--run", dest="run_id", required=True)
    parser_by_action["run"].add_argument("workflow_id")
    parser_by_action["run"].add_argument("--input", dest="input_json", default=None)
    parser_by_action["run"].add_argument("--detach", action="store_true")
    parser_by_action["run"].add_argument("--max-nodes", dest="max_nodes", type=int, default=100)
    parser_by_action["runs"].add_argument("--workflow")
    parser_by_action["runs"].add_argument("--state")
    parser_by_action["runs"].add_argument("--standalone", action="store_true")
    parser_by_action["run-show"].add_argument("run_id")
    parser_by_action["cancel"].add_argument("run_id")
    parser_by_action["control"].add_argument("run_id")
    parser_by_action["control"].add_argument("--action", required=True)
    parser_by_action["control"].add_argument("--execution", dest="execution_id", required=True)
    parser_by_action["control"].add_argument("--attempt", dest="attempt_id", required=True)
    parser_by_action["control"].add_argument("--expected-state-version", required=True)
    parser_by_action["control"].add_argument("--request-id", required=True)
    parser_by_action["control"].add_argument("--operator", default="local")
    parser_by_action["control"].add_argument("--message")
    parser_by_action["respond"].add_argument("run_id")
    parser_by_action["respond"].add_argument(
        "--decision", choices=("approved", "rework"), required=True
    )
    parser_by_action["respond"].add_argument("--feedback")

    create_parser = parser_by_action["create"]
    create_parser.add_argument("workflow_id")
    create_parser.add_argument("--from", dest="template_id", required=True)

    apply_parser = parser_by_action["apply"]
    apply_parser.add_argument("--file", required=True)
    apply_parser.add_argument("--expected-revision")
    apply_parser.add_argument("--create", action="store_true")

    node_add_parser = parser_by_action["node-add"]
    node_add_parser.add_argument("workflow_id")
    node_add_parser.add_argument("--spec", required=True)
    node_add_parser.add_argument("--expected-revision", required=True)

    node_insert_parser = parser_by_action["node-insert"]
    node_insert_parser.add_argument("workflow_id")
    node_insert_parser.add_argument("--after", dest="after_node")
    node_insert_parser.add_argument("--before", dest="before_node")
    node_insert_parser.add_argument("--on", dest="on_result")
    node_insert_parser.add_argument("--id", dest="node_id")
    node_insert_parser.add_argument("--name", dest="node_name")
    node_insert_parser.add_argument("--command", dest="command_text")
    node_insert_parser.add_argument("--prompt", dest="prompt_text")
    node_insert_parser.add_argument("--agent", dest="agent_name")
    node_insert_parser.add_argument("--type", dest="node_type")
    node_insert_parser.add_argument("--spec")
    node_insert_parser.add_argument("--continue-on", dest="continue_on")
    node_insert_parser.add_argument("--expected-revision")

    node_update_parser = parser_by_action["node-update"]
    node_update_parser.add_argument("workflow_id")
    node_update_parser.add_argument("node_id")
    node_update_parser.add_argument("--spec", required=True)
    node_update_parser.add_argument("--expected-revision", required=True)

    connect_parser = parser_by_action["connect"]
    connect_parser.add_argument("workflow_id")
    connect_parser.add_argument("--from", dest="source_node", required=True)
    connect_parser.add_argument("--on", dest="on_result", required=True)
    connect_parser.add_argument("--to", dest="target_node", required=True)
    connect_parser.add_argument("--expected-revision", required=True)
