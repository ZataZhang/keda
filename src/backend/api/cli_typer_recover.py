"""Typer commands for issue recovery.

Holds :func:`recover_command` and :func:`blocked_continue_command`. The
log inspection command lives in :mod:`backend.api.cli_typer_logs` so the
historical ``kc --help`` command order is preserved.
"""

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
    RunAgentChoice,
    RunAgentOption,
    _enum_value,
    _run_typer_repository_command,
    app,
)


@app.command("recover")
def recover_command(
    ctx: typer.Context,
    issue: Annotated[int | None, typer.Option("--issue", help="Issue number to recover.")] = None,
    diagnose: Annotated[
        bool, typer.Option("--diagnose", help="Read-only recovery diagnosis.")
    ] = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Preview a recovery plan without writes.")
    ] = False,
    apply_plan: Annotated[
        str | None, typer.Option("--apply-plan", help="Apply a previously previewed plan.")
    ] = None,
    all_failed: Annotated[
        bool, typer.Option("--all-failed", help="Preview failed issues in this repository.")
    ] = False,
    safe_only: Annotated[
        bool, typer.Option("--safe-only", help="Apply only locally safe steps.")
    ] = False,
    json_output: JsonOutputOption = False,
    branch: Annotated[
        str | None,
        typer.Option("--branch", help="Explicitly confirm the current branch name."),
    ] = None,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """Recover interrupted Issue work, publication or PR supervision."""
    return _run_typer_repository_command(
        ctx,
        "recover",
        repo=repo,
        repo_id=repo_id,
        config=config,
        issue=issue,
        diagnose=diagnose,
        dry_run=dry_run,
        apply_plan=apply_plan,
        all_failed=all_failed,
        safe_only=safe_only,
        as_json=json_output,
        branch=branch,
    )


@app.command("blocked-continue")
def blocked_continue_command(
    ctx: typer.Context,
    issue: Annotated[int, typer.Option("--issue", help="Issue number to continue.")],
    agent: RunAgentOption = RunAgentChoice.auto,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """Resume a blocked Issue after resolving forbidden paths."""
    return _run_typer_repository_command(
        ctx,
        "blocked-continue",
        repo=repo,
        repo_id=repo_id,
        config=config,
        issue=issue,
        agent=_enum_value(agent),
    )


@app.command("handoff")
def handoff_command(
    ctx: typer.Context,
    issue: Annotated[int, typer.Option("--issue", help="Target Issue number.")],
    message: Annotated[
        str,
        typer.Option(
            "--message",
            help="Additional requirement or reassignment instruction for the next handoff.",
        ),
    ],
    agent: RunAgentOption = RunAgentChoice.auto,
    preset: Annotated[
        str | None,
        typer.Option("--preset", help="Optional model preset override for the next handoff."),
    ] = None,
    dry_run: Annotated[
        bool,
        typer.Option("--dry-run", help="Validate and preview without posting to GitHub."),
    ] = False,
    output: OutputOption = OutputFormat.table,
    json_output: JsonOutputOption = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """Record a structured mid-run handoff or reassignment instruction on an Issue."""
    resolved_output = OutputFormat.json.value if json_output else _enum_value(output)
    return _run_typer_repository_command(
        ctx,
        "handoff",
        repo=repo,
        repo_id=repo_id,
        config=config,
        issue=issue,
        message=message,
        agent=_enum_value(agent),
        preset=preset,
        dry_run=dry_run,
        output_format=resolved_output,
    )


__all__ = ["blocked_continue_command", "handoff_command", "recover_command"]
