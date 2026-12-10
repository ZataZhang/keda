"""只读事实流查询与有界跟随轮询用例。"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime

from backend.core.shared.models.fact_events import FactEvent, FactEventCursor, FactEventQuery


def list_fact_events(
    *, store: object | None, cursor: str | None, query: FactEventQuery
) -> list[FactEvent]:
    """按游标读取一页事实事件。

    Args:
        store (object): 提供 ``list_fact_events`` 的只读账本。
        cursor (str | None): 可选的续读游标。
        query (FactEventQuery): 事件过滤与页大小。

    Returns:
        list[FactEvent]: 按稳定顺序排列的事件。

    Raises:
        ValueError: 游标非法或查询参数越界。
    """
    if query.limit < 1:
        raise ValueError("--limit 必须大于等于 1")
    if query.since is not None:
        try:
            datetime.fromisoformat(query.since.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("--since 必须是 ISO-8601 时间戳") from error
    initial_cursor = FactEventCursor.decode(cursor) if cursor else FactEventCursor()
    if store is None:
        return []
    projected_events = store.list_fact_events(  # type: ignore[attr-defined]
        cursor=initial_cursor, query=query
    )
    return [
        FactEvent(
            cursor=FactEventCursor(**projected.cursor).encode(),
            event_id=projected.event_id,
            event_type=projected.event_type,
            source=projected.source,
            occurred_at=projected.occurred_at,
            repo_id=projected.repo_id,
            issue_number=projected.issue_number,
            run_id=projected.run_id,
            payload=projected.payload,
        )
        for projected in projected_events
    ]


def follow_fact_events(
    *,
    store: object | None,
    cursor: str | None,
    query: FactEventQuery,
    interval: float,
    max_events: int | None,
    timeout: float | None,
) -> Iterator[FactEvent]:
    """按游标轮询新增事实，支持最大条数与超时退出。

    Args:
        store (object): 只读事实账本。
        cursor (str | None): 初始续读游标。
        query (FactEventQuery): 过滤条件与单次查询上限。
        interval (float): 轮询间隔秒数，必须大于零。
        max_events (int | None): 可选的总输出条数上限。
        timeout (float | None): 可选的总等待秒数上限。

    Yields:
        FactEvent: 每条新事件。

    Raises:
        ValueError: 轮询或退出限制非法。
    """
    if interval <= 0 or (max_events is not None and max_events < 1):
        raise ValueError("--interval 必须大于 0；--max-events 必须大于等于 1")
    if timeout is not None and timeout <= 0:
        raise ValueError("--timeout 必须大于 0")
    deadline = time.monotonic() + timeout if timeout is not None else None
    current_cursor = cursor
    yielded_event_count = 0
    while deadline is None or time.monotonic() < deadline:
        active_store = store() if callable(store) else store
        event_page = list_fact_events(store=active_store, cursor=current_cursor, query=query)
        for event in event_page:
            yield event
            yielded_event_count += 1
            current_cursor = event.cursor
            if max_events is not None and yielded_event_count >= max_events:
                return
        remaining_seconds = deadline - time.monotonic() if deadline is not None else interval
        if remaining_seconds > 0:
            time.sleep(min(interval, remaining_seconds))
