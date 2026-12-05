"""Loop 记忆的来源校验、revision CAS、抑制与上下文预算规则。"""

from __future__ import annotations

import hashlib
import json
import re
from difflib import SequenceMatcher
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Iterator
from uuid import uuid4

from backend.core.shared.interfaces.loop_memory import (
    ILoopMemoryStore,
    LoopMemoryEntry,
    LoopMemoryEvent,
    LoopMemoryJob,
    LoopMemoryRevision,
    LoopMemoryRun,
    LoopMemoryScope,
    LoopMemorySuppression,
    LoopMemoryView,
)
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore


class MemoryRevisionConflictError(ValueError):
    """客户端提交的 expected revision 已过期。"""


class MemoryEntryNotFoundError(KeyError):
    """指定的 loop memory entry 不存在。"""


_SENSITIVE_NOTE_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|password|secret|token)\s*[:=]\s*\S{12,}"),
)
_CJK_PATTERN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_ACTIVE_LOOP_MEMORY_VIEW: ContextVar[LoopMemoryView | None] = ContextVar(
    "active_loop_memory_view", default=None
)
_ACTIVE_LOOP_MEMORY_FACTS: ContextVar[dict[str, object] | None] = ContextVar(
    "active_loop_memory_facts", default=None
)


def repository_identity_for_path(repository_root: str) -> str:
    """为本机主检出生成稳定身份摘要。

    Args:
        repository_root: 已解析为目标仓库检出的本地路径。

    Returns:
        不泄露本机绝对路径的 SHA-256 身份标识。
    """
    resolved_root = Path(repository_root).expanduser().resolve()
    git_marker = resolved_root / ".git"
    identity_path = resolved_root
    if git_marker.is_dir():
        identity_path = git_marker.resolve()
    elif git_marker.is_file():
        try:
            marker_line = git_marker.read_text(encoding="utf-8").splitlines()[0]
            marker_prefix, separator, git_dir_text = marker_line.partition(":")
            if marker_prefix.strip().lower() == "gitdir" and separator and git_dir_text.strip():
                git_dir = Path(git_dir_text.strip())
                if not git_dir.is_absolute():
                    git_dir = (resolved_root / git_dir).resolve()
                else:
                    git_dir = git_dir.resolve()
                identity_path = (
                    git_dir.parent.parent if git_dir.parent.name == "worktrees" else git_dir
                )
        except (OSError, IndexError):
            # 无法读取 git marker 时退回 worktree 路径，保持失败关闭的仓库隔离。
            identity_path = resolved_root
    canonical_identity_path = str(identity_path.resolve())
    return hashlib.sha256(canonical_identity_path.encode("utf-8")).hexdigest()


@contextmanager
def bound_loop_memory_view(view: LoopMemoryView | None) -> Iterator[None]:
    """把 Runner 预登记的固定记忆视图绑定到当前 issue 执行流。"""
    token = _ACTIVE_LOOP_MEMORY_VIEW.set(view)
    facts_token = _ACTIVE_LOOP_MEMORY_FACTS.set({} if view is not None else None)
    try:
        yield
    finally:
        _ACTIVE_LOOP_MEMORY_FACTS.reset(facts_token)
        _ACTIVE_LOOP_MEMORY_VIEW.reset(token)


def active_loop_memory_view() -> LoopMemoryView | None:
    """读取当前 Issue 执行流启动时冻结的 loop 记忆视图。"""
    return _ACTIVE_LOOP_MEMORY_VIEW.get()


def record_active_loop_memory_fact(facts: dict[str, object]) -> None:
    """把 publication 观察追加到当前 run 的事实中，不触发存储或模型调用。"""
    active_facts = _ACTIVE_LOOP_MEMORY_FACTS.get()
    if active_facts is not None:
        active_facts.update(facts)


