"""Loop scheduling daemon.

A long-running process that polls the loop state store on a configurable
interval, fires any loops that are due, and updates the next fire time.
The implementation mirrors the survival pattern of
:mod:`backend.core.use_cases.run_agent_daemon`: an exception in any one
fire is logged but does not stop the daemon.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from backend.core.shared.interfaces.loop_scheduler import (
    ILoopClock,
    ILoopStateStore,
)
from backend.core.shared.models.loop import LoopFireResult, LoopManager, LoopTask
from backend.core.use_cases.loop_scheduler import list_due_tasks

_logger = logging.getLogger(__name__)


def resolve_loop_memory_enabled(
    task: LoopTask,
    memory_enabled_resolver: Callable[[LoopTask], bool] | None,
) -> bool:
    """读取 loop 所属仓库的 memory 总开关。"""
    return memory_enabled_resolver(task) if memory_enabled_resolver is not None else True


def _run_daemon_tick(
    *,
    state_store: ILoopStateStore,
    fire_task: Callable[[LoopTask], LoopFireResult],
    clock: ILoopClock,
) -> list[tuple[str, str]]:
    """Run a single daemon pass and fire all due tasks.

    Args:
        state_store: Loop state store.
        fire_task: Callback that executes one registered loop.
        clock: Wall-clock abstraction.

    Returns:
        A list of ``(loop_id, status)`` pairs reporting the outcome of
        each fire attempted in this pass.
    """
    state_store.load()
    tasks = state_store.list_tasks()
    due_tasks = [
        task
        for task in list_due_tasks(tasks, clock=clock)
        if task.managed_by == LoopManager.LOOP_DAEMON.value
    ]
    if not due_tasks:
        return []
    outcomes: list[tuple[str, str]] = []
    for task in due_tasks:
        try:
            result = fire_task(task)
            outcomes.append((task.id, result.status.value))
        except Exception as exc:  # noqa: BLE001 - daemon must survive.
            _logger.error(
                "Loop '%s' fire failed and will be retried next pass: %s",
                task.id,
                exc,
            )
            outcomes.append((task.id, f"error: {exc}"))
    return outcomes


def run_loop_daemon(
    *,
    state_store: ILoopStateStore,
    fire_task: Callable[[LoopTask], LoopFireResult],
    clock: ILoopClock,
    interval: int,
    dry_run: bool = False,
    max_passes: int | None = None,
) -> None:
    """Run the loop scheduling daemon until interrupted.

    Args:
        state_store: Loop state store.
        fire_task: Callback that executes one registered loop.
        clock: Wall-clock abstraction.
        interval: Seconds between polling passes.
        dry_run: When True, never write to disk or call GitHub.
        max_passes: Stop after this many passes (used by tests and the
            ``--once`` integration path). ``None`` means run forever.
    """
    if interval <= 0:
        raise ValueError("Daemon interval must be positive.")
    passes_completed = 0
    while True:
        try:
            outcomes = _run_daemon_tick(
                state_store=state_store,
                fire_task=fire_task,
                clock=clock,
            )
        except Exception as exc:  # noqa: BLE001 - daemon must survive.
            _logger.error(
                "Loop daemon pass raised; continuing after backoff: %s",
                exc,
                exc_info=True,
            )
            outcomes = []
        if outcomes:
            _logger.info("Loop daemon pass: %s", ", ".join(f"{i}={s}" for i, s in outcomes))
        passes_completed += 1
        if max_passes is not None and passes_completed >= max_passes:
            return
        if dry_run and max_passes is None:
            # In dry-run mode, only inspect once so the operator gets a
            # quick sanity-check before falling back to running the
            # real daemon.
            return
        _logger.info("Loop daemon sleeping for %d seconds.", interval)
        clock.sleep_seconds(interval)
