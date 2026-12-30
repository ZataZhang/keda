"""``kc pr`` 的 Typer 命令。"""

from __future__ import annotations

from typing import Annotated

import typer

from backend.api.cli_typer_app import (
    ConfigOption,
    JsonOutputOption,
    OutputFormat,
    OutputOption,
    RepoIdOption,
    RepoOption,
    _run_typer_repository_command,
    _run_typer_command,
    _enum_value,
    pr_app,
)

coordinate_app = typer.Typer(
    help="Inspect and save cross-repository merge drafts.", no_args_is_help=True
)
pr_app.add_typer(coordinate_app, name="coordinate")


@coordinate_app.command("plan")
def coordinated_merge_plan_command(
    plan_file: Annotated[str, typer.Option("--file", help="Local ordered JSON plan.")],
    save: Annotated[
        bool, typer.Option("--save", help="Save a local, non-executable draft.")
    ] = False,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """只读检查有序跨仓计划；不执行合并。"""
    return _run_typer_command(
        "pr coordinate plan",
        plan_file=plan_file,
        save=save,
        output=_enum_value(output),
        as_json=as_json,
    )


@coordinate_app.command("status")
def coordinated_merge_status_command(
    draft_id: Annotated[str, typer.Option("--id", help="Local draft identifier.")],
    refresh: Annotated[
        bool, typer.Option("--refresh", help="Compare a fresh read-only preview.")
    ] = False,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """查看保存的草稿，可选只读复查远端。"""
    return _run_typer_command(
        "pr coordinate status",
        draft_id=draft_id,
        refresh=refresh,
        output=_enum_value(output),
        as_json=as_json,
    )


@coordinate_app.command("cancel")
def coordinated_merge_cancel_command(
    draft_id: Annotated[str, typer.Option("--id", help="Local draft identifier.")],
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """取消本机未执行草稿，保留其历史。"""
    return _run_typer_command(
        "pr coordinate cancel", draft_id=draft_id, output=_enum_value(output), as_json=as_json
    )


@pr_app.command("aggregate")
def aggregate_pr_command(
    ctx: typer.Context,
    issues: Annotated[
        list[int],
        typer.Option(
            "--issue",
            "-i",
            help="Source Issue number; repeat this option for each batch member.",
        ),
    ],
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Resolve and show the source batch without creating branches or PRs.",
        ),
    ] = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """将已完成 Issue 的来源 PR 聚合为总 Draft PR，或重试收尾。"""
    return _run_typer_repository_command(
        ctx,
        "pr aggregate",
        repo=repo,
        repo_id=repo_id,
        config=config,
        issues=issues,
        dry_run=dry_run,
    )
