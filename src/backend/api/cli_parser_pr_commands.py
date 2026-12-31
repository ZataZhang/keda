"""``kc pr`` 命令树。"""

from __future__ import annotations

import argparse

from backend.api.cli_parser_options import add_common_options


def add_pr_commands(subparsers: argparse._SubParsersAction) -> None:
    """注册 PR 操作命令。

    Args:
        subparsers: 顶层 parser 的 subparsers action。
    """
    pr_parser = subparsers.add_parser("pr", help="Manage pull requests.")
    pr_subparsers = pr_parser.add_subparsers(dest="pr_command", required=True)
    aggregate_parser = pr_subparsers.add_parser(
        "aggregate",
        help="Combine completed Issue PRs into one verified Draft PR.",
    )
    aggregate_parser.set_defaults(command="pr aggregate")
    aggregate_parser.add_argument(
        "--issue",
        dest="issues",
        type=int,
        action="append",
        required=True,
        metavar="N",
        help="Source Issue number (repeat at least twice).",
    )
    aggregate_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Resolve and show the source batch without creating branches or PRs.",
    )
    add_common_options(aggregate_parser)
    coordinate_parser = pr_subparsers.add_parser(
        "coordinate", help="Inspect cross-repository plans."
    )
    coordinate_subparsers = coordinate_parser.add_subparsers(
        dest="coordinate_command", required=True
    )
    plan_parser = coordinate_subparsers.add_parser(
        "plan", help="Preview an ordered plan without writes."
    )
    plan_parser.set_defaults(command="pr coordinate plan")
    plan_parser.add_argument("--file", dest="plan_file", required=True)
    plan_parser.add_argument(
        "--save", action="store_true", help="Save a non-executable local draft."
    )
    plan_parser.add_argument("--output", choices=("table", "json"), default="table")
    plan_parser.add_argument("--json", dest="as_json", action="store_true")
    for action in ("status", "cancel"):
        draft_parser = coordinate_subparsers.add_parser(
            action, help=f"{action.title()} a local draft."
        )
        draft_parser.set_defaults(command=f"pr coordinate {action}")
        draft_parser.add_argument("--id", dest="draft_id", required=True)
        draft_parser.add_argument(
            "--remote", action="store_true", help="Use the configured coordination authority."
        )
        if action == "status":
            draft_parser.add_argument(
                "--previous-id", help="Also show an explicitly selected earlier plan."
            )
            draft_parser.add_argument(
                "--refresh", action="store_true", help="Compare a fresh read-only preview."
            )
        draft_parser.add_argument("--output", choices=("table", "json"), default="table")
        draft_parser.add_argument("--json", dest="as_json", action="store_true")
    for action in ("approve", "execute", "resume", "reconcile"):
        action_parser = coordinate_subparsers.add_parser(
            action, help=f"{action.title()} a coordinated plan."
        )
        action_parser.set_defaults(command=f"pr coordinate {action}")
        action_parser.add_argument("--id", dest="draft_id", required=True)
        if action == "approve":
            action_parser.add_argument("--digest", required=True)
        action_parser.add_argument("--output", choices=("table", "json"), default="table")
        action_parser.add_argument("--json", dest="as_json", action="store_true")
