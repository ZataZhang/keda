"""Command handlers for local loop memory."""

from __future__ import annotations

import os
import signal
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.shared.interfaces.loop_memory import ILoopMemoryStore, LoopMemoryScope
from backend.core.shared.interfaces.runner_console import RunnerProcessKind
from backend.core.use_cases.agent_runner_factory import (
    create_console_store,
    create_content_generator,
    create_loop_state_store,
    create_process_runner,
    create_process_supervisor,
    load_fresh_agent_runner_settings,
    resolve_project_root_path,
    resolve_repository_targets,
    resolve_repository_targets_with_diagnostics,
)
from backend.core.use_cases.loop_memory import (
    MemoryEntryNotFoundError,
    MemoryRevisionConflictError,
    loop_memory_view_payload,
    repository_identity_for_path,
    revise_loop_memory_entry,
    save_loop_memory_note,
    update_loop_memory_settings,
)
from backend.core.use_cases.loop_memory_worker import (
    LoopMemoryWorkerOptions,
    process_one_loop_memory_job,
)
from backend.core.use_cases.loop_memory_worker_process import run_loop_memory_worker_forever

_GLOBAL_REPO_ID = "__global__"


def run_memory_command(ctx: ParsedCommandContext) -> int:
    """Dispatch ``kc memory`` commands through core memory use cases."""
    command = ctx.parsed.command
    if command == "memory worker run":
        _run_worker_forever()
        return 0
    if command == "memory worker status":
        return _worker_status(ctx)
    if command == "memory worker start":
        return _worker_start(ctx)
    if command == "memory worker stop":
        return _worker_stop(ctx)
    if command == "memory process":
        return _process_once(ctx)

    workflow_id = getattr(ctx.parsed, "workflow", None)
    run_id = getattr(ctx.parsed, "run", None)
    if command in {"memory list", "memory history"} or (
        command == "memory show" and (workflow_id is not None or run_id is not None)
    ):
        from backend.core.use_cases.agent_runner_factory import create_workflow_run_store
        from backend.core.use_cases.workflow_memory import memory_inventory

        targets = _resolve_selected_contexts(ctx)
        if (
            len(targets) != 1
            or sum(
                value is not None
                for value in (workflow_id, run_id, getattr(ctx.parsed, "loop", None))
            )
            > 1
        ):
            raise CliError(
                "请选择一个仓库，--run、--loop 与 --workflow 互斥。", code=ExitCode.USAGE
            )
        selected_store = create_workflow_run_store()
        repo_id = targets[0].repo_id
        if run_id is not None:
            selected_run = selected_store.get_run(run_id)
            if selected_run is None or selected_run.repository_id != repo_id:
                raise CliError("当前仓库没有该运行。", code=ExitCode.NOT_FOUND)
        payload = memory_inventory(
            selected_store,
            repo_id,
            targets[0].repo_path,
            run_id=run_id,
            workflow_id=workflow_id,
            memory_id=getattr(ctx.parsed, "memory_id", None),
        )
        emit(payload, fmt=ctx.output_format, human_renderer=lambda: _render_inventory(payload))
        return 0

    store = create_console_store()
    loop_state_store = create_loop_state_store()
    loop_state_store.load()
    contexts = _resolve_selected_contexts(ctx)
    if command == "memory note":
        return _save_note(ctx, store, contexts)
    if len(contexts) != 1:
        raise CliError("A memory command must select exactly one repository.", code=ExitCode.USAGE)
    context = contexts[0]
    tasks = [task for task in loop_state_store.list_tasks() if task.repo_id == context.repo_id]
    selected_loop_id = getattr(ctx.parsed, "loop", None)
    if command == "memory show":
        return _show_memory(ctx, store, context, tasks, selected_loop_id)
    loop_task = next((task for task in tasks if task.id == selected_loop_id), None)
    if loop_task is None:
        raise CliError(
            f"Loop '{selected_loop_id}' is not registered for repository '{context.repo_id}'.",
            code=ExitCode.NOT_FOUND,
        )
    view = _ensure_loop_view(store, context.repo_id, context.repo_path, loop_task)
    expected_revision = int(ctx.parsed.expected_revision)
    try:
        if command in {"memory update", "memory disable", "memory delete"}:
            action = {
                "memory update": "update",
                "memory disable": "disable",
                "memory delete": "delete",
            }[command]
            updated_revision = revise_loop_memory_entry(
                store=store,
                repository_identity=view.scope.repository_identity,
                scope_id=view.scope.scope_id,
                entry_id=ctx.parsed.entry,
                expected_revision=expected_revision,
                action=action,
                text=getattr(ctx.parsed, "text", None),
            )
            payload = {"loop_id": loop_task.id, "revision": updated_revision.revision}
        elif command == "memory set":
            updated_scope = update_loop_memory_settings(
                store=store,
                repository_identity=view.scope.repository_identity,
                scope_id=view.scope.scope_id,
                expected_revision=expected_revision,
                learning_enabled=ctx.parsed.learning_enabled,
                use_enabled=ctx.parsed.use_enabled,
            )
            payload = {"loop_id": loop_task.id, "settings": asdict(updated_scope)}
        else:
            raise CliError(f"Unsupported memory command: {command}", code=ExitCode.USAGE)
    except MemoryRevisionConflictError as exc:
        raise CliError(str(exc), code=ExitCode.CONFLICT) from exc
    except MemoryEntryNotFoundError as exc:
        raise CliError(str(exc), code=ExitCode.NOT_FOUND) from exc
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _resolve_selected_contexts(ctx: ParsedCommandContext):
    """Resolve one user-selected repository from registered settings or cwd."""
    try:
        return resolve_repository_targets(
            ctx.runner_settings,
            repo_id=ctx.repo_id,
            repo_path_override=ctx.repo_override,
            fallback_path=str(Path.cwd()),
        )
    except ValueError as exc:
        raise CliError(str(exc), code=ExitCode.NOT_FOUND) from exc


