"""agent 运行与守护命令树（含 supervise 命令及其旧名 alias）的 parser 构造。

从 :mod:`backend.api.cli_parser` 拆分而来：单文件超过 1000 非空行的 CI
硬上限后，按命令域把命令树搬到这里，行为逐字节不变。
"""

from __future__ import annotations

import argparse

from backend.api.cli_parser_options import (
    add_all_repositories_option,
    add_common_options,
    add_machine_output_options,
    add_model_preset_options,
    agent_choices_with,
)


def add_runner_commands(subparsers: argparse._SubParsersAction) -> None:
    """注册 agent 运行与守护命令树（含 supervisor 入口及兼容别名）。

    Args:
        subparsers: 顶层 parser 的 subparsers action（就地注册，不返回）。
    """
    run_parser = subparsers.add_parser("run")
    run_parser.add_argument(
        "prd_path",
        nargs="?",
        default=None,
        metavar="PRD_PATH",
        help="Target PRD path (resolved via its '- GitHub Issue:' link).",
    )
    run_parser.add_argument("--dry-run", action="store_true")
    run_parser.add_argument(
        "--issue",
        type=int,
        default=None,
        metavar="N",
        help="Target Issue number: only that Issue is processed this pass.",
    )
    run_parser.add_argument(
        "--workflow",
        default=None,
        metavar="ID",
        help="Run this frozen workflow definition for the targeted Issue.",
    )
    run_parser.add_argument(
        "--all-ready",
        action="store_true",
        default=False,
        help="Process the ready queue by priority (the historical kc run behavior).",
    )
    run_parser.add_argument(
        "--aggregate-pr",
        action="store_true",
        default=False,
        help=(
            "After every Issue selected by --all-ready succeeds, combine the batch into "
            "one verified Draft PR and close its source PRs."
        ),
    )
    run_parser.add_argument(
        "--takeover",
        action="store_true",
        default=False,
        help="Stop a running daemon gracefully, reclaim its in-flight Issues, then run.",
    )
    run_parser.add_argument(
        "--yes",
        action="store_true",
        default=False,
        help="Skip the takeover confirmation prompt (required with --json).",
    )
    run_parser.add_argument(
        "--progress",
        dest="progress_events",
        action="store_true",
        default=False,
        help="Emit structured progress events to stderr while this foreground run executes.",
    )
    run_parser.add_argument(
        "--fast-merge",
        action="store_true",
        default=False,
        help=(
            "One-shot fast track for this run: skip the validation gates (rv "
            "re-exec + independent verifier) after the builder commits and "
            "publish the Draft PR with an unverified self-declaration. "
            "Rejected for stack-dependency Issues; requires a targeted run."
        ),
    )
    run_parser.add_argument(
        "--direct-pr",
        action="store_true",
        default=False,
        help=(
            "One-shot direct tier for this run: after the execution agent commits, "
            "only the mechanical steps remain (runner-controlled commit -> push -> "
            "Draft PR). Skips the pre-PR review agent, the runner verification "
            "commands and the validation gates; CI on the Draft PR becomes the gate. "
            "Only for Issues without a PRD anchor; mutually exclusive with "
            "--fast-merge; requires a targeted run."
        ),
    )
    run_parser.add_argument("--agent", choices=agent_choices_with(prefix=("auto",)), default="auto")
    run_parser.add_argument("--max-issues", type=int)
    add_model_preset_options(run_parser)
    add_machine_output_options(run_parser)
    add_common_options(run_parser)
    add_all_repositories_option(run_parser)

    daemon_run_options = argparse.ArgumentParser(add_help=False)
    daemon_run_options.add_argument("--interval", type=int, default=None)
    daemon_run_options.add_argument(
        "--agent", choices=agent_choices_with(prefix=("auto",)), default="auto"
    )
    daemon_run_options.add_argument("--max-issues", type=int)
    add_model_preset_options(daemon_run_options)
    daemon_run_options.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help=(
            "Number of Issues to process in parallel per pass. Defaults to "
            "each target repository's merged "
            "[agent_runner.runner].max_concurrent_issues (1 = sequential). "
            ">1 shows a per-Issue live view on a TTY and writes per-Issue logs."
        ),
    )
    daemon_run_options.add_argument(
        "--autopilot",
        dest="autopilot_override",
        action="store_true",
        default=None,
        help="Enable Backlog scheduling for this run (overrides backlog.auto_advance; never arms auto-merge).",
    )
    daemon_run_options.add_argument(
        "--no-autopilot",
        dest="autopilot_override",
        action="store_false",
        help="Disable Backlog scheduling for this daemon run (overrides backlog.auto_advance).",
    )
    add_common_options(daemon_run_options)
    add_all_repositories_option(daemon_run_options)

    daemon_parser = subparsers.add_parser(
        "daemon",
        parents=[daemon_run_options],
        help=(
            "Run the agent runner continuously for the current initialized "
            "repository (or pass --all to target every enabled registry entry)."
        ),
    )
    daemon_subparsers = daemon_parser.add_subparsers(dest="daemon_command")

    daemon_subparsers.add_parser("run", parents=[daemon_run_options])

    daemon_status_parser = daemon_subparsers.add_parser("status")
    add_machine_output_options(daemon_status_parser)
    add_common_options(daemon_status_parser)
    add_all_repositories_option(daemon_status_parser)

    failures_parser = daemon_subparsers.add_parser(
        "failures", help="Diagnose failures from the local runner ledger."
    )
    failures_parser.add_argument("--days", type=int, default=14)
    failures_parser.add_argument("--since", metavar="YYYY-MM-DD")
    failures_parser.add_argument("--until", metavar="YYYY-MM-DD")
    failures_parser.add_argument("--repo", metavar="ID")
    failures_parser.add_argument("--repeat-threshold", type=int, default=3)
    failures_parser.add_argument("--json", dest="as_json", action="store_true")

    daemon_parser.set_defaults(daemon_command="run")

    logs_parser = subparsers.add_parser(
        "logs",
        help="Tail the agent daemon or post-PR supervisor daemon log.",
    )
    logs_parser.add_argument(
        "--kind",
        choices=("daemon", "supervise_daemon", "review_daemon"),
        default=None,
        help="Process kind: daemon or supervise_daemon (review_daemon remains accepted).",
    )
    logs_parser.add_argument(
        "--lines",
        "-n",
        type=int,
        default=200,
        help="Number of lines to show from the tail (default: 200).",
    )
    logs_parser.add_argument(
        "--issue",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Read the per-Issue agent output log for the given Issue number "
            "(mutually exclusive with --kind)."
        ),
    )
    logs_parser.add_argument(
        "--follow",
        "-f",
        action="store_true",
        help="Follow the log in real time (Ctrl-C to stop).",
    )
    add_machine_output_options(logs_parser)
    add_common_options(logs_parser)

    supervise_parser = subparsers.add_parser(
        "supervise",
        aliases=["review"],
        help="Run one post-PR supervisor cycle (review is a compatibility alias).",
    )
    supervise_parser.add_argument("--dry-run", action="store_true")
    supervise_parser.add_argument(
        "--agent", choices=agent_choices_with(prefix=("auto",)), default="auto"
    )
    supervise_parser.add_argument("--max-issues", type=int)
    add_model_preset_options(supervise_parser)
    add_common_options(supervise_parser)
    add_all_repositories_option(supervise_parser)

    supervise_daemon_parser = subparsers.add_parser(
        "supervise-daemon",
        aliases=["review-daemon"],
        help=(
            "Run post-PR supervision continuously for the current initialized "
            "repository (or pass --all to target every enabled registry entry)."
        ),
    )
    supervise_daemon_parser.add_argument("--interval", type=int, default=None)
    supervise_daemon_parser.add_argument(
        "--agent", choices=agent_choices_with(prefix=("auto",)), default="auto"
    )
    supervise_daemon_parser.add_argument("--max-issues", type=int)
    add_model_preset_options(supervise_daemon_parser)
    add_common_options(supervise_daemon_parser)
    add_all_repositories_option(supervise_daemon_parser)

    recover_parser = subparsers.add_parser(
        "recover",
        help="Resume a failed publish operation for an Issue.",
    )
    recover_parser.add_argument(
        "--issue",
        type=int,
        required=True,
        help="Issue number to recover publish for.",
    )
    recover_parser.add_argument(
        "--branch",
        default=None,
        help="Explicitly confirm the current branch name.",
    )
    add_common_options(recover_parser)

    blocked_continue_parser = subparsers.add_parser(
        "blocked-continue",
        help="Resume a blocked Issue after resolving forbidden paths.",
    )
    blocked_continue_parser.add_argument(
        "--issue",
        type=int,
        required=True,
        help="Issue number to continue.",
    )
    blocked_continue_parser.add_argument(
        "--agent",
        choices=agent_choices_with(prefix=("auto",)),
        default="auto",
        help="Agent runner to use.",
    )
    add_common_options(blocked_continue_parser)

    handoff_parser = subparsers.add_parser(
        "handoff",
        help="Record a structured mid-run handoff or reassignment instruction on an Issue.",
    )
    handoff_parser.add_argument(
        "--issue",
        type=int,
        required=True,
        help="Target Issue number.",
    )
    handoff_parser.add_argument(
        "--message",
        type=str,
        required=True,
        help="Additional requirement or reassignment instruction for the next handoff.",
    )
    handoff_parser.add_argument(
        "--agent",
        choices=agent_choices_with(prefix=("auto",)),
        default="auto",
        help="Agent runner to use.",
    )
    handoff_parser.add_argument(
        "--preset",
        type=str,
        default=None,
        help="Optional model preset override for the next handoff.",
    )
    handoff_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and preview without posting to GitHub.",
    )
    add_machine_output_options(handoff_parser)
    add_common_options(handoff_parser)
