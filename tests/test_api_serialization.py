"""API 响应序列化辅助函数测试。"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from backend.api.serialization import serialize_api_value


class ExportState(Enum):
    """评测导出状态。"""

    READY = "ready"


@dataclass(frozen=True)
class NestedResponse:
    """嵌套的 API 响应结构。"""

    row_count: int


@dataclass(frozen=True)
class ApiResponse:
    """包含枚举与容器的 API 响应结构。"""

    state: ExportState
    entries: tuple[NestedResponse, ...]
    attributes: dict[int, ExportState]


def test_serialize_api_value_converts_nested_dataclasses_enums_and_containers() -> None:
    """递归转换 dataclass、Enum、tuple 与映射键。"""
    response_payload = ApiResponse(
        state=ExportState.READY,
        entries=(NestedResponse(row_count=2),),
        attributes={3: ExportState.READY},
    )

    assert serialize_api_value(response_payload) == {
        "state": "ready",
        "entries": [{"row_count": 2}],
        "attributes": {"3": "ready"},
    }