def register_active_loop_memory_run(
    *,
    store: ILoopMemoryStore,
    loop_state_store: ILoopStateStore,
    repo_id: str,
    issue_number: int,
    issue_url: str,
    run_id: str,
    started_at: str,
    memory_enabled: bool,
) -> tuple[LoopMemoryRun, LoopMemoryView] | None:
    """在执行前按 occurrence 绑定 scope 并冻结本轮记忆版本。

    Args:
        store: 本机 SQLite 记忆端口。
        loop_state_store: loop occurrence 持久状态端口。
        repo_id: 当前注册仓库标识。
        issue_number: 实际执行的 GitHub Issue 编号。
        issue_url: 实际 Issue URL；必须与调度记录一致。
        run_id: 当前 Runner invocation 的稳定 run id。
        started_at: UTC 带偏移的开始时间。
        memory_enabled: 仓库总记忆开关。

    Returns:
        成功识别 loop Issue 时返回冻结的 run 与 view；非 loop Issue 或记忆关闭时返回
        ``None``。
    """
    if not memory_enabled:
        return None
    occurrence = loop_state_store.find_loop_memory_occurrence(
        repo_id=repo_id,
        issue_number=issue_number,
    )
    if occurrence is None or occurrence.issue_url != issue_url:
        return None
    scope = store.ensure_loop_memory_scope(
        LoopMemoryScope(
            repository_identity=occurrence.repository_identity,
            repo_id=repo_id,
            scope_id=occurrence.scope_id,
            loop_id=occurrence.loop_id,
            created_at=occurrence.created_at,
            updated_at=started_at,
        )
    )
    current_view = store.get_loop_memory_view(
        repository_identity=scope.repository_identity,
        scope_id=scope.scope_id,
    )
    if current_view is None:
        return None
    run = LoopMemoryRun(
        run_id=run_id,
        repo_id=repo_id,
        issue_number=issue_number,
        issue_url=issue_url,
        repository_identity=scope.repository_identity,
        scope_id=scope.scope_id,
        started_at=started_at,
        snapshot_revision=scope.revision,
        snapshot_epoch=scope.epoch,
        snapshot_event_cursor=current_view.latest_event_cursor,
    )
    store.register_loop_memory_run(run)
    fixed_view = store.get_loop_memory_view(
        repository_identity=scope.repository_identity,
        scope_id=scope.scope_id,
        run_id=run_id,
    )
    return (run, fixed_view) if fixed_view is not None else None


