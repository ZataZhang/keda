"""Typer commands for the agent-runner flow.

Holds the runner-side commands:

- :func:`run_command` (top-level ``kc run``)
- :func:`logs_command` (top-level ``kc logs``) — placed between
  ``run_command`` and ``review_command`` so the historical ``kc --help``
  command order is preserved.
- :func:`review_command` (top-level ``kc supervise``; ``kc review`` alias)
- :func:`review_daemon_command` (top-level ``kc supervise-daemon``; ``kc review-daemon`` alias)
- ``daemon_callback`` (default for ``kc daemon`` without subcommand)
- :func:`daemon_run_command` and :func:`daemon_status_command` (under
  ``kc daemon``)

Plus the ``_run_runner_command`` / ``_run_daemon_command`` helpers used
by every command in this module.

The top-level ``kc loop-daemon`` command lives in
:mod:`backend.api.cli_typer_loop` so the historical ``kc --help``
command order is preserved.
"""

from __future__ import annotations

from typing import Annotated, Any

import typer

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, output_format_of, render_cli_error
from backend.api.cli_typer_app import (
    AllRepositoriesOption,
    ConfigOption,
    ConcurrencyOption,
    DaemonIntervalOption,
    JsonOutputOption,
    LogsKindChoice,
    MaxIssuesOption,
    RetiredDaemonMaxIssuesOption,
    ModelIdOption,
    ModelPresetOption,
    OutputFormat,
    OutputOption,
    ReasoningEffortOption,
    RepoIdOption,
    RepoOption,
    RunAgentChoice,
    RunAgentOption,
    _enum_value,
    _run_typer_command,
    _run_typer_repository_command,
    _typer_preset_options,
    _typer_selector_options,
    app,
    daemon_app,
)

_BACKLOG_AUTO_ADVANCE_OPTION_HELP = (
    "Enable/disable Backlog scheduling for this daemon run, overriding "
    "backlog.auto_advance. Scheduling only: it never arms auto-merge "
    "(that stays behind the safety.auto_merge config switch)."
)


def _run_runner_command(
    ctx: typer.Context,
    *,
    command: str,
    dry_run: bool,
    agent: RunAgentChoice,
    max_issues: int | None,
    repo: str | None,
    repo_id: str | None,
    config: str | None,
    all_repositories: bool,
    preset: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    output: str | None = None,
    as_json: bool = False,
    **extra_kwargs: Any,
) -> int:
    """Run `run` or `supervise` through the shared dispatch path."""
    return _run_typer_repository_command(
        ctx,
        command,
        repo=repo,
        repo_id=repo_id,
        config=config,
        dry_run=dry_run,
        agent=_enum_value(agent),
        max_issues=max_issues,
        **_typer_preset_options(preset=preset, model=model, reasoning_effort=reasoning_effort),
        all_repositories=all_repositories,
        output=output,
        as_json=as_json,
        **extra_kwargs,
    )


@app.command("run")
def run_command(
    ctx: typer.Context,
    prd_path: Annotated[
        str | None,
        typer.Argument(
            metavar="[PRD_PATH]",
            help="Target PRD path: runs the Issue linked via the PRD's "
            "'- GitHub Issue:' line. Pass --issue, a PRD path, or --all-ready.",
        ),
    ] = None,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview only.")] = False,
    issue: Annotated[
        int | None,
        typer.Option(
            "--issue",
            metavar="N",
            help="Target Issue number: only that Issue is processed this pass.",
        ),
    ] = None,
    workflow: Annotated[
        str | None,
        typer.Option(
            "--workflow",
            metavar="ID",
            help="Run this workflow definition for the targeted Issue.",
        ),
    ] = None,
    all_ready: Annotated[
        bool,
        typer.Option(
            "--all-ready",
            help="Process the ready queue by priority (the historical kc run behavior).",
        ),
    ] = False,
    aggregate_pr: Annotated[
        bool,
        typer.Option(
            "--aggregate-pr",
            help=(
                "After every Issue selected by --all-ready succeeds, combine the batch "
                "into one verified Draft PR and close its source PRs."
            ),
        ),
    ] = False,
    takeover: Annotated[
        bool,
        typer.Option(
            "--takeover",
            help="When a daemon already serves the repository, stop it gracefully, "
            "reclaim its in-flight Issues, then run. Destructive: interrupts ALL "
            "of the daemon's in-flight Issues.",
        ),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", help="Skip the takeover confirmation prompt (required with --json)."),
    ] = False,
    progress_events: Annotated[
        bool,
        typer.Option(
            "--progress",
            help="Emit structured progress events to stderr while this foreground run executes.",
        ),
    ] = False,
    fast_merge: Annotated[
        bool,
        typer.Option(
            "--fast-merge",
            help="Fast track for THIS run only: after the builder commits, skip the "
            "validation gates (rv re-exec + independent verifier) and publish the "
            "Draft PR annotated as unverified. Requires a single target "
            "(--issue or a PRD path); Issues with a declared stack dependency "
            "are rejected.",
        ),
    ] = False,
    direct_pr: Annotated[
        bool,
        typer.Option(
            "--direct-pr",
            help="Direct tier for THIS run only: after the execution agent commits, "
            "only the mechanical steps remain (runner-controlled commit -> push -> "
            "Draft PR). Skips the pre-PR review agent, the runner verification "
            "commands and the validation gates, so CI on the Draft PR becomes the "
            "gate. Only for Issues without a PRD anchor; mutually exclusive with "
            "--fast-merge; requires a single target.",
        ),
    ] = False,
    agent: RunAgentOption = RunAgentChoice.auto,
    max_issues: MaxIssuesOption = None,
    preset: ModelPresetOption = None,
    model: ModelIdOption = None,
    reasoning_effort: ReasoningEffortOption = None,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
    all_repositories: AllRepositoriesOption = False,
) -> int:
    """Run one agent-runner polling cycle (a target is required)."""
    return _run_runner_command(
        ctx,
        command="run",
        dry_run=dry_run,
        agent=agent,
        max_issues=max_issues,
        repo=repo,
        repo_id=repo_id,
        config=config,
        all_repositories=all_repositories,
        preset=preset,
        model=model,
        reasoning_effort=reasoning_effort,
        output=_enum_value(output),
        as_json=as_json,
        prd_path=prd_path,
        issue=issue,
        workflow=workflow,
        all_ready=all_ready,
        aggregate_pr=aggregate_pr,
        takeover=takeover,
        yes=yes,
        progress_events=progress_events,
        fast_merge=fast_merge,
        direct_pr=direct_pr,
    )


