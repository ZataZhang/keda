"""Typer commands for local loop memory and its independent worker."""

from __future__ import annotations

from typing import Annotated

import typer

from backend.api.cli_typer_app import (
    JsonOutputOption,
    RepoIdOption,
    RepoOption,
    _run_typer_command,
    memory_app,
    memory_worker_app,
)


@memory_app.command("list")
def memory_list_command(
    repo_id: RepoIdOption = None, repo: RepoOption = None, as_json: JsonOutputOption = False
) -> int:
    """列出当前仓库已绑定的工作流记忆来源。"""
    return _run_typer_command("memory list", repo_id=repo_id, repo=repo, as_json=as_json)


@memory_app.command("history")
def memory_history_command(
    memory_id: str,
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """查看指定版本条目的调用历史。"""
    return _run_typer_command(
        "memory history", memory_id=memory_id, repo_id=repo_id, repo=repo, as_json=as_json
    )


@memory_app.command("show")
def memory_show_command(
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    workflow: Annotated[str | None, typer.Option("--workflow")] = None,
    run: Annotated[str | None, typer.Option("--run")] = None,
    loop: Annotated[str | None, typer.Option("--loop", help="Loop identifier.")] = None,
    as_json: JsonOutputOption = False,
) -> int:
    """查看指定工作流、运行或 Loop 的记忆。省略选择器时保留本地 Loop 与旧项目清单。"""
    return _run_typer_command(
        "memory show",
        repo_id=repo_id,
        repo=repo,
        loop=loop,
        workflow=workflow,
        run=run,
        as_json=as_json,
    )


@memory_app.command("update")
def memory_update_command(
    loop: Annotated[str, typer.Option("--loop", help="Loop identifier.")],
    entry: Annotated[str, typer.Option("--entry", help="Memory entry identifier.")],
    expected_revision: Annotated[int, typer.Option("--expected-revision", min=0)],
    text: Annotated[str, typer.Option("--text", help="Corrected memory text.")],
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """Correct one loop memory entry with revision protection."""
    return _run_typer_command(
        "memory update",
        loop=loop,
        entry=entry,
        expected_revision=expected_revision,
        text=text,
        repo_id=repo_id,
        repo=repo,
        as_json=as_json,
    )


@memory_app.command("disable")
def memory_disable_command(
    loop: Annotated[str, typer.Option("--loop", help="Loop identifier.")],
    entry: Annotated[str, typer.Option("--entry", help="Memory entry identifier.")],
    expected_revision: Annotated[int, typer.Option("--expected-revision", min=0)],
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """Disable one loop memory entry."""
    return _run_typer_command(
        "memory disable",
        loop=loop,
        entry=entry,
        expected_revision=expected_revision,
        repo_id=repo_id,
        repo=repo,
        as_json=as_json,
    )


@memory_app.command("delete")
def memory_delete_command(
    loop: Annotated[str, typer.Option("--loop", help="Loop identifier.")],
    entry: Annotated[str, typer.Option("--entry", help="Memory entry identifier.")],
    expected_revision: Annotated[int, typer.Option("--expected-revision", min=0)],
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """Logically delete an entry and suppress source replay."""
    return _run_typer_command(
        "memory delete",
        loop=loop,
        entry=entry,
        expected_revision=expected_revision,
        repo_id=repo_id,
        repo=repo,
        as_json=as_json,
    )


@memory_app.command("set")
def memory_set_command(
    loop: Annotated[str, typer.Option("--loop", help="Loop identifier.")],
    expected_revision: Annotated[int, typer.Option("--expected-revision", min=0)],
    learning_enabled: Annotated[
        bool | None, typer.Option("--learning-enabled/--no-learning-enabled")
    ] = None,
    use_enabled: Annotated[bool | None, typer.Option("--use-enabled/--no-use-enabled")] = None,
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """Change learning and memory use switches independently."""
    return _run_typer_command(
        "memory set",
        loop=loop,
        expected_revision=expected_revision,
        learning_enabled=learning_enabled,
        use_enabled=use_enabled,
        repo_id=repo_id,
        repo=repo,
        as_json=as_json,
    )


@memory_app.command("note")
def memory_note_command(
    text: Annotated[str, typer.Option("--text", help="Short sourced observation.")],
    run: Annotated[str | None, typer.Option("--run", help="Registered run ID.")] = None,
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """Save an optional sourced note for the active or historical run."""
    return _run_typer_command(
        "memory note", text=text, run=run, repo_id=repo_id, repo=repo, as_json=as_json
    )


@memory_app.command("process")
def memory_process_command(
    once: Annotated[
        bool,
        typer.Option("--once", help="Process one queued or explicitly deferred job."),
    ] = False,
    repo_id: RepoIdOption = None,
    repo: RepoOption = None,
    as_json: JsonOutputOption = False,
) -> int:
    """Process one queued or explicitly deferred memory job and exit."""
    return _run_typer_command(
        "memory process", once=once, repo_id=repo_id, repo=repo, as_json=as_json
    )


@memory_worker_app.command("start")
def memory_worker_start_command(as_json: JsonOutputOption = False) -> int:
    """Start the single local memory worker process."""
    return _run_typer_command("memory worker start", as_json=as_json)


@memory_worker_app.command("status")
def memory_worker_status_command(as_json: JsonOutputOption = False) -> int:
    """Show the single local memory worker status."""
    return _run_typer_command("memory worker status", as_json=as_json)


@memory_worker_app.command("stop")
def memory_worker_stop_command(as_json: JsonOutputOption = False) -> int:
    """Stop the single local memory worker process."""
    return _run_typer_command("memory worker stop", as_json=as_json)


@memory_worker_app.command("run", hidden=True)
def memory_worker_run_command() -> int:
    """Internal worker child entry point."""
    return _run_typer_command("memory worker run", as_json=True)


__all__ = [
    "memory_delete_command",
    "memory_disable_command",
    "memory_note_command",
    "memory_process_command",
    "memory_set_command",
    "memory_show_command",
    "memory_update_command",
    "memory_worker_run_command",
    "memory_worker_start_command",
    "memory_worker_status_command",
    "memory_worker_stop_command",
]
