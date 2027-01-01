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
    help="Plan and coordinate cross-repository merges.", no_args_is_help=True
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
    remote: Annotated[
        bool, typer.Option("--remote", help="Read the coordination authority.")
    ] = False,
    previous_id: Annotated[
        str | None,
        typer.Option("--previous-id", help="Also show an explicitly selected earlier plan."),
    ] = None,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """查看本机草稿或协调端计划状态，可选只读复查。"""
    return _run_typer_command(
        "pr coordinate status",
        draft_id=draft_id,
        refresh=refresh,
        remote=remote,
        previous_id=previous_id,
        output=_enum_value(output),
        as_json=as_json,
    )


@coordinate_app.command("cancel")
def coordinated_merge_cancel_command(
    draft_id: Annotated[str, typer.Option("--id", help="Local draft identifier.")],
    remote: Annotated[
        bool, typer.Option("--remote", help="Cancel at the coordination authority.")
    ] = False,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """取消本机草稿或协调端计划，保留已合入历史。"""
    return _run_typer_command(
        "pr coordinate cancel",
        draft_id=draft_id,
        remote=remote,
        output=_enum_value(output),
        as_json=as_json,
    )


@coordinate_app.command("approve")
def coordinated_merge_approve_command(
    draft_id: Annotated[str, typer.Option("--id", help="Local draft identifier.")],
    digest: Annotated[str, typer.Option("--digest", help="Exact displayed plan digest.")],
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """对当前计划显式批准；不会合并。"""
    return _run_typer_command(
        "pr coordinate approve",
        draft_id=draft_id,
        digest=digest,
        output=_enum_value(output),
        as_json=as_json,
    )


@coordinate_app.command("execute")
def coordinated_merge_execute_command(
    draft_id: Annotated[str, typer.Option("--id", help="Approved local draft identifier.")],
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """对已批准计划获取协调权并按序执行。"""
    return _run_typer_command(
        "pr coordinate execute", draft_id=draft_id, output=_enum_value(output), as_json=as_json
    )


@coordinate_app.command("resume")
def coordinated_merge_resume_command(
    draft_id: Annotated[str, typer.Option("--id", help="Stopped local draft identifier.")],
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """对账后显式续跑已满足条件的剩余步骤。"""
    return _run_typer_command(
        "pr coordinate resume", draft_id=draft_id, output=_enum_value(output), as_json=as_json
    )


@coordinate_app.command("reconcile")
def coordinated_merge_reconcile_command(
    draft_id: Annotated[str, typer.Option("--id", help="Stopped local draft identifier.")],
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """只对账未知结果；不执行剩余合并。"""
    return _run_typer_command(
        "pr coordinate reconcile", draft_id=draft_id, output=_enum_value(output), as_json=as_json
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
