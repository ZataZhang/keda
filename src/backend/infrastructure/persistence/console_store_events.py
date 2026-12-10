"""从现有 Console SQLite 事实表只读投影事件。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class _EventRow:
    """带源高水位的中间事件行。"""

    source: str
    source_id: int
    occurred_at: str
    event: dict[str, object]
    sort_time: datetime


@dataclass(frozen=True)
class _FactEventProjection:
    """与 core 事件模型同构的基础设施投影。"""

    cursor: dict[str, object]
    event_id: str
    event_type: str
    source: str
    occurred_at: str
    repo_id: str | None
    issue_number: int | None
    run_id: str | None
    payload: dict[str, object]


class FactEventStoreMixin:
    """为 SQLite ConsoleStore 增加只读事实流查询。"""

    def list_fact_events(self, *, cursor: object, query: object) -> list[_FactEventProjection]:
        """读取一页三类事实并以确定性顺序归并。

        Args:
            cursor (FactEventCursor): 每个事件源已连续消费的行号。
            query (FactEventQuery): 过滤条件与页大小。

        Returns:
            list[FactEvent]: 依时间、源与行号升序排列的事件页。
        """
        rows: list[_EventRow] = []
        with self._connection() as connection:
            connection.execute("BEGIN")
            source_queries = (
                ("invocation", getattr(cursor, "invocation_id"), _invocation_rows),
                ("prd_lifecycle", getattr(cursor, "prd_id"), _lifecycle_rows),
                ("audit", getattr(cursor, "audit_id"), _audit_rows),
            )
            for source_name, watermark, mapper in source_queries:
                try:
                    rows.extend(mapper(connection, watermark, query))
                except sqlite3.OperationalError as error:
                    if "no such table" not in str(error).lower():
                        raise
        seen_by_source = {
            "invocation": set(getattr(cursor, "invocation_seen", ())),
            "prd_lifecycle": set(getattr(cursor, "prd_seen", ())),
            "audit": set(getattr(cursor, "audit_seen", ())),
        }
        rows = [row for row in rows if row.source_id not in seen_by_source[row.source]]
        rows.sort(key=lambda row: (row.sort_time, row.source, row.source_id))
        watermarks = {
            "invocation": getattr(cursor, "invocation_id"),
            "prd_lifecycle": getattr(cursor, "prd_id"),
            "audit": getattr(cursor, "audit_id"),
        }
        seen_ids = {key: set(value) for key, value in seen_by_source.items()}
        events: list[_FactEventProjection] = []
        for event_row in rows:
            matches_query = _matches_query(event_row, query)
            if matches_query and len(events) >= getattr(query, "limit"):
                break
            seen_ids[event_row.source].add(event_row.source_id)
            while watermarks[event_row.source] + 1 in seen_ids[event_row.source]:
                watermarks[event_row.source] += 1
                seen_ids[event_row.source].remove(watermarks[event_row.source])
            next_cursor = {
                "invocation_id": watermarks["invocation"],
                "prd_id": watermarks["prd_lifecycle"],
                "audit_id": watermarks["audit"],
                "invocation_seen": tuple(sorted(seen_ids["invocation"])),
                "prd_seen": tuple(sorted(seen_ids["prd_lifecycle"])),
                "audit_seen": tuple(sorted(seen_ids["audit"])),
            }
            if not matches_query:
                continue
            event = event_row.event
            events.append(
                _FactEventProjection(
                    cursor=next_cursor,
                    event_id=event["event_id"],
                    event_type=event["event_type"],
                    source=event["source"],
                    occurred_at=event["occurred_at"],
                    repo_id=event["repo_id"],
                    issue_number=event["issue_number"],
                    run_id=event["run_id"],
                    payload=event["payload"],
                )
            )
        return events


def _invocation_rows(
    connection: sqlite3.Connection, watermark: int, query: object
) -> list[_EventRow]:
    """读取 Agent 调用账本中的新增行。"""
    event_rows = connection.execute(
        "SELECT e.id, e.run_id, e.event_type, e.repo_id, e.issue_number, e.phase, "
        "e.role, e.agent, e.invocation_id, e.occurred_at, e.detail_json "
        "FROM agent_invocation_events e WHERE e.id > ?",
        [watermark],
    )
    return [
        _row(
            "invocation",
            event_row["id"],
            event_row["occurred_at"],
            event_row["event_type"],
            event_row["repo_id"],
            event_row["issue_number"],
            event_row["run_id"],
            {
                "phase": event_row["phase"],
                "role": event_row["role"],
                "agent": event_row["agent"],
                "invocation_id": event_row["invocation_id"],
                **_json_object(event_row["detail_json"]),
            },
        )
        for event_row in event_rows
    ]


def _lifecycle_rows(
    connection: sqlite3.Connection, watermark: int, query: object
) -> list[_EventRow]:
    """读取 PRD 生命周期账本中的新增行。"""
    columns = {
        column[1] for column in connection.execute("PRAGMA table_info(prd_lifecycle_events)")
    }
    status_projection = "e.status" if "status" in columns else "'' AS status"
    event_rows = connection.execute(
        "SELECT e.id, e.run_id, e.event_type, e.phase, e.actor, e.occurred_at, "
        f"e.detail_json, {status_projection}, r.repo_id, r.issue_number FROM prd_lifecycle_events e "
        "JOIN prd_lifecycle_runs r ON r.run_id = e.run_id WHERE e.id > ?",
        [watermark],
    )
    return [
        _row(
            "prd_lifecycle",
            event_row["id"],
            event_row["occurred_at"],
            event_row["event_type"],
            event_row["repo_id"],
            event_row["issue_number"],
            event_row["run_id"],
            {
                "phase": event_row["phase"],
                "actor": event_row["actor"],
                "status": event_row["status"],
                **_json_object(event_row["detail_json"]),
            },
        )
        for event_row in event_rows
    ]


def _audit_rows(connection: sqlite3.Connection, watermark: int, query: object) -> list[_EventRow]:
    """读取 Console 审计账本中的新增行。"""
    if getattr(query, "run_id") is not None:
        return []
    event_rows = connection.execute(
        "SELECT id, occurred_at, actor, action, repo_id, issue_number, params_json, result, detail "
        "FROM audit_logs WHERE id > ?",
        [watermark],
    )
    return [
        _row(
            "audit",
            event_row["id"],
            event_row["occurred_at"],
            event_row["action"],
            event_row["repo_id"],
            event_row["issue_number"],
            None,
            {
                "actor": event_row["actor"],
                "params": _json_object(event_row["params_json"]),
                "result": event_row["result"],
                "detail": event_row["detail"],
            },
        )
        for event_row in event_rows
    ]


def _row(
    source: str,
    source_id: int,
    occurred_at: str,
    event_type: str,
    repo_id: str | None,
    issue_number: int | None,
    run_id: str | None,
    payload: dict[str, object],
) -> _EventRow:
    """构造带源排序键的事件行。"""
    event = {
        "event_id": f"{source}:{source_id}",
        "event_type": event_type,
        "source": source,
        "occurred_at": occurred_at,
        "repo_id": repo_id,
        "issue_number": issue_number,
        "run_id": run_id,
        "payload": payload,
    }
    sort_time = _utc_time(occurred_at)
    event["occurred_at"] = sort_time.isoformat()
    return _EventRow(source, source_id, occurred_at, event, sort_time)


def _matches_query(event_row: _EventRow, query: object) -> bool:
    """在稳定排序与游标收集后应用维度过滤。"""
    event = event_row.event
    return all(
        (expected is None or actual == expected)
        for expected, actual in (
            (getattr(query, "repo_id"), event["repo_id"]),
            (getattr(query, "issue_number"), event["issue_number"]),
            (getattr(query, "run_id"), event["run_id"]),
            (getattr(query, "event_type"), event["event_type"]),
        )
    ) and (
        getattr(query, "since") is None or event_row.sort_time >= _utc_time(getattr(query, "since"))
    )


def _utc_time(timestamp: str) -> datetime:
    """将带偏移时间归一化为 UTC；历史墙钟时间按 UTC 解释。"""
    parsed_time = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed_time.tzinfo is None:
        parsed_time = parsed_time.replace(tzinfo=timezone.utc)
    return parsed_time.astimezone(timezone.utc)


def _json_object(raw_json: str) -> dict[str, object]:
    """解析 JSON 对象；历史畸形值安全回落为空对象。"""
    try:
        decoded_value = json.loads(raw_json)
    except (TypeError, json.JSONDecodeError):
        return {}
    return decoded_value if isinstance(decoded_value, dict) else {}
