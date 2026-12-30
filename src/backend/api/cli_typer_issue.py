"""Typer commands under ``kc issue``.

Holds :func:`issue_create_command` (PRD-to-Issue creation) and
:func:`issue_list_command` (cross-repo issue listing with PR linkage).
"""

from __future__ import annotations

from enum import Enum
from typing import Annotated

import typer

from backend.api.cli_typer_app import (
    _HELP_CONTEXT,
    ConfigOption,
    IssueAgentChoice,
    IssueTypeChoice,
    JsonOutputOption,
    ModelIdOption,
    ModelPresetOption,
    OutputFormat,
    OutputOption,
    ReasoningEffortOption,
    RepoIdOption,
    RepoOption,
    _enum_value,
    _run_typer_command,
    _run_typer_repository_command,
    issue_app,
)


class DependencySequence(str, Enum):
    """依赖放行策略。"""

    via_main = "via-main"
    stack = "stack"


def _run_issue_create_command(
    ctx: typer.Context,
    *,
    prd_paths: list[str] | None,
    issue_type: IssueTypeChoice,
    title: str | None,
    ready: bool | None,
    agent: IssueAgentChoice,
    publish_prd: bool | None,
    publish_to_issue_branch: bool,
    include: list[str] | None = None,
    recover_issue: int | None,
    force: bool | None,
    repo: str | None,
    repo_id: str | None,
    config: str | None,
    depends_on: tuple[int, ...] = (),
    depends_on_delivery: tuple[str, ...] = (),
    sequence: str | None = None,
    preset: str | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    output: str | None = None,
    as_json: bool = False,
    from_prompt: str | None = None,
    require_validation: bool = False,
) -> int:
    """Run the shared PRD-to-Issue command."""
    return _run_typer_repository_command(
        ctx,
        "issue create",
        repo=repo,
        repo_id=repo_id,
        config=config,
        prd_paths=prd_paths or [],
        from_prompt=from_prompt,
        require_validation=require_validation,
        type=_enum_value(issue_type),
        title=title,
        preset=preset,
        model=model,
        reasoning_effort=reasoning_effort,
        output=output,
        as_json=as_json,
        ready=ready,
        agent=_enum_value(agent),
        publish_prd=publish_prd,
        publish_to_issue_branch=publish_to_issue_branch,
        include=include,
        recover_issue=recover_issue,
        force=force,
        depends_on=depends_on,
        depends_on_delivery=depends_on_delivery,
        sequence=sequence,
    )