def _ensure_loop_view(
    store: ILoopMemoryStore,
    repo_id: str,
    repo_path: Path,
    loop_task,
):
    """Ensure the loop's canonical SQLite scope exists and return its view."""
    scope = store.ensure_loop_memory_scope(
        LoopMemoryScope(
            repository_identity=repository_identity_for_path(str(repo_path)),
            repo_id=repo_id,
            scope_id=loop_task.memory_scope_id,
            loop_id=loop_task.id,
            created_at=loop_task.created_at,
            updated_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
    )
    view = store.get_loop_memory_view(
        repository_identity=scope.repository_identity,
        scope_id=scope.scope_id,
    )
    if view is None:
        raise RuntimeError("Loop memory scope could not be read after creation.")
    return view


def _show_memory(ctx: ParsedCommandContext, store, context, tasks, loop_id: str | None) -> int:
    """Show one loop snapshot or inventory all loops and legacy project assets."""
    if loop_id is not None:
        task = next((candidate for candidate in tasks if candidate.id == loop_id), None)
        if task is None:
            raise CliError(
                f"Loop '{loop_id}' is not registered for repository '{context.repo_id}'.",
                code=ExitCode.NOT_FOUND,
            )
        payload = _view_payload(_ensure_loop_view(store, context.repo_id, context.repo_path, task))
    else:
        loop_views = [
            _view_payload(_ensure_loop_view(store, context.repo_id, context.repo_path, task))
            for task in tasks
        ]
        payload = {
            "repository_id": context.repo_id,
            "memory_scope": "local",
            "loop_memories": loop_views,
            "legacy_memory": _legacy_memory_inventory(context.config.memory),
            "ordinary_task_auto_learning": False,
        }
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _render_inventory(payload: dict) -> None:
    """显示可复制的标识和送达证据。"""
    if not payload["history"]:
        print("暂无绑定记录，旧运行的送达情况未知。")
    for row in payload["history"]:
        print(
            f"{row['workflow_id']} · {row['run_id']} · {row['node_id'] or ', '.join(row['nodes'])}"
        )
        print(f"  版本 {row['version']} · 调用 {row['invocation_id'] or '未知'}")
        for section in row["sections"]:
            print(
                f"  {section['memory_id']} · {section['status']} · 约 {section['estimated_tokens']} Tokens"
            )


def _view_payload(view) -> dict[str, object]:
    """序列化 Console 与 CLI 共用的安全记忆视图。"""
    return loop_memory_view_payload(view, worker_status=_global_worker_status())


def _legacy_memory_inventory(memory_config) -> dict[str, object]:
    """List existing project memory and draft filenames without editing them."""
    base_directory = Path(memory_config.base_dir).expanduser()
    drafts_directory = Path(memory_config.skill_drafts_dir).expanduser()
    return {
        "base_dir_exists": base_directory.is_dir(),
        "base_files": sorted(path.name for path in base_directory.glob("*.md"))
        if base_directory.is_dir()
        else [],
        "skill_drafts_dir_exists": drafts_directory.is_dir(),
        "candidate_files": sorted(path.name for path in drafts_directory.glob("*.md"))
        if drafts_directory.is_dir()
        else [],
        "automatic_promotion": False,
    }


def _save_note(ctx: ParsedCommandContext, store: ILoopMemoryStore, contexts) -> int:
    """Save an optional note only for a run registered to the selected repository."""
    run_id = getattr(ctx.parsed, "run", None) or os.environ.get("KC_RUN_ID")
    repo_id = ctx.repo_id or os.environ.get("KC_REPO_ID")
    if not run_id or not repo_id:
        raise CliError(
            "memory note requires a registered run and repository; pass --run/--repo-id or inherit KC_RUN_ID/KC_REPO_ID.",
            code=ExitCode.USAGE,
        )
    if len(contexts) != 1 or contexts[0].repo_id != repo_id:
        raise CliError(
            "The selected repository does not match KC_REPO_ID.", code=ExitCode.PERMISSION
        )
    try:
        cursor = save_loop_memory_note(
            store=store,
            repo_id=repo_id,
            run_id=run_id,
            text=ctx.parsed.text,
        )
    except ValueError as exc:
        raise CliError(str(exc), code=ExitCode.PERMISSION) from exc
    payload = {"run_id": run_id, "repository_id": repo_id, "event_cursor": cursor}
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _process_once(ctx: ParsedCommandContext) -> int:
    """Process one queued job without creating a persistent background process."""
    if not getattr(ctx.parsed, "once", False):
        raise CliError("memory process requires --once.", code=ExitCode.USAGE)
    if ctx.repo_id or ctx.repo_override:
        contexts = _resolve_selected_contexts(ctx)
    else:
        contexts, _failures = resolve_repository_targets_with_diagnostics(ctx.runner_settings)
    configs_by_repo = {
        context.repo_id: context.config for context in contexts if context.config.memory.enabled
    }
    process_runner = ctx.process_runner

    def generate(config, prompt):
        """Use the configured read-only candidate from the selected repository."""
        return create_content_generator(process_runner, config=config).generate_loop_memory(prompt)

    result = process_one_loop_memory_job(
        store=create_console_store(),
        configs_by_repo=configs_by_repo,
        generate=generate,
        options=LoopMemoryWorkerOptions(
            repo_id=(
                contexts[0].repo_id if (ctx.repo_id or ctx.repo_override) and contexts else None
            ),
            retry_deferred=True,
        ),
    )
    payload = {"result": result, "processed_at": datetime.now(UTC).isoformat()}
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _worker_status(ctx: ParsedCommandContext) -> int:
    """Report the registered global memory worker process."""
    records = _global_worker_records()
    payload = {
        "worker": asdict(records[0]) if records else None,
        "status": records[0].status if records else "stopped",
        "global_scope": True,
    }
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _worker_start(ctx: ParsedCommandContext) -> int:
    """Start one global worker through the existing process supervisor."""
    if sys.platform == "win32":
        raise CliError(
            "A persistent memory worker is not supported on Windows; use kc memory process --once.",
            code=ExitCode.PERMISSION,
        )
    supervisor = create_process_supervisor()
    settings = ctx.runner_settings
    command = (*settings.console.runner_command, "memory", "worker", "run")
    record = supervisor.spawn_unique(
        repo_id=_GLOBAL_REPO_ID,
        kind=RunnerProcessKind.MEMORY_WORKER,
        argv=command,
        cwd=resolve_project_root_path(),
    )
    payload = {
        "started": record.status == "running",
        "status": record.status,
        "process_id": record.process_id,
        "global_scope": True,
    }
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _worker_stop(ctx: ParsedCommandContext) -> int:
    """Stop only the registered global worker, preserving pending jobs."""
    supervisor = create_process_supervisor()
    running = next(
        (record for record in _global_worker_records(supervisor) if record.status == "running"),
        None,
    )
    if running is None:
        payload = {"stopped": False, "status": "stopped"}
    else:
        stopped = supervisor.stop(
            running.process_id,
            timeout_seconds=ctx.runner_settings.console.stop_timeout_seconds,
        )
        payload = {"stopped": True, "status": stopped.status, "process_id": stopped.process_id}
    emit(payload, fmt=ctx.output_format, human_renderer=lambda: print(payload))
    return 0


def _global_worker_records(supervisor=None):
    """List only the reserved global worker record."""
    process_supervisor = supervisor or create_process_supervisor()
    return [
        record
        for record in process_supervisor.list_processes()
        if record.repo_id == _GLOBAL_REPO_ID
        and getattr(record.kind, "value", record.kind) == RunnerProcessKind.MEMORY_WORKER.value
    ]


def _global_worker_status() -> str:
    """Return the live process supervisor state for management views."""
    records = _global_worker_records()
    return records[0].status if records else "stopped"


def _run_worker_forever() -> None:
    """Reload enabled repository configuration between serialized job attempts."""
    store = create_console_store()
    process_runner = create_process_runner()

    def stop_worker(signum, _frame) -> None:
        """回收本 worker 正在运行的模型子进程后退出。"""
        if not process_runner.terminate_memory_worker_children():
            print("Memory worker could not confirm every generation child exited.", file=sys.stderr)
        raise SystemExit(128 + signum)

    def load_configs():
        """Resolve the current enabled repository set without failing other repositories."""
        settings = load_fresh_agent_runner_settings()
        contexts, _failures = resolve_repository_targets_with_diagnostics(settings)
        return {
            context.repo_id: context.config for context in contexts if context.config.memory.enabled
        }

    def generate(config, prompt):
        """Use a per-repository configuration and the constrained worker generator."""
        return create_content_generator(process_runner, config=config).generate_loop_memory(prompt)

    previous_sigterm_handler = signal.signal(signal.SIGTERM, stop_worker)
    try:
        run_loop_memory_worker_forever(store=store, load_configs=load_configs, generate=generate)
    finally:
        signal.signal(signal.SIGTERM, previous_sigterm_handler)


__all__ = ["run_memory_command"]
