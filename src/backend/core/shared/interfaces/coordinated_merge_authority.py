"""协调合并受信任写入端的客户端契约。"""

from __future__ import annotations

from typing import Protocol


class CoordinationAuthorityError(RuntimeError):
    """协调端不可用、返回拒绝或回包无法核实。"""


class ICoordinatedMergeAuthority(Protocol):
    """由受信任配置装配的协调端；写入结果未知时不得自动重发。"""

    def request(self, operation: str, payload: dict[str, object]) -> dict[str, object]:
        """发送一次明确的契约操作并返回已认证的响应对象。"""
