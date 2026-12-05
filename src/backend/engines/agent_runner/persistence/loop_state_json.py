"""JSON-backed loop state store.

Stores the registered loops in ``<local state directory>/loop-state.json`` so that
the schedule metadata is operator-scoped (not repository-scoped) and easy to
inspect. The file is read once and cached in memory; mutations re-serialize the full
file atomically via ``os.replace`` so concurrent readers never observe a partial
write.

All filesystem I/O is explicit ``encoding="utf-8"`` and the file is written
with restrictive permissions (``0o600``) because the file is operator-scoped
and may contain personal scheduling metadata.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.shared.interfaces.loop_memory import LoopMemoryOccurrence
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.models import product_identity
from backend.core.shared.models.loop import (
    LoopManager,
    LoopOutput,
    LoopSchedule,
    LoopScheduleKind,
    LoopTask,
)
from backend.infrastructure.file_lock import file_lock


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------


_LOOP_STATE_FILENAME = "loop-state.json"
"""状态目录下的 loop 状态文件名。"""


def resolve_loop_state_path() -> Path:
    """Return the canonical location of the loop state file."""
    return product_identity.state_home() / _LOOP_STATE_FILENAME


# ---------------------------------------------------------------------------
# Serialization helpers
# ---------------------------------------------------------------------------


def _task_from_dict(payload: dict[str, Any]) -> LoopTask:
    """Decode a single task entry from the on-disk JSON format."""
    schedule_payload = payload.get("schedule", {})
    schedule_kind = LoopScheduleKind(schedule_payload.get("kind", "cron"))
    schedule = LoopSchedule(
        kind=schedule_kind,
        expression=str(schedule_payload.get("expression", "")),
    )
    recipe_path_text = payload.get("recipe_path", "")
    recipe_path = Path(recipe_path_text) if recipe_path_text else Path()
    labels_payload = payload.get("labels") or ()
    loop_id = str(payload.get("id", ""))
    repo_id = str(payload.get("repo_id", ""))
    created_at = str(payload.get("created_at", ""))
    scope_seed = f"{repo_id}:{loop_id}:{created_at}"
    memory_scope_id = str(
        payload.get("memory_scope_id")
        or uuid.uuid5(uuid.NAMESPACE_URL, f"kedacode-loop-memory:{scope_seed}")
    )
    return LoopTask(
        id=loop_id,
        recipe_path=recipe_path,
        repo_id=repo_id,
        schedule=schedule,
        enabled=bool(payload.get("enabled", True)),
        created_at=created_at,
        last_fire_at=payload.get("last_fire_at"),
        next_fire_at=payload.get("next_fire_at"),
        fire_count=int(payload.get("fire_count", 0)),
        last_error=payload.get("last_error"),
        priority=str(payload.get("priority", "P2")),
        slug=payload.get("slug"),
        issue_type=str(payload.get("issue_type", "feature")),
        agent=str(payload.get("agent", "auto")),
        labels=tuple(str(label) for label in labels_payload),
        publish_prd=bool(payload.get("publish_prd", True)),
        queue_ready=bool(payload.get("queue_ready", True)),
        run_now=bool(payload.get("run_now", False)),
        pre_command=payload.get("pre_command"),
        timezone_name=payload.get("timezone_name"),
        managed_by=str(payload.get("managed_by", LoopManager.LOOP_DAEMON.value)),
        skip_when=payload.get("skip_when"),
        output=str(payload.get("output", LoopOutput.PRD.value)),
        last_skip_reason=payload.get("last_skip_reason"),
        memory_scope_id=memory_scope_id,
    )


def _task_to_dict(task: LoopTask) -> dict[str, Any]:
    """Serialize a loop task into the on-disk JSON format."""
    return {
        "id": task.id,
        "recipe_path": str(task.recipe_path),
        "repo_id": task.repo_id,
        "schedule": {
            "kind": task.schedule.kind.value,
            "expression": task.schedule.expression,
        },
        "enabled": task.enabled,
        "created_at": task.created_at,
        "last_fire_at": task.last_fire_at,
        "next_fire_at": task.next_fire_at,
        "fire_count": task.fire_count,
        "last_error": task.last_error,
        "priority": task.priority,
        "slug": task.slug,
        "issue_type": task.issue_type,
        "agent": task.agent,
        "labels": list(task.labels),
        "publish_prd": task.publish_prd,
        "queue_ready": task.queue_ready,
        "run_now": task.run_now,
        "pre_command": task.pre_command,
        "timezone_name": task.timezone_name,
        "managed_by": task.managed_by,
        "skip_when": task.skip_when,
        "output": task.output,
        "last_skip_reason": task.last_skip_reason,
        "memory_scope_id": task.memory_scope_id,
    }


# ---------------------------------------------------------------------------
# Implementation
# ---------------------------------------------------------------------------


class JsonLoopStateStore(ILoopStateStore):
    """Persist loops to a JSON file under ``<local state directory>/loop-state.json``.

    The store keeps an in-memory cache that is lazily populated on first
    access and refreshed by :meth:`load`. 写入（upsert / delete）持有旁路
    ``.lock`` 文件的跨进程锁，并在持锁后重新读盘再合并，所以 loop-daemon 与
    普通 daemon 同时推进各自的 loop 也不会互相覆盖对方的更新。
    """

    def __init__(self, state_path: Path | None = None) -> None:
        """初始化 loop 状态存储。

        Args:
            state_path: 状态文件路径，省略时使用默认位置。
        """
        self._state_path: Path = (state_path or resolve_loop_state_path()).resolve()
        self._tasks_by_id: dict[str, LoopTask] = {}
        self._occurrences_by_issue: dict[tuple[str, int], LoopMemoryOccurrence] = {}
        self._loaded: bool = False

    @property
    def state_path(self) -> Path:
        """Return the on-disk path this store writes to."""
        return self._state_path

    def load(self) -> None:
        """Refresh the in-memory cache from disk.

        Missing files are treated as an empty state. Files with malformed
        JSON raise ``ValueError`` so the CLI surfaces the corruption rather
        than silently discarding the user's loops.
        """
        if not self._state_path.exists():
            self._tasks_by_id = {}
            self._loaded = True
            return
        with open(self._state_path, encoding="utf-8") as state_file:
            payload = json.load(state_file)
        if not isinstance(payload, dict):
            raise ValueError(f"Loop state file {self._state_path} is not a JSON object.")
        raw_tasks = payload.get("tasks", [])
        if not isinstance(raw_tasks, list):
            raise ValueError(f"Loop state file {self._state_path} has non-list 'tasks'.")
        tasks: dict[str, LoopTask] = {}
        for raw_task in raw_tasks:
            if not isinstance(raw_task, dict):
                continue
            try:
                task = _task_from_dict(raw_task)
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(
                    f"Loop state file {self._state_path} contains an invalid task entry: {exc}"
                ) from exc
            if task.id:
                tasks[task.id] = task
        raw_occurrences = payload.get("memory_occurrences", [])
        occurrences: dict[tuple[str, int], LoopMemoryOccurrence] = {}
        if isinstance(raw_occurrences, list):
            for raw_occurrence in raw_occurrences:
                if not isinstance(raw_occurrence, dict):
                    continue
                try:
                    occurrence = LoopMemoryOccurrence(
                        occurrence_id=str(raw_occurrence["occurrence_id"]),
                        repo_id=str(raw_occurrence["repo_id"]),
                        issue_number=int(raw_occurrence["issue_number"]),
                        issue_url=str(raw_occurrence["issue_url"]),
                        loop_id=str(raw_occurrence["loop_id"]),
                        scope_id=str(raw_occurrence["scope_id"]),
                        repository_identity=str(raw_occurrence["repository_identity"]),
                        parameters_hash=str(raw_occurrence.get("parameters_hash", "")),
                        created_at=str(raw_occurrence["created_at"]),
                    )
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError(
                        f"Loop state file {self._state_path} contains an invalid memory "
                        f"occurrence: {exc}"
                    ) from exc
                occurrences[(occurrence.repo_id, occurrence.issue_number)] = occurrence
        self._tasks_by_id = tasks
        self._occurrences_by_issue = occurrences
        self._loaded = True

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self.load()

    def list_tasks(self) -> list[LoopTask]:
        """Return all registered tasks sorted by id for stable output."""
        self._ensure_loaded()
        return [self._tasks_by_id[task_id] for task_id in sorted(self._tasks_by_id)]

    def get_task(self, loop_id: str) -> LoopTask | None:
        """Return the task with the given id or ``None`` if missing."""
        self._ensure_loaded()
        return self._tasks_by_id.get(loop_id)

    def record_loop_memory_occurrence(self, occurrence: LoopMemoryOccurrence) -> None:
        """在 loop 状态中持久化 issue 与 scope 的精确绑定。"""
        with self._write_lock():
            self.load()
            occurrence_key = (occurrence.repo_id, occurrence.issue_number)
            existing_occurrence = self._occurrences_by_issue.get(occurrence_key)
            if existing_occurrence is not None:
                if (
                    existing_occurrence.issue_url != occurrence.issue_url
                    or existing_occurrence.scope_id != occurrence.scope_id
                ):
                    raise ValueError(
                        "Loop occurrence is already bound to a different Issue or memory scope."
                    )
                return
            self._occurrences_by_issue[occurrence_key] = occurrence
            self._flush()

    def find_loop_memory_occurrence(
        self, *, repo_id: str, issue_number: int
    ) -> LoopMemoryOccurrence | None:
        """按仓库标识与 Issue 编号查找已登记的 loop occurrence。"""
        self._ensure_loaded()
        return self._occurrences_by_issue.get((repo_id, issue_number))

    @contextmanager
    def _write_lock(self) -> Iterator[None]:
        """持有状态文件的跨进程排他锁。"""
        lock_path = self._state_path.with_suffix(self._state_path.suffix + ".lock")
        with file_lock(lock_path):
            yield

    def upsert_task(self, task: LoopTask) -> None:
        """Insert or replace the task entry and persist to disk."""
        with self._write_lock():
            # 持锁后重新读盘：别的进程在我们缓存之后写过的其他 loop 不能被覆盖掉。
            self.load()
            self._tasks_by_id[task.id] = task
            self._flush()

    def delete_task(self, loop_id: str) -> bool:
        """Remove a task by id, returning whether anything was removed."""
        with self._write_lock():
            self.load()
            removed = self._tasks_by_id.pop(loop_id, None)
            if removed is None:
                return False
            self._flush()
            return True

    def _flush(self) -> None:
        """Write the in-memory cache to disk atomically."""
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        ordered_tasks = [self._tasks_by_id[task_id] for task_id in sorted(self._tasks_by_id)]
        ordered_occurrences = [
            self._occurrences_by_issue[key] for key in sorted(self._occurrences_by_issue)
        ]
        payload = {
            "version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "tasks": [_task_to_dict(task) for task in ordered_tasks],
            "memory_occurrences": [
                {
                    "occurrence_id": occurrence.occurrence_id,
                    "repo_id": occurrence.repo_id,
                    "issue_number": occurrence.issue_number,
                    "issue_url": occurrence.issue_url,
                    "loop_id": occurrence.loop_id,
                    "scope_id": occurrence.scope_id,
                    "repository_identity": occurrence.repository_identity,
                    "parameters_hash": occurrence.parameters_hash,
                    "created_at": occurrence.created_at,
                }
                for occurrence in ordered_occurrences
            ],
        }
        tmp_path = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
        with open(tmp_path, "w", encoding="utf-8") as tmp_file:
            json.dump(payload, tmp_file, indent=2, ensure_ascii=False)
            tmp_file.write("\n")
        os.replace(tmp_path, self._state_path)
        try:
            os.chmod(self._state_path, 0o600)
        except OSError:
            # Best effort — some platforms / filesystems do not support chmod.
            pass
