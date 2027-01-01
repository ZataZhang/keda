"""协调服务的持久账本请求，不包含托管权限的信任判断。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Protocol, TypeAlias

COORDINATED_IDENTIFIER = re.compile(r"[A-Za-z0-9_.:-]{1,256}\Z")
COORDINATED_REPOSITORY_NODE = re.compile(r"[A-Za-z0-9_+/=-]{1,256}\Z")
AuthorityObserver: TypeAlias = Callable[[dict[str, object], str], dict[str, object]]


class AuthorityLedgerConflict(RuntimeError):
    """当前账本状态与请求不符，调用方必须停止并核查。"""


@dataclass(frozen=True)
class AuthorityApproval:
    """已经通过协调服务独立校验的计划及其批准人。"""

    plan_id: str
    digest: str
    policy_version: str
    approved_by: str
    candidate: dict[str, object]
    preview: dict[str, object]


@dataclass(frozen=True)
class AuthorityAcquire:
    """请求取得已批准计划的成员预留。"""

    plan_id: str
    digest: str
    policy_version: str
    approval_id: str
    owner_id: str
    resume: bool = False


@dataclass(frozen=True)
class AuthorityIntent:
    """绑定到所有权代次及预期版本的唯一写入意图。"""

    plan_id: str
    lease: str
    generation: int
    index: int
    attempt_id: str
    expected_head: str
    expected_base: str


@dataclass(frozen=True)
class OrdinaryReservation:
    """普通队列在处理期间持有的成员身份。"""

    repository: str
    repository_node_id: str
    issue: int
    pr: int
    owner_id: str


class ICoordinatedAuthorityLedger(Protocol):
    """服务端唯一可信账本的事务边界。"""

    def approve(self, request: AuthorityApproval) -> dict[str, object]:
        """持久化经服务端验证的批准。"""

    def acquire(self, request: AuthorityAcquire) -> dict[str, object]:
        """原子争用计划所有未完成成员。"""

    def record_intent(self, intent: AuthorityIntent) -> dict[str, object]:
        """在写入前持久化唯一编号的意图。"""

    def execute_fenced(
        self, intent: AuthorityIntent, write: Callable[[], dict[str, object]]
    ) -> dict[str, object]:
        """在有效所有权边界内执行一次受控写入。"""

    def reconcile(
        self,
        plan_id: str,
        observe: AuthorityObserver,
        *,
        ownership: tuple[str, int] | None = None,
    ) -> dict[str, object]:
        """只使用内部托管适配器取得的事实对账。"""

    def status(self, plan_id: str) -> dict[str, object]:
        """读取分步状态。"""

    def snapshot(self, plan_id: str) -> dict[str, object]:
        """取回已批准的计划快照。"""

    def cancel(self, plan_id: str, digest: str) -> dict[str, object]:
        """解除本计划可安全释放的预留。"""

    def ordinary_acquire(self, request: OrdinaryReservation) -> dict[str, object]:
        """原子保留普通队列成员，且不自动过期释放。"""

    def ordinary_is_reserved(self, repository_node_id: str, pr: int) -> bool:
        """检查成员是否已有计划或普通队列预留。"""

    def ordinary_release(
        self, request: OrdinaryReservation, lease: str, generation: int
    ) -> dict[str, object]:
        """只释放与调用者租约及代次一致的普通成员保留。"""
