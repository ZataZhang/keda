"""从现有 Console SQLite 事实表只读投影事件。"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class _EventRow:
    """带源高水位的中间事件行。"""

    source: str
    source_id: int
    occurred_at: str
    event: dict[str, object]


@dataclass(frozen=True)
class _FactEventProjection:
    """与 core 事件模型同构的基础设施投影。"""

    cursor: dict[str, int]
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
        rows.sort(key=lambda row: (row.occurred_at, row.source, row.source_id))
        page_rows = rows[: getattr(query, "limit")]
        watermarks = {
            "invocation": getattr(cursor, "invocation_id"),
            "prd_lifecycle": getattr(cursor, "prd_id"),
            "audit": getattr(cursor, "audit_id"),
        }
        source_remaining_ids = {
            source_name: [row.source_id for row in rows if row.source == source_name]
            for source_name in watermarks
        }
        source_consumed_ids: dict[str, list[int]] = {source_name: [] for source_name in watermarks}
        events: list[_FactEventProjection] = []
        for event_index, event_row in enumerate(page_rows):
            # 同一来源可能存在晚到的旧时间戳行；不能用 max(id) 跨过未排序消费的行。
            # 每个源只有在消费到它此前已知行集合的末尾时才推进连续高水位。
            watermarks[event_row.source] = event_row.source_id
            source_remaining_ids[event_row.source].remove(event_row.source_id)
            source_consumed_ids[event_row.source].append(event_row.source_id)
            if not source_remaining_ids[event_row.source]:
                watermarks[event_row.source] = max(source_consumed_ids[event_row.source])
            next_cursor = {
                "invocation_id": watermarks["invocation"],
                "prd_id": watermarks["prd_lifecycle"],
                "audit_id": watermarks["audit"],
            }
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


def _filters(query: object) -> tuple[str, list[object]]:
    """构造可复用的参数化 SQL 过滤条件。"""
    clauses: list[str] = []
    parameters: list[object] = []
    for column, value in (
        ("repo_id", getattr(query, "repo_id")),
        ("issue_number", getattr(query, "issue_number")),
        ("run_id", getattr(query, "run_id")),
        ("event_type", getattr(query, "event_type")),
    ):
        if value is not None:
            clauses.append(f"{column} = ?")
            parameters.append(value)
    since_value = getattr(query, "since")
    if since_value is not None:
        clauses.append("julianday(occurred_at) >= julianday(?)")
        parameters.append(since_value)
    return (" AND " + " AND ".join(clauses) if clauses else ""), parameters


def _invocation_rows(
    connection: sqlite3.Connection, watermark: int, query: object
) -> list[_EventRow]:
    """读取 Agent 调用账本中的新增行。"""
    where_filters, filter_parameters = _filters(query)
    where_filters = (
        where_filters.replace("repo_id =", "e.repo_id =")
        .replace("issue_number =", "e.issue_number =")
        .replace("run_id =", "e.run_id =")
        .replace("event_type =", "e.event_type =")
        .replace("julianday(occurred_at)", "julianday(e.occurred_at)")
    )
    event_rows = connection.execute(
        "SELECT e.id, e.run_id, e.event_type, e.repo_id, e.issue_number, e.phase, "
        "e.role, e.agent, e.invocation_id, e.occurred_at, e.detail_json "
        "FROM agent_invocation_events e WHERE e.id > ?" + where_filters,
        [watermark, *filter_parameters],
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
    where_filters, filter_parameters = _filters(query)
    event_rows = connection.execute(
        "SELECT e.id, e.run_id, e.event_type, e.phase, e.actor, e.occurred_at, "
        "e.detail_json, e.status, r.repo_id, r.issue_number FROM prd_lifecycle_events e "
        "JOIN prd_lifecycle_runs r ON r.run_id = e.run_id WHERE e.id > ?"
        + where_filters.replace("repo_id =", "r.repo_id =")
        .replace("issue_number =", "r.issue_number =")
        .replace("run_id =", "e.run_id =")
        .replace("event_type =", "e.event_type =")
        .replace("julianday(occurred_at)", "julianday(e.occurred_at)"),
        [watermark, *filter_parameters],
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
    where_filters, filter_parameters = _filters(query)
    event_rows = connection.execute(
        "SELECT id, occurred_at, actor, action, repo_id, issue_number, params_json, result, detail "
        "FROM audit_logs WHERE id > ?" + where_filters.replace("event_type =", "action ="),
        [watermark, *filter_parameters],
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
    return _EventRow(source, source_id, occurred_at, event)


def _json_object(raw_json: str) -> dict[str, object]:
    """解析 JSON 对象；历史畸形值安全回落为空对象。"""
    try:
        decoded_value = json.loads(raw_json)
    except (TypeError, json.JSONDecodeError):
        return {}
    return decoded_value if isinstance(decoded_value, dict) else {}
