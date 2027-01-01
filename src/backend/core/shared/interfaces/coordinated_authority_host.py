"""协调服务独立核查托管平台及写入的端口。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from backend.core.shared.interfaces.coordinated_authority_ledger import AuthorityIntent


@dataclass(frozen=True)
class CoordinatedPrincipal:
    """认证后授予的静态仓库范围及可执行操作。"""

    name: str
    repository_nodes: frozenset[str]
    can_approve: bool
    can_execute: bool


class ICoordinatedGitDiff(Protocol):
    """从服务端登记仓库只读获取固定提交之间的完整路径。"""

    def changed_paths(self, repository: Path, base: str, head: str) -> tuple[str, ...] | None:
        """不可完整核实对象或差异时返回未知。"""


class ICoordinatedFinalScan(Protocol):
    """协调服务依据服务端登记独立执行的禁改终扫。"""

    def inspect(self, member: dict[str, object]) -> bool | None:
        """返回通过、不通过或未知；不得信任计划中的扫描结果。"""


class ICoordinatedAuthorityHost(Protocol):
    """由服务端装配的托管适配器，不能直接采信客户端报告的资格。"""

    def assess(
        self,
        candidate: dict[str, object],
        indices: list[int],
        principal: CoordinatedPrincipal,
    ) -> dict[str, object]:
        """独立核实成员资格、兼容性、权限与写入控制。"""

    def merge(self, member: dict[str, object], intent: AuthorityIntent) -> dict[str, object]:
        """条件合并；不明结果只能返回未知，不能重试。"""

    def observe(self, member: dict[str, object], attempt_id: str) -> dict[str, object]:
        """依据托管侧的可归属证据观察一次操作，无法证明时返回未知。"""

    def ordinary_writer_control(self, repository_node_id: str) -> bool | None:
        """证明该仓库的旧客户端及在途写入受服务端 fencing 约束。"""
