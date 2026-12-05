"""Loop memory 后台整理队列用例。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from backend.core.shared.interfaces.loop_memory import (
    ILoopMemoryStore,
    LoopMemoryEntry,
    LoopMemoryJob,
    LoopMemoryView,
)
from backend.core.shared.models.agent_runner import AppConfig, CommandResult
from backend.core.use_cases.loop_memory import (
    learning_backoff_time,
    prepare_worker_revision,
)

_MAX_LEARNING_OUTPUT_CHARS = 16_000
_MAX_SUMMARY_CHARS = 2_000
_MAX_ENTRY_CHARS = 500
_MAX_ENTRIES_PER_REVISION = 12
_LEASE_SECONDS = 150
_SENSITIVE_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
)

SafeMemoryGenerator = Callable[[AppConfig, str], tuple[str, CommandResult] | None]


@dataclass(frozen=True, slots=True)
class LoopMemoryWorkerOptions:
    """一次整理调用的仓库过滤与重试选项。"""

    repo_id: str | None = None
    retry_deferred: bool = False
    now: datetime | None = None


def process_one_loop_memory_job(
    *,
    store: ILoopMemoryStore,
    configs_by_repo: Mapping[str, AppConfig],
    generate: SafeMemoryGenerator,
    options: LoopMemoryWorkerOptions = LoopMemoryWorkerOptions(),
) -> str:
    """用一次 lease 最多整理一条已启用仓库的 loop 来源窗口。

    Args:
        store: 本机 SQLite loop memory store。
        configs_by_repo: 当前已启用且 ``memory.enabled`` 的仓库配置。
        generate: 强只读生成入口；不可用时返回 ``None``。
        options: 仓库过滤、显式重试与确定性时间选项。

    Returns:
        ``idle``、``done``、``deferred``、``retry``、``reloaded`` 或 ``failed``。
    """
    enabled_repo_ids = tuple(
        sorted(
            selected_repo_id
            for selected_repo_id, config in configs_by_repo.items()
            if config.memory.enabled
            and (options.repo_id is None or selected_repo_id == options.repo_id)
        )
    )
    if not enabled_repo_ids:
        return "idle"
    current_time = options.now or datetime.now(timezone.utc)
    now_text = current_time.isoformat(timespec="seconds")
    lease_token = uuid4().hex
    job = store.claim_loop_learning_job(
        now=now_text,
        lease_token=lease_token,
        lease_until=(current_time + timedelta(seconds=_LEASE_SECONDS)).isoformat(
            timespec="seconds"
        ),
        repo_ids=enabled_repo_ids,
        retry_deferred=options.retry_deferred,
    )
    if job is None:
        return "idle"
    config = configs_by_repo[job.repo_id]
    view = store.get_loop_memory_view(
        repository_identity=job.repository_identity,
        scope_id=job.scope_id,
    )
    if view is None:
        return _fail_job(
            store=store,
            job=job,
            lease_token=lease_token,
            error="Loop memory scope is missing.",
            now=current_time,
        )
    if (view.scope.revision, view.scope.epoch) != (
        job.expected_revision,
        job.expected_epoch,
    ):
        candidate = prepare_worker_revision(
            view=view,
            generated_summary=view.revision.summary,
            generated_entries=(),
            covered_event_cursor=view.revision.covered_event_cursor,
            source_coverage=view.revision.source_coverage,
            occurred_at=now_text,
        )
        if store.complete_loop_learning_job(
            job=job,
            lease_token=lease_token,
            revision=candidate,
            finished_at=now_text,
            agent="",
            duration_seconds=0.0,
            cost_usd=None,
        ):
            return "done"
        return "reloaded"

    if not view.latest_events:
        candidate = prepare_worker_revision(
            view=view,
            generated_summary=view.revision.summary,
            generated_entries=(),
            covered_event_cursor=view.revision.covered_event_cursor,
            source_coverage=view.revision.source_coverage,
            occurred_at=now_text,
        )
        return (
            "done"
            if store.complete_loop_learning_job(
                job=job,
                lease_token=lease_token,
                revision=candidate,
                finished_at=now_text,
                agent="none",
                duration_seconds=0.0,
                cost_usd=None,
            )
            else "reloaded"
        )

    try:
        generation = generate(config, build_loop_memory_learning_prompt(view))
    except Exception as exc:  # noqa: BLE001 - 模型调用异常要落入持久退避，不留悬挂 lease。
        return _fail_job(
            store=store,
            job=job,
            lease_token=lease_token,
            error=f"Learning agent invocation raised {type(exc).__name__}.",
            now=current_time,
        )
    if generation is None:
        store.defer_loop_learning_job(
            job=job,
            lease_token=lease_token,
            reason="No installed agent has an enforced read-only learning profile.",
            updated_at=now_text,
        )
        return "deferred"
    agent, result = generation
    elapsed_seconds = max(0.0, result.duration_seconds)
    if result.return_code != 0:
        return _fail_job(
            store=store,
            job=job,
            lease_token=lease_token,
            error=f"Learning agent exited with status {result.return_code}.",
            now=current_time,
            agent=agent,
            duration_seconds=elapsed_seconds,
            cost_usd=None,
        )
    try:
        summary, entries = parse_loop_memory_learning_output(result.stdout, view=view)
    except ValueError as exc:
        return _fail_job(
            store=store,
            job=job,
            lease_token=lease_token,
            error=str(exc),
            now=current_time,
            agent=agent,
            duration_seconds=elapsed_seconds,
            cost_usd=None,
        )
    event_cursor = max(
        (event.event_cursor for event in view.latest_events),
        default=view.revision.covered_event_cursor,
    )
    candidate = prepare_worker_revision(
        view=view,
        generated_summary=summary,
        generated_entries=entries,
        covered_event_cursor=event_cursor,
        source_coverage="partial" if view.has_older_events else "complete",
        occurred_at=now_text,
    )
    completed = store.complete_loop_learning_job(
        job=job,
        lease_token=lease_token,
        revision=candidate,
        finished_at=now_text,
        agent=agent,
        duration_seconds=elapsed_seconds,
        cost_usd=None,
    )
    return "done" if completed else "reloaded"


def build_loop_memory_learning_prompt(view: LoopMemoryView) -> str:
    """根据冻结来源和 tombstone 生成严格受限的 JSON 学习请求。"""
    memory_view = view
    source_events = []
    for event in memory_view.latest_events:
        try:
            payload = json.loads(event.payload_json)
        except json.JSONDecodeError:
            payload = {"unreadable_payload": True}
        source_events.append(
            {
                "event_id": event.event_id,
                "kind": event.event_kind,
                "occurred_at": event.occurred_at,
                "payload": payload,
            }
        )
    tombstones = [
        {
            "deleted_entry_id": suppression.deleted_entry_id,
            "summary": suppression.entry_summary,
            "source_event_ids": suppression.source_event_ids,
        }
        for suppression in memory_view.suppressions
    ]
    tombstones.extend(
        {
            "entry_id": entry.entry_id,
            "state": entry.state,
            "summary": entry.text,
            "source_event_ids": entry.source_event_ids,
        }
        for entry in memory_view.revision.entries
        if entry.state in {"disabled", "deleted", "superseded"}
    )
    prior_entries = [
        {"entry_id": entry.entry_id, "text": entry.text, "origin": entry.origin}
        for entry in memory_view.revision.entries
        if entry.state == "active"
    ]
    return "\n".join(
        (
            "整理同一 loop 的已观察事实，不能访问、修改或推断业务仓库。",
            "只根据下列来源提出低风险、仅适用于此 loop 的经验。",
            "保持人工条目原样；不得生成权限、密钥、发布或验证规则。",
            "TOMBSTONES 包括逻辑删除、停用与已被人工纠正的旧内容；不要换词重写或引用它们。",
            '只输出 JSON：{"summary": string, "entries": '
            '[{"text": string, "source_event_ids": [event_id]}]}。',
            "没有稳定新经验时 entries 返回空数组，summary 可为空字符串。",
            "现有摘要：",
            memory_view.revision.summary,
            "现有活动条目：",
            json.dumps(prior_entries, ensure_ascii=False),
            "禁止恢复条目：",
            json.dumps(tombstones, ensure_ascii=False),
            "未整理的真实来源事件：",
            json.dumps(source_events, ensure_ascii=False, sort_keys=True),
        )
    )


def parse_loop_memory_learning_output(
    output_text: str, *, view: LoopMemoryView
) -> tuple[str, tuple[LoopMemoryEntry, ...]]:
    """校验生成器 JSON，只接受可追溯且不含疑似密钥的 loop 经验。"""
    if len(output_text) > _MAX_LEARNING_OUTPUT_CHARS:
        raise ValueError("Learning output exceeded the safe response size limit.")
    try:
        payload = json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise ValueError("Learning output was not a JSON object.") from exc
    if not isinstance(payload, dict):
        raise ValueError("Learning output was not a JSON object.")
    summary = payload.get("summary", "")
    raw_entries = payload.get("entries", [])
    if not isinstance(summary, str) or not isinstance(raw_entries, list):
        raise ValueError("Learning output has an invalid summary or entries field.")
    summary = summary.strip()
    if len(summary) > _MAX_SUMMARY_CHARS or _contains_secret(summary):
        raise ValueError("Learning output summary exceeded limits or included a secret.")
    if len(raw_entries) > _MAX_ENTRIES_PER_REVISION:
        raise ValueError("Learning output contained too many entries.")
    available_event_ids = {event.event_id for event in view.latest_events}
    entries: list[LoopMemoryEntry] = []
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            raise ValueError("Learning output contained an invalid entry.")
        text = raw_entry.get("text")
        source_event_ids = raw_entry.get("source_event_ids")
        if not isinstance(text, str) or not isinstance(source_event_ids, list):
            raise ValueError("Learning entry requires text and source_event_ids.")
        normalized_text = text.strip()
        if any(not isinstance(source_event_id, str) for source_event_id in source_event_ids):
            raise ValueError("Learning entry cited a malformed source event.")
        normalized_sources = tuple(
            source_event_id
            for source_event_id in source_event_ids
            if isinstance(source_event_id, str)
        )
        if (
            not normalized_text
            or len(normalized_text) > _MAX_ENTRY_CHARS
            or _contains_secret(normalized_text)
        ):
            raise ValueError("Learning entry exceeded limits or included a secret.")
        if not normalized_sources or not set(normalized_sources) <= available_event_ids:
            raise ValueError("Learning entry cites an unknown source event.")
        entries.append(
            LoopMemoryEntry(
                entry_id=uuid4().hex,
                text=normalized_text,
                origin="automatic",
                source_event_ids=normalized_sources,
                applicability="loop",
                observed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
        )
    return summary, tuple(entries)


def _fail_job(
    *,
    store: ILoopMemoryStore,
    job: LoopMemoryJob,
    lease_token: str,
    error: str,
    now: datetime,
    agent: str | None = None,
    duration_seconds: float | None = None,
    cost_usd: float | None = None,
) -> str:
    """保存一次安全的失败摘要并按有限退避重试。"""
    next_attempt_at = learning_backoff_time(job.attempts, now=now)
    status = store.fail_loop_learning_job(
        job=job,
        lease_token=lease_token,
        error=error[:300],
        next_attempt_at=next_attempt_at,
        agent=agent,
        duration_seconds=duration_seconds,
        cost_usd=cost_usd,
    )
    return "retry" if status == "pending" else "failed"


def _contains_secret(text: str) -> bool:
    """拒绝常见 API key、GitHub token、AWS key 与 bearer 片段。"""
    return any(pattern.search(text) for pattern in _SENSITIVE_PATTERNS)


__all__ = [
    "SafeMemoryGenerator",
    "build_loop_memory_learning_prompt",
    "parse_loop_memory_learning_output",
    "process_one_loop_memory_job",
]