@app.command("logs")
def logs_command(
    ctx: typer.Context,
    kind: Annotated[
        LogsKindChoice,
        typer.Option(
            "--kind",
            help="Process kind to tail: daemon or supervise_daemon (review_daemon is a legacy alias).",
        ),
    ] = LogsKindChoice.daemon,
    lines: Annotated[
        int,
        typer.Option("--lines", "-n", help="Number of recent lines to print."),
    ] = 200,
    issue: Annotated[
        int | None,
        typer.Option(
            "--issue",
            help="Read the per-Issue agent output log for the given Issue number "
            "(mutually exclusive with --kind).",
        ),
    ] = None,
    follow: Annotated[
        bool,
        typer.Option("-f", "--follow", help="Follow log output continuously."),
    ] = False,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """Print the most recent log lines for a managed daemon process.

    By default the command targets the daemon for the repository inferred
    from the current working directory. Pass --kind supervise_daemon to tail
    the supervisor daemon log instead. Pass --issue <N> to read the per-Issue
    agent output log for one Issue instead of a process log.
    """
    selector_options = _typer_selector_options(ctx, repo=repo, repo_id=repo_id, config=config)
    fmt = output_format_of(output=_enum_value(output), as_json=as_json)
    # 参数来源可区分显式的 ``--kind daemon`` 与省略旗标时的相同默认值。
    kind_source = ctx.get_parameter_source("kind")
    kind_explicit = kind_source is not None and kind_source.name == "COMMANDLINE"
    if issue is not None and kind_explicit:
        return render_cli_error(
            CliError(
                "--issue and --kind are mutually exclusive: --issue reads the per-Issue "
                "agent output log, --kind selects a daemon process log.",
                code=ExitCode.USAGE,
                suggestion="kc logs --issue 1",
            ),
            fmt=fmt,
        )
    return _run_typer_command(
        "logs",
        **selector_options,
        kind=_enum_value(kind),
        lines=lines,
        follow=follow,
        issue=issue,
        kind_explicit=kind_explicit,
        output=_enum_value(output),
        as_json=as_json,
    )


@app.command("supervise", help="Run one post-PR supervisor cycle.")
def review_command(
    ctx: typer.Context,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Preview only.")] = False,
    agent: RunAgentOption = RunAgentChoice.auto,
    max_issues: MaxIssuesOption = None,
    preset: ModelPresetOption = None,
    model: ModelIdOption = None,
    reasoning_effort: ReasoningEffortOption = None,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
    all_repositories: AllRepositoriesOption = False,
) -> int:
    """Run one supervisor review polling cycle."""
    return _run_runner_command(
        ctx,
        command="review",
        dry_run=dry_run,
        agent=agent,
        max_issues=max_issues,
        repo=repo,
        repo_id=repo_id,
        config=config,
        all_repositories=all_repositories,
        preset=preset,
        model=model,
        reasoning_effort=reasoning_effort,
    )


# 注册隐藏兼容命令；主 help 与 schema 只呈现 canonical 名称。
app.command("review", hidden=True)(review_command)


def _run_daemon_command(
    ctx: typer.Context,
    *,
    command: str,
    interval: int | None,
    agent: RunAgentChoice,
    max_issues: int | None,
    repo: str | None,
    repo_id: str | None,
    config: str | None,
    all_repositories: bool,
    concurrency: int | None = None,
    autopilot_override: bool | None = None,
    preset: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
) -> int:
    """Run the implementation daemon or post-PR supervisor daemon."""
    return _run_typer_repository_command(
        ctx,
        command,
        repo=repo,
        repo_id=repo_id,
        config=config,
        interval=interval,
        agent=_enum_value(agent),
        max_issues=max_issues,
        all_repositories=all_repositories,
        concurrency=concurrency,
        autopilot_override=autopilot_override,
        **_typer_preset_options(preset=preset, model=model, reasoning_effort=reasoning_effort),
    )


@daemon_app.callback(invoke_without_command=True)
@daemon_app.command("run")
def daemon_run_command(
    ctx: typer.Context,
    interval: DaemonIntervalOption = None,
    agent: RunAgentOption = RunAgentChoice.auto,
    max_issues: RetiredDaemonMaxIssuesOption = None,
    concurrency: ConcurrencyOption = None,
    autopilot: Annotated[
        bool | None,
        typer.Option(
            "--autopilot/--no-autopilot",
            help=_BACKLOG_AUTO_ADVANCE_OPTION_HELP,
        ),
    ] = None,
    preset: ModelPresetOption = None,
    model: ModelIdOption = None,
    reasoning_effort: ReasoningEffortOption = None,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
    all_repositories: AllRepositoriesOption = False,
) -> None:
    """直接运行 daemon，也可通过显式的 ``run`` 子命令运行。

    默认使用当前已初始化仓库；传入 ``--all`` 时则处理注册表中的所有启用仓库。
    """
    if ctx.invoked_subcommand is not None:
        return
    exit_code = _run_daemon_command(
        ctx,
        command="daemon",
        interval=interval,
        agent=agent,
        max_issues=max_issues,
        repo=repo,
        repo_id=repo_id,
        config=config,
        all_repositories=all_repositories,
        concurrency=concurrency,
        autopilot_override=autopilot,
        preset=preset,
        model=model,
        reasoning_effort=reasoning_effort,
    )
    raise typer.Exit(code=exit_code)


# 保留旧导入名；根命令和 ``run`` 子命令共用同一份选项定义。
daemon_callback = daemon_run_command


@daemon_app.command("status")
def daemon_status_command(
    ctx: typer.Context,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
    all_repositories: AllRepositoriesOption = False,
) -> int:
    """Show running agent and supervisor daemon processes."""
    selector_options = _typer_selector_options(ctx, repo=repo, repo_id=repo_id, config=config)
    return _run_typer_command(
        "daemon",
        daemon_command="status",
        all_repositories=all_repositories,
        output=_enum_value(output),
        as_json=as_json,
        **selector_options,
    )


@daemon_app.command("failures")
def daemon_failures_command(
    *,
    days: Annotated[int, typer.Option(help="Rolling lookback in days.")] = 14,
    since: Annotated[str | None, typer.Option(metavar="YYYY-MM-DD")] = None,
    until: Annotated[str | None, typer.Option(metavar="YYYY-MM-DD")] = None,
    repo: Annotated[str | None, typer.Option(metavar="ID", help="Ledger repository ID.")] = None,
    repeat_threshold: Annotated[
        int, typer.Option(help="Minimum non-completed runs per Issue.")
    ] = 3,
    as_json: Annotated[bool, typer.Option("--json", help="Output structured JSON.")] = False,
) -> int:
    """从本地只读账本诊断 Runner 的失败与阻塞。

    Args:
        days: 相对窗口天数。
        since: UTC 起始日期，包含当天。
        until: UTC 结束日期，包含当天。
        repo: 账本仓库 ID。
        repeat_threshold: Issue 的最少非完成运行次数。
        as_json: 输出结构化 JSON。

    Returns:
        命令退出码。
    """
    return _run_typer_command(
        "daemon",
        daemon_command="failures",
        days=days,
        since=since,
        until=until,
        repo=repo,
        repeat_threshold=repeat_threshold,
        as_json=as_json,
    )


@app.command("supervise-daemon", help="Run the post-PR supervisor continuously.")
def review_daemon_command(
    ctx: typer.Context,
    interval: DaemonIntervalOption = None,
    agent: RunAgentOption = RunAgentChoice.auto,
    max_issues: MaxIssuesOption = None,
    preset: ModelPresetOption = None,
    model: ModelIdOption = None,
    reasoning_effort: ReasoningEffortOption = None,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
    all_repositories: AllRepositoriesOption = False,
) -> int:
    """Run supervisor review continuously.

    Defaults to the current initialized repository; pass --all to target
    every enabled registry entry instead.
    """
    return _run_daemon_command(
        ctx,
        command="review-daemon",
        interval=interval,
        agent=agent,
        max_issues=max_issues,
        repo=repo,
        repo_id=repo_id,
        config=config,
        all_repositories=all_repositories,
        preset=preset,
        model=model,
        reasoning_effort=reasoning_effort,
    )


# 注册隐藏兼容命令；主 help 与 schema 只呈现 canonical 名称。
app.command("review-daemon", hidden=True)(review_daemon_command)


# Re-export the ``_typer_selector_options`` helper so ``daemon_status_command``
# can reach it through the same import path the original ``cli_typer`` module
# exposed.

__all__ = [
    "_run_daemon_command",
    "_run_runner_command",
    "daemon_callback",
    "daemon_run_command",
    "daemon_status_command",
    "review_command",
    "review_daemon_command",
    "run_command",
]
