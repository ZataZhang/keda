"""只读事实流信封与游标模型测试。"""

from __future__ import annotations

import pytest

from backend.core.shared.models.fact_events import FactEventCursor


def test_fact_event_cursor_round_trips_all_watermarks() -> None:
    """游标往返后保留所有事实源连续高水位。"""
    original_cursor = FactEventCursor(invocation_id=5, prd_id=12, audit_id=8)

    assert FactEventCursor.decode(original_cursor.encode()) == original_cursor


def test_fact_event_cursor_round_trips_out_of_order_consumption() -> None:
    """游标保留时间排序先消费的高 ID，直到低 ID 连续前缀补齐。"""
    original_cursor = FactEventCursor(audit_id=0, audit_seen=(2,))

    assert FactEventCursor.decode(original_cursor.encode()) == original_cursor


@pytest.mark.parametrize("invalid_cursor", ["invalid_token", "", "e30", "eyJ2IjoyfQ"])
def test_fact_event_cursor_rejects_invalid_payloads(invalid_cursor: str) -> None:
    """非法编码、缺失字段和未知版本均返回明确错误。"""
    with pytest.raises(ValueError, match="无效的事件游标"):
        FactEventCursor.decode(invalid_cursor)
