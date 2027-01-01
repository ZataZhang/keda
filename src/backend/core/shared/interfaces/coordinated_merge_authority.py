"""协调合并受信任写入端的客户端契约。"""

from __future__ import annotations

from typing import Protocol


def unique_coordination_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """拒绝协调协议中的重复 JSON 字段，避免不同解析器产生歧义。"""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate coordination JSON key.")
        result[key] = value
    return result


class CoordinationAuthorityError(RuntimeError):
    """协调端不可用、返回拒绝或回包无法核实。"""


class ICoordinatedMergeAuthority(Protocol):
    """由受信任配置装配的协调端；写入结果未知时不得自动重发。"""

    def request(self, operation: str, payload: dict[str, object]) -> dict[str, object]:
        """发送一次明确的契约操作并返回已认证的响应对象。"""
