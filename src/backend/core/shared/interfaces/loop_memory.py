"""Loop 持续记忆的领域记录与存储端口。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class LoopMemoryEntry:
    """一个有来源、可版本化的 loop 记忆条目。"""

    entry_id: str
    text: str
    state: str = "active"
    origin: str = "automatic"
    source_event_ids: tuple[str, ...] = ()
    applicability: str = ""
    observed_at: str = ""
    supersedes_id: str | None = None


@dataclass(frozen=True)
class LoopMemoryScope:
    """一个仓库中由稳定 scope id 隔离的 loop 记忆。"""

    repository_identity: str
    repo_id: str
    scope_id: str
    loop_id: str
    learning_enabled: bool = True
    use_enabled: bool = True
    epoch: int = 0
    revision: int = 0
    last_outcome: str | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class LoopMemoryRevision:
    """一次完整的 loop 记忆快照。"""

    repository_identity: str
    scope_id: str
    revision: int
    epoch: int
    summary: str
    entries: tuple[LoopMemoryEntry, ...] = ()
    covered_event_cursor: int = 0
    source_coverage: str = "incomplete"
    last_outcome: str | None = None
    created_at: str = ""


@dataclass(frozen=True)
class LoopMemoryEvent:
    """Runner 记录的一条不可变来源事实。"""

    event_id: str
    repository_identity: str
    scope_id: str
    source_run_id: str
    source_event_id: str
    operation: str
    event_kind: str
    occurred_at: str
    payload_json: str
    event_cursor: int = 0


@dataclass(frozen=True)
class LoopMemorySuppression:
    """逻辑删除留下的结构化抑制记录。"""

    suppression_id: str
    repository_identity: str
    scope_id: str
    deleted_entry_id: str
    entry_summary: str
    source_event_ids: tuple[str, ...]
    epoch: int
    created_at: str


@dataclass(frozen=True)
class LoopMemoryRun:
    """执行开始时冻结的 loop 运行身份与记忆 revision。"""

    run_id: str
    repo_id: str
    issue_number: int
    issue_url: str
    repository_identity: str
    scope_id: str
    started_at: str
    snapshot_revision: int
    snapshot_epoch: int
    snapshot_event_cursor: int = 0
    outcome: str | None = None


@dataclass(frozen=True)
class LoopMemoryJob:
    """持久化后台整理工作的领取状态。"""

    job_id: str
    repository_identity: str
    repo_id: str
    scope_id: str
    source_run_id: str
    source_cursor: int
    expected_revision: int
    expected_epoch: int
    status: str
    attempts: int
    max_attempts: int
    lease_token: str | None
    lease_until: str | None
    next_attempt_at: str | None
    last_error: str | None
    agent: str | None = None
    duration_seconds: float | None = None
    cost_usd: float | None = None
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class LoopMemoryView:
    """Console、CLI 与 prompt builder 共用的记忆读取视图。"""

    scope: LoopMemoryScope
    revision: LoopMemoryRevision
    latest_events: tuple[LoopMemoryEvent, ...] = ()
    suppressions: tuple[LoopMemorySuppression, ...] = ()
    pending_count: int = 0
    worker_status: str = "unknown"
    machine_scope: str = "local"
    latest_event_cursor: int = 0
    deferred_count: int = 0
    has_older_events: bool = False


@dataclass(frozen=True)
class LoopMemoryOccurrence:
    """调度器保存的 Issue 与 loop scope 绑定。"""

    occurrence_id: str
    repo_id: str
    issue_number: int
    issue_url: str
    loop_id: str
    scope_id: str
    repository_identity: str
    parameters_hash: str
    created_at: str


class ILoopMemoryStore(Protocol):
    """Loop memory 用例依赖的本机 SQLite 端口。"""

    def ensure_loop_memory_scope(self, scope: LoopMemoryScope) -> LoopMemoryScope:
        """幂等创建 scope，并返回当前持久化状态。"""

    def record_loop_memory_occurrence(self, occurrence: LoopMemoryOccurrence) -> None:
        """保存调度器创建的 loop Issue 绑定。"""

    def find_loop_memory_occurrence(
        self, *, repo_id: str, issue_number: int
    ) -> LoopMemoryOccurrence | None:
        """按仓库与真实 Issue 编号查找 occurrence。"""

    def register_loop_memory_run(self, run: LoopMemoryRun) -> None:
        """预登记运行并冻结启动时采用的 revision。"""

    def get_loop_memory_run(self, run_id: str) -> LoopMemoryRun | None:
        """读取已预登记 run，供按来源校验的可选笔记使用。"""

    def record_loop_memory_event(self, event: LoopMemoryEvent) -> int | None:
        """幂等写入事实事件并返回事件游标。"""

    def enqueue_loop_learning_job(self, job: LoopMemoryJob) -> bool:
        """幂等地把一个 loop 来源窗口加入后台队列。"""

    def finish_loop_memory_run(
        self,
        *,
        run_id: str,
        outcome: str,
        event: LoopMemoryEvent,
        job: LoopMemoryJob | None,
    ) -> bool:
        """在同一事务内记录运行终态事实并入队。"""

    def get_loop_memory_view(
        self, *, repository_identity: str, scope_id: str, run_id: str | None = None
    ) -> LoopMemoryView | None:
        """读取最新或指定运行固定 revision 的记忆视图。"""

    def compare_and_swap_loop_memory_revision(
        self,
        *,
        repository_identity: str,
        scope_id: str,
        expected_revision: int,
        expected_epoch: int,
        revision: LoopMemoryRevision,
        suppressions: tuple[LoopMemorySuppression, ...] = (),
        job: LoopMemoryJob | None = None,
        lease_token: str | None = None,
    ) -> bool:
        """以 revision、epoch 和 worker lease 共同约束版本提交。"""

    def update_loop_memory_settings(
        self,
        *,
        repository_identity: str,
        scope_id: str,
        expected_revision: int,
        learning_enabled: bool | None,
        use_enabled: bool | None,
        updated_at: str,
    ) -> LoopMemoryScope | None:
        """按预期 revision 更新独立的学习与使用开关。"""

    def claim_loop_learning_job(
        self,
        *,
        now: str,
        lease_token: str,
        lease_until: str,
        repo_id: str | None = None,
        repo_ids: tuple[str, ...] | None = None,
        retry_deferred: bool = False,
    ) -> LoopMemoryJob | None:
        """领取到期、lease 过期或被显式要求重试的整理工作。"""

    def complete_loop_learning_job(
        self,
        *,
        job: LoopMemoryJob,
        lease_token: str,
        revision: LoopMemoryRevision,
        finished_at: str,
        agent: str,
        duration_seconds: float,
        cost_usd: float | None,
    ) -> bool:
        """提交整理结果并结束当前 lease。"""

    def fail_loop_learning_job(
        self,
        *,
        job: LoopMemoryJob,
        lease_token: str,
        error: str,
        next_attempt_at: str,
        agent: str | None,
        duration_seconds: float | None,
        cost_usd: float | None,
    ) -> str:
        """记录失败、成本与下一次退避时间。"""

    def defer_loop_learning_job(
        self,
        *,
        job: LoopMemoryJob,
        lease_token: str,
        reason: str,
        updated_at: str,
    ) -> bool:
        """安全执行器不可用时释放 lease 并显示 deferred 原因。"""


__all__ = [
    "ILoopMemoryStore",
    "LoopMemoryEntry",
    "LoopMemoryEvent",
    "LoopMemoryJob",
    "LoopMemoryOccurrence",
    "LoopMemoryRevision",
    "LoopMemoryRun",
    "LoopMemoryScope",
    "LoopMemorySuppression",
    "LoopMemoryView",
]
