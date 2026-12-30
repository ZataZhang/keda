"""协调计划草稿的本地持久化端口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class CoordinatedMergeDraft:
    """一次只读预览的不可变快照与草稿状态。"""

    draft_id: str
    state: str
    created_at: str
    updated_at: str
    preview: dict[str, object]
    events: tuple[dict[str, str], ...]


class ICoordinatedMergeDraftStore(ABC):
    """本机草稿存储；不代表成员预留或合并授权。"""

    @abstractmethod
    def create_draft(self, preview: dict[str, object]) -> CoordinatedMergeDraft:
        """保存只读预览，并在同一事务中追加创建事件。"""

    @abstractmethod
    def get_draft(self, draft_id: str) -> CoordinatedMergeDraft | None:
        """读取草稿及其事件；不存在时返回空值。"""

    @abstractmethod
    def cancel_draft(self, draft_id: str) -> CoordinatedMergeDraft | None:
        """原子取消未执行草稿；不存在时返回空值。"""
