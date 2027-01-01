"""协调服务独立核查托管平台及写入的端口。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from backend.core.shared.interfaces.coordinated_authority_ledger import AuthorityIntent
from backend.core.shared.models.agent_runner import IssueSummary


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

    def read_blob(self, repository: Path, head: str, path: str) -> str | None:
        """从不可变提交读取有限大小的 UTF-8 普通文件。"""

    def diff_check(self, repository: Path, base: str, head: str) -> bool | None:
        """对固定的提交差异执行只读空白检查。"""


@dataclass(frozen=True)
class CoordinatedIssueObservation:
    """服务端读取的 Issue、PR 分支以及评论作者身份。"""

    issue: IssueSummary
    pr_branch: str
    pr_body: str
    comments: tuple[tuple[bool, str], ...]


class ICoordinatedIssueReader(Protocol):
    """使用协调服务的凭据独立读取当前 Issue。"""

    def read_issue(self, member: dict[str, object]) -> CoordinatedIssueObservation | None:
        """无法确认 Issue 身份或状态时返回未知。"""


class ICoordinatedSourceVerification(Protocol):
    """从服务端登记、Git 对象和托管状态复核来源与验证。"""

    def inspect(self, member: dict[str, object]) -> dict[str, bool | None]:
        """返回可独立证明的来源和验证事实。"""

    def inspect_with_expiry(
        self, member: dict[str, object]
    ) -> tuple[dict[str, bool | None], float]:
        """返回来源事实及其最早失效时间。"""

    def inspect_plan(self, members: list[dict[str, object]]) -> bool | None:
        """从各成员当前声明复核计划内依赖。"""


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