@issue_app.command("create")
def issue_create_command(
    ctx: typer.Context,
    prd_paths: Annotated[
        list[str] | None,
        typer.Argument(help="One or more PRD Markdown files or directories containing PRD files."),
    ] = None,
    from_prompt: Annotated[
        str | None,
        typer.Option(
            "--from-prompt",
            help=(
                "Create one Issue directly from a natural-language requirement, with "
                "no PRD file. Mutually exclusive with the PRD path arguments."
            ),
        ),
    ] = None,
    require_validation: Annotated[
        bool,
        typer.Option(
            "--require-validation",
            help=(
                "With --from-prompt: put an acceptance checklist in the Issue body so "
                "the runner's evidence gate is on."
            ),
        ),
    ] = False,
    issue_type: Annotated[
        IssueTypeChoice,
        typer.Option("--type", help="Issue type label."),
    ] = IssueTypeChoice.feature,
    title: Annotated[
        str | None, typer.Option("--title", help="Override generated issue title.")
    ] = None,
    ready: Annotated[
        bool | None,
        typer.Option("--ready/--no-ready", help="Queue the Issue for a runner (default: on)."),
    ] = None,
    agent: Annotated[
        IssueAgentChoice,
        typer.Option("--agent", help="Optional agent routing label."),
    ] = IssueAgentChoice.auto,
    publish_prd: Annotated[
        bool | None,
        typer.Option(
            "--publish-prd/--no-publish-prd",
            help="Publish before ready (default: issue_branch; configure [agent_runner.prd] publish_strategy for base_branch).",
        ),
    ] = None,
    publish_to_issue_branch: Annotated[
        bool,
        typer.Option(
            "--publish-to-issue-branch",
            help="Explicitly use the isolated Issue branch, overriding the repository strategy.",
        ),
    ] = False,
    include: Annotated[
        list[str] | None,
        typer.Option(
            "--include", help="Repository-relative companion file or directory (repeatable)."
        ),
    ] = None,
    recover_issue: Annotated[
        int | None,
        typer.Option(
            "--recover-issue",
            help="Resume PRD publication for an existing Issue instead of creating one.",
        ),
    ] = None,
    force: Annotated[bool | None, typer.Option("--force", help="Bypass PRD checks.")] = None,
    depends_on_delivery: Annotated[
        list[str] | None,
        typer.Option(
            "--depends-on-delivery",
            help="GitHub Issue URL or restricted alias with optional condition=accepted, released(tag=...), deployed(environment=...,version=...) and custom(name=...,expected=...) (repeatable).",
        ),
    ] = None,
    depends_on: Annotated[
        list[int] | None,
        typer.Option("--depends-on", help="Upstream Issue number (repeatable)."),
    ] = None,
    preset: ModelPresetOption = None,
    model: ModelIdOption = None,
    reasoning_effort: ReasoningEffortOption = None,
    sequence: Annotated[
        DependencySequence | None,
        typer.Option(
            "--sequence",
            help="Dependency strategy (local stack for one local upstream; cross-repo URL defaults to via-main, or explicit stack with one authorized stack-enabled source).",
        ),
    ] = None,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """Create GitHub Issues from PRD files or from a one-sentence requirement."""
    return _run_issue_create_command(
        ctx,
        prd_paths=prd_paths,
        from_prompt=from_prompt,
        require_validation=require_validation,
        issue_type=issue_type,
        title=title,
        ready=ready,
        agent=agent,
        publish_prd=publish_prd,
        publish_to_issue_branch=publish_to_issue_branch,
        include=include,
        recover_issue=recover_issue,
        force=force,
        depends_on=tuple(depends_on or ()),
        depends_on_delivery=tuple(depends_on_delivery or ()),
        sequence=_enum_value(sequence) if sequence is not None else None,
        preset=preset,
        model=model,
        reasoning_effort=reasoning_effort,
        output=_enum_value(output),
        as_json=as_json,
        repo=repo,
        repo_id=repo_id,
        config=config,
    )


@issue_app.command("list", context_settings=_HELP_CONTEXT)
def issue_list_command(
    ctx: typer.Context,
    repo: Annotated[str | None, typer.Option("--repo", help="Target repository path.")] = None,
    repo_id: Annotated[
        str | None, typer.Option("--repo-id", help="Target configured repository ID.")
    ] = None,
    all_registered: Annotated[
        bool,
        typer.Option(
            "--all-registered",
            help="Force multi-repository scan even when cwd is a KedaCode project repo.",
        ),
    ] = False,
    state: Annotated[
        str, typer.Option("--state", help="Issue state filter: open|closed|all.")
    ] = "all",
    label: Annotated[
        str | None,
        typer.Option("--label", help="Only show Issues carrying this label."),
    ] = None,
    with_pr: Annotated[
        bool, typer.Option("--with-pr", help="Only show Issues with at least one PR.")
    ] = False,
    without_pr: Annotated[
        bool, typer.Option("--without-pr", help="Only show Issues with no PRs.")
    ] = False,
    limit: Annotated[
        int,
        typer.Option("--limit", help="Maximum Issues per repository (default: 100)."),
    ] = 100,
    output: Annotated[
        OutputFormat,
        typer.Option("--output", help="Render format: table|json."),
    ] = OutputFormat.table,
    as_json: JsonOutputOption = False,
) -> int:
    """List Issues with linked Pull Request status."""
    context_values = ctx.obj or {}
    effective_repo = repo if repo is not None else context_values.get("repo")
    effective_repo_id = repo_id if repo_id is not None else context_values.get("repo_id")
    return _run_typer_command(
        "issue list",
        repo=effective_repo,
        repo_id=effective_repo_id,
        config=None,
        all_registered=all_registered,
        state=state,
        label=label,
        with_pr=with_pr,
        without_pr=without_pr,
        limit=limit,
        output=_enum_value(output),
        as_json=as_json,
    )


__all__ = ["_run_issue_create_command", "issue_create_command", "issue_list_command"]


issue_dependencies_app = typer.Typer(help="Manage Issue dependencies.", no_args_is_help=True)
issue_app.add_typer(issue_dependencies_app, name="dependencies")


@issue_dependencies_app.command(
    "set",
    help="Set dependencies, publish the linked PRD and re-evaluate readiness; refuses active tasks.",
)
def issue_dependencies_set_command(
    ctx: typer.Context,
    issue_number: Annotated[int, typer.Argument(min=1, help="Target Issue number.")],
    clear_deliveries: Annotated[
        bool,
        typer.Option(
            "--clear-deliveries",
            help="Explicitly remove current delivery references before setting the new list.",
        ),
    ] = False,
    depends_on_delivery: Annotated[
        list[str] | None,
        typer.Option(
            "--depends-on-delivery",
            help="GitHub Issue URL or restricted alias with optional condition=accepted, released(tag=...), deployed(environment=...,version=...) and custom(name=...,expected=...) (repeatable).",
        ),
    ] = None,
    depends_on: Annotated[
        list[int] | None,
        typer.Option("--depends-on", min=1, help="Replace upstream Issues (repeatable)."),
    ] = None,
    sequence: Annotated[
        DependencySequence | None,
        typer.Option(
            "--sequence",
            help="Dependency strategy (local stack for one local upstream; cross-repo URL defaults to via-main, or explicit stack with one authorized stack-enabled source).",
        ),
    ] = None,
    output: OutputOption = OutputFormat.table,
    as_json: JsonOutputOption = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """修改依赖、发布关联 PRD 并重新判定排队状态；拒绝活动任务。"""
    return _run_typer_repository_command(
        ctx,
        "issue dependencies set",
        repo=repo,
        repo_id=repo_id,
        config=config,
        issue_number=issue_number,
        depends_on=depends_on,
        depends_on_delivery=depends_on_delivery,
        clear_deliveries=clear_deliveries,
        sequence=_enum_value(sequence) if sequence is not None else None,
        output=_enum_value(output),
        as_json=as_json,
    )