def finish_active_loop_memory_run(
    *,
    store: ILoopMemoryStore,
    run_id: str,
    outcome: str,
    issue_url: str,
    occurred_at: str,
    details: dict[str, object] | None = None,
) -> bool:
    """保存实际 Runner 终态事实并持久化安排后台学习。

    Args:
        store: 本机 SQLite 记忆端口。
        run_id: 启动时预登记的真实 run id。
        outcome: Runner 观察到的终态，不从 Issue 标签推断。
        issue_url: 当前 run 绑定的 Issue URL。
        occurred_at: UTC 带偏移的事件时间。
        details: 可选的 SHA、PR、验证摘要等真实来源字段。

    Returns:
        已记录并创建工作项时返回 ``True``；未识别为 loop run 时返回 ``False``。
    """
    run = store.get_loop_memory_run(run_id)
    if run is None or run.issue_url != issue_url:
        return False
    scope_view = store.get_loop_memory_view(
        repository_identity=run.repository_identity,
        scope_id=run.scope_id,
    )
    if scope_view is None:
        return False
    event_id = hashlib.sha256(f"{run_id}:runner-terminal".encode("utf-8")).hexdigest()
    safe_details = {**(details or {}), **(_ACTIVE_LOOP_MEMORY_FACTS.get() or {})}
    source_material_json = json.dumps(
        {"run_id": run_id, "issue_url": issue_url, "outcome": outcome, "details": safe_details},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    event_payload = {
        "run_id": run_id,
        "issue_url": issue_url,
        "outcome": outcome,
        "details": safe_details,
        "source_material_ref": f"run:{run_id}:terminal",
        "source_material_hash": hashlib.sha256(source_material_json.encode("utf-8")).hexdigest(),
    }
    event = LoopMemoryEvent(
        event_id=event_id,
        repository_identity=run.repository_identity,
        scope_id=run.scope_id,
        source_run_id=run_id,
        source_event_id="runner-terminal",
        operation="record-run-outcome",
        event_kind="run_outcome",
        occurred_at=occurred_at,
        payload_json=json.dumps(event_payload, ensure_ascii=False, sort_keys=True),
    )
    job = (
        _learning_job_for_event(
            scope=scope_view.scope,
            source_run_id=run_id,
            source_cursor=run.snapshot_event_cursor,
            created_at=occurred_at,
        )
        if scope_view.scope.learning_enabled
        else None
    )
    return store.finish_loop_memory_run(
        run_id=run_id,
        outcome=outcome,
        event=event,
        job=job,
    )


def save_loop_memory_note(
    *,
    store: ILoopMemoryStore,
    repo_id: str,
    run_id: str,
    text: str,
    occurred_at: str | None = None,
) -> int:
    """校验预登记 run 归属后保存一条可选短观察。

    Args:
        store: 本机 SQLite 记忆端口。
        repo_id: 调用方当前仓库标识。
        run_id: ``KC_RUN_ID`` 或显式传入的真实 run id。
        text: 用户或 Agent 补充的短观察。
        occurred_at: 可选 UTC 时间；缺省时使用当前 UTC。

    Returns:
        持久化事件游标。

    Raises:
        ValueError: 文本为空、含疑似密钥，或 run/仓库归属不匹配。
    """
    normalized_text = text.strip()
    if not normalized_text:
        raise ValueError("Memory note must not be empty.")
    if any(pattern.search(normalized_text) for pattern in _SENSITIVE_NOTE_PATTERNS):
        raise ValueError("Memory note appears to contain a secret; it was not stored.")
    run = store.get_loop_memory_run(run_id)
    if run is None or run.repo_id != repo_id:
        raise ValueError("The run is not registered for this repository or loop.")
    timestamp = occurred_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    note_id = uuid4().hex
    note_hash = hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()
    event = LoopMemoryEvent(
        event_id=note_id,
        repository_identity=run.repository_identity,
        scope_id=run.scope_id,
        source_run_id=run_id,
        source_event_id=f"note:{note_id}",
        operation="agent-note",
        event_kind="agent_note",
        occurred_at=timestamp,
        payload_json=json.dumps(
            {
                "text": normalized_text,
                "source_material_ref": f"run:{run_id}:note:{note_id}",
                "source_material_hash": note_hash,
            },
            ensure_ascii=False,
            sort_keys=True,
        ),
    )
    event_cursor = store.record_loop_memory_event(event)
    if event_cursor is None:
        raise RuntimeError("Memory note event could not be persisted.")
    current_view = store.get_loop_memory_view(
        repository_identity=run.repository_identity,
        scope_id=run.scope_id,
    )
    if current_view is not None:
        store.enqueue_loop_learning_job(
            _learning_job_for_event(
                scope=current_view.scope,
                source_run_id=run_id,
                source_cursor=event_cursor,
                created_at=timestamp,
            )
        )
    return event_cursor


def render_loop_memory_context(
    view: LoopMemoryView,
    *,
    token_budget: int = 2_000,
) -> str:
    """生成固定 revision 的 loop prompt 记忆块，并保留最新未整理事实。

    Args:
        view: 对应运行冻结的记忆视图。
        token_budget: 本地启发式预算，不调用模型估算 token。

    Returns:
        无可用内容时为空字符串，否则返回带 revision 与覆盖范围的文本。
    """
    if not view.scope.use_enabled:
        return ""
    segments: list[str] = [
        f"Loop memory · local scope · revision {view.revision.revision}",
        f"Source coverage: {view.revision.source_coverage}",
    ]
    if view.revision.summary.strip():
        segments.append(f"Summary: {view.revision.summary.strip()}")
    active_entries = sorted(
        (entry for entry in view.revision.entries if entry.state == "active"),
        key=lambda entry: (entry.origin != "human", entry.entry_id),
    )
    for entry in active_entries:
        segments.append(f"- [{entry.origin}] {entry.text}")
    for event in view.latest_events:
        if event.event_kind not in {"run_outcome", "agent_note"}:
            continue
        try:
            event_payload = json.loads(event.payload_json)
        except json.JSONDecodeError:
            continue
        if event.event_kind == "run_outcome":
            outcome_text = str(event_payload.get("outcome", "unknown"))
            details = event_payload.get("details", {})
            extra_summary = _format_run_details(details)
            segments.append(
                f"Uncovered result ({outcome_text}; {event.occurred_at}): {extra_summary}"
            )
        else:
            note_text = str(event_payload.get("text", "")).strip()
            if note_text:
                segments.append(f"Unprocessed agent note ({event.occurred_at}): {note_text}")
    if view.revision.last_outcome:
        segments.insert(2, f"Last observed outcome: {view.revision.last_outcome}")
    return _fit_memory_budget(segments, token_budget=token_budget)


def loop_memory_view_payload(view: LoopMemoryView, *, worker_status: str) -> dict[str, object]:
    """序列化 Console 与 CLI 共用的安全记忆视图，不包含原始事件载荷。"""
    if not view.scope.learning_enabled:
        learning_status = "paused"
    elif view.deferred_count:
        learning_status = "deferred"
    elif view.pending_count:
        learning_status = "pending"
    else:
        learning_status = "current"
    return {
        "loop_id": view.scope.loop_id,
        "scope_id": view.scope.scope_id,
        "repository_id": view.scope.repo_id,
        "machine_scope": "local",
        "cross_machine_sync": False,
        "revision": view.revision.revision,
        "summary": view.revision.summary,
        "source_coverage": view.revision.source_coverage,
        "covered_event_cursor": view.revision.covered_event_cursor,
        "latest_event_cursor": view.latest_event_cursor,
        "has_older_events": view.has_older_events,
        "last_outcome": view.scope.last_outcome,
        "learning_status": learning_status,
        "pending_count": view.pending_count,
        "deferred_count": view.deferred_count,
        "worker_status": worker_status,
        "settings": {
            "learning_enabled": view.scope.learning_enabled,
            "use_enabled": view.scope.use_enabled,
        },
        "entries": [
            {
                "entry_id": entry.entry_id,
                "text": entry.text,
                "state": entry.state,
                "origin": entry.origin,
                "source_event_ids": list(entry.source_event_ids),
                "applicability": entry.applicability,
                "observed_at": entry.observed_at,
                "supersedes_id": entry.supersedes_id,
            }
            for entry in view.revision.entries
        ],
        "sources": [
            {
                "event_id": event.event_id,
                "kind": event.event_kind,
                "source_run_id": event.source_run_id,
                "occurred_at": event.occurred_at,
            }
            for event in view.latest_events
        ],
    }


def estimate_local_tokens(text: str) -> int:
    """用确定性的 ASCII/CJK 字符权重估算上下文 token 数。

    Args:
        text: 待预算文本。

    Returns:
        保守的本地近似值；不代表任何特定 tokenizer 的精确 token 数。
    """
    cjk_count = len(_CJK_PATTERN.findall(text))
    non_cjk_count = len(text) - cjk_count
    return max(1, (non_cjk_count + 3) // 4 + cjk_count)


def revise_loop_memory_entry(
    *,
    store: ILoopMemoryStore,
    repository_identity: str,
    scope_id: str,
    entry_id: str,
    expected_revision: int,
    action: str,
    text: str | None = None,
    occurred_at: str | None = None,
) -> LoopMemoryRevision:
    """更正、停用或逻辑删除条目，并以 CAS 写入新 revision。

    Args:
        store: 本机 SQLite 记忆端口。
        repository_identity: 从注册仓库路径解析的稳定身份。
        scope_id: loop 的稳定身份。
        entry_id: 当前 revision 中的条目 id。
        expected_revision: 客户端读取时见到的 revision。
        action: ``update``、``disable`` 或 ``delete``。
        text: ``update`` 时的新正文。
        occurred_at: 可选 UTC 时间。

    Returns:
        新的 revision。

    Raises:
        MemoryRevisionConflictError: revision 已变化。
        MemoryEntryNotFoundError: entry 不存在。
        ValueError: 操作或内容不合法。
    """
    current_view = store.get_loop_memory_view(
        repository_identity=repository_identity,
        scope_id=scope_id,
    )
    if current_view is None:
        raise MemoryEntryNotFoundError(entry_id)
    if current_view.scope.revision != expected_revision:
        raise MemoryRevisionConflictError("Loop memory changed; refresh before saving.")
    entries = list(current_view.revision.entries)
    entry_index = next(
        (index for index, entry in enumerate(entries) if entry.entry_id == entry_id),
        None,
    )
    if entry_index is None:
        raise MemoryEntryNotFoundError(entry_id)
    previous_entry = entries[entry_index]
    timestamp = occurred_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    suppressions: tuple[LoopMemorySuppression, ...] = ()
    if action == "update":
        normalized_text = (text or "").strip()
        if not normalized_text:
            raise ValueError("Updated memory text must not be empty.")
        entries[entry_index] = replace(previous_entry, state="superseded")
        entries.append(
            LoopMemoryEntry(
                entry_id=uuid4().hex,
                text=normalized_text,
                state="active",
                origin="human",
                source_event_ids=previous_entry.source_event_ids,
                applicability=previous_entry.applicability,
                observed_at=timestamp,
                supersedes_id=previous_entry.entry_id,
            )
        )
    elif action == "disable":
        entries[entry_index] = replace(previous_entry, state="disabled")
    elif action == "delete":
        entries[entry_index] = replace(previous_entry, state="deleted")
        suppressions = (
            LoopMemorySuppression(
                suppression_id=uuid4().hex,
                repository_identity=repository_identity,
                scope_id=scope_id,
                deleted_entry_id=entry_id,
                entry_summary=previous_entry.text[:180],
                source_event_ids=previous_entry.source_event_ids,
                epoch=current_view.scope.epoch + 1,
                created_at=timestamp,
            ),
        )
    else:
        raise ValueError("Memory action must be update, disable, or delete.")
    next_revision = replace(
        current_view.revision,
        revision=expected_revision + 1,
        epoch=current_view.scope.epoch + int(bool(suppressions)),
        summary=(
            ""
            if action == "delete"
            else _filter_suppressed_summary(
                current_view.revision.summary,
                view=replace(
                    current_view,
                    revision=replace(current_view.revision, entries=tuple(entries)),
                    suppressions=(*current_view.suppressions, *suppressions),
                ),
            )
        ),
        entries=tuple(entries),
        created_at=timestamp,
    )
    committed = store.compare_and_swap_loop_memory_revision(
        repository_identity=repository_identity,
        scope_id=scope_id,
        expected_revision=expected_revision,
        expected_epoch=current_view.scope.epoch,
        revision=next_revision,
        suppressions=suppressions,
    )
    if not committed:
        raise MemoryRevisionConflictError("Loop memory changed; refresh before saving.")
    updated_view = store.get_loop_memory_view(
        repository_identity=repository_identity,
        scope_id=scope_id,
    )
    if updated_view is None:
        raise RuntimeError("Updated loop memory revision could not be read back.")
    return updated_view.revision


def update_loop_memory_settings(
    *,
    store: ILoopMemoryStore,
    repository_identity: str,
    scope_id: str,
    expected_revision: int,
    learning_enabled: bool | None,
    use_enabled: bool | None,
    updated_at: str | None = None,
) -> LoopMemoryScope:
    """独立更改学习与使用开关，并拒绝过期客户端写入。"""
    timestamp = updated_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    updated_scope = store.update_loop_memory_settings(
        repository_identity=repository_identity,
        scope_id=scope_id,
        expected_revision=expected_revision,
        learning_enabled=learning_enabled,
        use_enabled=use_enabled,
        updated_at=timestamp,
    )
    if updated_scope is None:
        raise MemoryRevisionConflictError("Loop memory changed; refresh before saving settings.")
    return updated_scope


def prepare_worker_revision(
    *,
    view: LoopMemoryView,
    generated_summary: str,
    generated_entries: Iterable[LoopMemoryEntry],
    covered_event_cursor: int,
    source_coverage: str,
    occurred_at: str,
) -> LoopMemoryRevision:
    """合并 AI 建议与人工条目，保留有效 tombstone 的负向约束。

    Args:
        view: worker claim 时读取的 scope、revision、事件与 suppressions。
        generated_summary: 模型生成的简短 loop 摘要。
        generated_entries: 已由 parser 验证的自动条目。
        covered_event_cursor: 本次确定性处理到的最大来源游标。
        source_coverage: ``complete`` 或 ``partial`` 等真实覆盖状态。
        occurred_at: UTC 结果时间。

    Returns:
        可通过 store CAS 提交的完整 revision 候选。
    """
    suppressed_ids = {row.deleted_entry_id for row in view.suppressions}
    retained_entries = [entry for entry in view.revision.entries if entry.state != "deleted"]
    usable_generated: list[LoopMemoryEntry] = []
    for generated_entry in generated_entries:
        if (
            generated_entry.entry_id in suppressed_ids
            or _matches_suppressed_entry(generated_entry, view)
            or generated_entry.origin == "human"
            or generated_entry.state in {"deleted", "superseded"}
            or _matches_existing_memory_entry(generated_entry, retained_entries)
            or _matches_existing_memory_entry(generated_entry, usable_generated)
        ):
            continue
        usable_generated.append(replace(generated_entry, origin="automatic"))
    return replace(
        view.revision,
        revision=view.scope.revision + 1,
        epoch=view.scope.epoch,
        summary=_filter_suppressed_summary(generated_summary, view=view),
        entries=tuple((*retained_entries, *usable_generated)),
        covered_event_cursor=max(view.revision.covered_event_cursor, covered_event_cursor),
        source_coverage=source_coverage,
        last_outcome=view.scope.last_outcome,
        created_at=occurred_at,
    )


def _matches_suppressed_entry(entry: LoopMemoryEntry, view: LoopMemoryView) -> bool:
    """只抑制与 tombstone 语义高度相似的条目，不屏蔽整个来源事件。"""
    return _matches_suppressed_text(
        entry.text,
        source_event_ids=entry.source_event_ids,
        view=view,
    )


def _matches_suppressed_text(
    text: str, *, source_event_ids: tuple[str, ...], view: LoopMemoryView
) -> bool:
    """根据条目文本与来源，仅抑制和 tombstone 语义接近的内容。"""
    candidate = _normalized_memory_text(text)
    for suppression in view.suppressions:
        blocked = _normalized_memory_text(suppression.entry_summary)
        if not candidate or not blocked:
            continue
        if candidate == blocked or (len(blocked) >= 8 and blocked in candidate):
            return True
        related_source = bool(set(source_event_ids) & set(suppression.source_event_ids))
        if _memory_texts_are_similar(
            candidate,
            blocked,
            related_source=related_source,
        ):
            return True
    return False


def _matches_existing_memory_entry(
    candidate_entry: LoopMemoryEntry, existing_entries: Iterable[LoopMemoryEntry]
) -> bool:
    """保留用户状态，并避免 worker 用新 id 重复激活相似旧内容。"""
    candidate_text = _normalized_memory_text(candidate_entry.text)
    for existing_entry in existing_entries:
        if existing_entry.origin == "human" or (
            existing_entry.origin == "automatic" and existing_entry.state == "active"
        ):
            # 活动自动条目参与去重；disabled/deleted/superseded 条目参与抑制，
            # 确保后台不会通过重新生成绕过人工停用、纠正或删除。
            should_compare = True
        else:
            should_compare = existing_entry.state in {"disabled", "deleted", "superseded"}
        if not should_compare:
            continue
        existing_text = _normalized_memory_text(existing_entry.text)
        if _memory_texts_are_similar(
            candidate_text,
            existing_text,
            related_source=bool(
                set(candidate_entry.source_event_ids) & set(existing_entry.source_event_ids)
            ),
        ):
            return True
    return False


def _memory_texts_are_similar(first_text: str, second_text: str, *, related_source: bool) -> bool:
    """以稳定字符相似度比较记忆句子，不使用模型或跨项目检索。"""
    if not first_text or not second_text:
        return False
    if first_text == second_text or (len(second_text) >= 8 and second_text in first_text):
        return True
    first_bigrams = _memory_character_bigrams(first_text)
    second_bigrams = _memory_character_bigrams(second_text)
    union_bigrams = first_bigrams | second_bigrams
    overlap = len(first_bigrams & second_bigrams) / len(union_bigrams) if union_bigrams else 0
    similarity = SequenceMatcher(a=first_text, b=second_text, autojunk=False).ratio()
    threshold = 0.55 if related_source else 0.82
    return similarity >= threshold or overlap >= threshold


def _filter_suppressed_summary(summary: str, *, view: LoopMemoryView) -> str:
    """按句子过滤重新生成摘要中与已删除条目相似的内容。"""
    blocked_entries = [
        entry
        for entry in view.revision.entries
        if entry.state in {"disabled", "deleted", "superseded"}
    ]
    if not view.suppressions and not blocked_entries:
        return summary.strip()
    related_sources = tuple(event.source_event_id for event in view.latest_events) + tuple(
        source_event_id
        for suppression in view.suppressions
        for source_event_id in suppression.source_event_ids
    )
    summary_clauses = re.split(r"(?<=[.!?。！？])\s*|\n+", summary.strip())
    kept_clauses = [
        clause.strip()
        for clause in summary_clauses
        if clause.strip()
        and not _matches_suppressed_text(
            clause,
            source_event_ids=related_sources,
            view=view,
        )
        and not any(
            _memory_texts_are_similar(
                _normalized_memory_text(clause),
                _normalized_memory_text(entry.text),
                related_source=bool(set(related_sources) & set(entry.source_event_ids)),
            )
            for entry in blocked_entries
        )
    ]
    return " ".join(kept_clauses)


def _normalized_memory_text(value: str) -> str:
    """移除空白和标点，生成用于 tombstone 比较的稳定文本。"""
    return re.sub(r"[^\w\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", "", value.casefold())


def _memory_character_bigrams(value: str) -> set[str]:
    """按相邻字符提取本地比较特征，兼容中文短句。"""
    if len(value) < 2:
        return {value} if value else set()
    return {value[index : index + 2] for index in range(len(value) - 1)}


def learning_backoff_time(attempt: int, *, now: datetime | None = None) -> str:
    """计算有上限的本地 worker 失败退避时间。"""
    current_time = now or datetime.now(timezone.utc)
    delay_seconds = min(300, 15 * (2 ** max(0, attempt)))
    return (current_time + timedelta(seconds=delay_seconds)).isoformat(timespec="seconds")


def _learning_job_for_event(
    *, scope: LoopMemoryScope, source_run_id: str, source_cursor: int, created_at: str
) -> LoopMemoryJob:
    """用同一入口构造幂等整理任务。"""
    job_id = hashlib.sha256(
        f"{scope.repository_identity}:{scope.scope_id}:{source_cursor}:summarize".encode("utf-8")
    ).hexdigest()
    return LoopMemoryJob(
        job_id=job_id,
        repository_identity=scope.repository_identity,
        repo_id=scope.repo_id,
        scope_id=scope.scope_id,
        source_run_id=source_run_id,
        source_cursor=source_cursor,
        expected_revision=scope.revision,
        expected_epoch=scope.epoch,
        status="pending",
        attempts=0,
        max_attempts=2,
        lease_token=None,
        lease_until=None,
        next_attempt_at=None,
        last_error=None,
        created_at=created_at,
        updated_at=created_at,
    )


def _format_run_details(details: object) -> str:
    """只把冻结的字典来源字段放进上下文。"""
    if not isinstance(details, dict) or not details:
        return "no additional result details"
    safe_details = {
        str(key): str(value)[:300]
        for key, value in details.items()
        if isinstance(key, str) and value is not None
    }
    return json.dumps(safe_details, ensure_ascii=False, sort_keys=True)


def _fit_memory_budget(segments: list[str], *, token_budget: int) -> str:
    """按顺序保留优先规则与未完成事实，不越过本地 token 预算。"""
    accepted: list[str] = []
    for segment in segments:
        candidate_text = "\n".join((*accepted, segment))
        if estimate_local_tokens(candidate_text) <= token_budget:
            accepted.append(segment)
    return "\n".join(accepted) if len(accepted) > 2 else ""


__all__ = [
    "MemoryEntryNotFoundError",
    "MemoryRevisionConflictError",
    "active_loop_memory_view",
    "bound_loop_memory_view",
    "estimate_local_tokens",
    "finish_active_loop_memory_run",
    "learning_backoff_time",
    "loop_memory_view_payload",
    "prepare_worker_revision",
    "record_active_loop_memory_fact",
    "register_active_loop_memory_run",
    "render_loop_memory_context",
    "repository_identity_for_path",
    "revise_loop_memory_entry",
    "save_loop_memory_note",
    "update_loop_memory_settings",
]
