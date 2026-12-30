"""统一管理终端（Operations Console）的端口与共享模型。

本模块定义管理终端在 core 层依赖的端口：

- ``IRunnerProcessSupervisor``：托管 runner 子进程（spawn / 探活 / 停止 /
  日志续读）。实现位于 ``infrastructure/console/process_supervisor.py``。
- ``IRunHistoryStore``：运行历史与审计日志的旁路存储。实现位于
  ``infrastructure/persistence/console_store.py``（本地 SQLite）。
- ``IRepositoryRegistryEditor``：对 ``config.toml`` 仓库 registry 的受限
  写回。实现位于 ``infrastructure/config/registry_editor.py``（tomlkit）。
- ``IMonitorSnapshotStore``：dashboard 监控快照与全局同步设置的持久化。
  实现同样位于 ``infrastructure/persistence/console_store.py``。

设计约束：

- SQLite 历史只是旁路记录，不参与 workflow 状态机决策；GitHub
  labels/comments/PR 仍是唯一事实来源。
- 进程监管以 pidfile registry 中由面板启动的托管进程为操作对象；
  同时提供 ``list_unmanaged_processes`` 用于观测用户手工启动的 CLI
      进程，但不对其执行停止、重启等生命周期操作。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Sequence, TypeAlias


class RunnerProcessKind(str, Enum):
    """面板可托管的 runner 进程类型（白名单）。"""

    DAEMON = "daemon"
    MEMORY_WORKER = "memory_worker"
    RUN_ONCE = "run_once"
    BLOCKED_CONTINUE = "blocked_continue"


#: 常驻类进程：同一 (repo_id, kind) 同时只允许一个 running 实例。
PERSISTENT_PROCESS_KINDS = frozenset(
    {
        RunnerProcessKind.DAEMON,
        RunnerProcessKind.MEMORY_WORKER,
    }
)


@dataclass(frozen=True)
class RunnerProcessRecord:
    """一个被托管 runner 进程的状态快照。"""

    process_id: str
    repo_id: str
    kind: RunnerProcessKind
    pid: int
    status: str  # running / exited / stopped / killed
    exit_code: int | None
    log_path: str
    command: tuple[str, ...]
    started_at: str
    stopped_at: str | None


@dataclass(frozen=True)
class ProcessLogChunk:
    """日志 offset 续读的一段内容。"""

    content: str
    next_offset: int
    eof: bool


@dataclass(frozen=True)
class RunRecord:
    """一次 Issue 运行结果与任务身份快照（旁路记录）。

    Attributes:
        repo_id (str): 仓库标识。
        repo_path (str): 仓库本地路径。
        issue_number (int): Issue 编号。
        trigger (str): 运行触发来源。
        agent (str): 本次运行选择的 Agent。
        outcome (str): completed、failed 或 blocked。
        error_summary (str | None): 失败摘要。
        started_at (str): ISO-8601 UTC 开始时间。
        finished_at (str): ISO-8601 UTC 结束时间。
        duration_seconds (float): 本次运行耗时秒数。
        issue_title (str | None): 运行时保存的 Issue 标题；旧记录为空。
        issue_url (str | None): 运行时保存的 Issue 网页链接；旧记录为空。
        record_id (int | None): 本地运行记录主键，写入前为空。
        invocation_run_id (str | None): 调用账本的会话标识，旧记录为空。
    """

    repo_id: str
    repo_path: str
    issue_number: int
    trigger: str  # cli_run / cli_daemon / console_run / console_daemon
    agent: str
    outcome: str  # completed / failed / blocked
    error_summary: str | None
    started_at: str  # ISO8601 UTC
    finished_at: str  # ISO8601 UTC
    duration_seconds: float
    issue_title: str | None = None
    issue_url: str | None = None
    record_id: int | None = None
    invocation_run_id: str | None = None


# 仓库、Issue、ISO 起止时间、调用会话标识；未关联会话的运行使用时间范围读取。
RunInvocationLookup: TypeAlias = tuple[str, int, str, str, str | None]


@dataclass(frozen=True)
class AttemptRecord:
    """一次 agent execution attempt 的旁路记录。

    与 :class:`backend.core.shared.models.agent_runner.AttemptResult` 同构，
    用于本地 SQLite 持久化，方便在 runner 崩溃或跨 agent fallback 后仍能
    复盘每轮耗时与失败原因。``preset`` / ``model`` 是 schema v6 追加的
    可空观测列；``failure_phase`` 是 schema v11 追加的生命周期阶段字段；
    ``phase_durations`` 是 schema v12 追加的 ``(阶段名, 秒数)`` 列表，旧记录为空。
    """

    repo_id: str
    issue_number: int
    agent: str
    attempt_number: int
    failure_type: str
    recovered: bool
    detail: str
    started_at: str  # ISO8601 UTC
    finished_at: str  # ISO8601 UTC
    duration_seconds: float
    preset: str | None = None
    model: str | None = None
    failure_phase: str | None = None
    phase_durations: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class FailureAttemptRecord:
    """失败诊断所需的执行器、尝试状态与错误摘要。"""

    agent: str
    failure_type: str
    detail: str


@dataclass(frozen=True)
class PerformanceAttemptRecord:
    """统计窗口内用于分组的轻量 attempt 投影。"""

    repo_id: str
    agent: str
    failure_type: str
    duration_seconds: float
    preset: str | None
    model: str | None


@dataclass(frozen=True)
class PerformanceRunRecord:
    """统计窗口内用于整项任务耗时的轻量 run 投影。"""

    repo_id: str
    outcome: str
    duration_seconds: float


@dataclass(frozen=True)
class AgentPerformanceRecords:
    """同一仓库与时间窗口读取到的 attempt 和 run 投影。"""

    attempts: tuple[PerformanceAttemptRecord, ...]
    runs: tuple[PerformanceRunRecord, ...]


@dataclass(frozen=True)
class AuditEntry:
    """一次管理终端写操作的审计条目。"""

    occurred_at: str  # ISO8601 UTC
    actor: str
    action: str
    repo_id: str | None
    issue_number: int | None
    params_json: str
    result: str  # accepted / rejected / error
    detail: str | None


@dataclass(frozen=True)
class DailyRunTrendEntry:
    """运行历史按天聚合的一个数据点。"""

    day: str  # YYYY-MM-DD
    completed: int
    failed: int
    blocked: int
    average_duration_seconds: float | None


class IRunnerProcessSupervisor(ABC):
    """托管 runner 子进程生命周期的端口。"""

    @abstractmethod
    def spawn(
        self,
        *,
        repo_id: str,
        kind: RunnerProcessKind,
        argv: Sequence[str],
        cwd: Path,
    ) -> RunnerProcessRecord:
        """启动一个脱离当前进程组的 runner 子进程并登记。

        Args:
            repo_id: 目标仓库 ID。
            kind: 进程类型（白名单枚举）。
            argv: 完整命令参数序列，不经过 shell 解析。
            cwd: 子进程工作目录。

        Returns:
            RunnerProcessRecord: 新进程的登记记录（status 为 running）。
        """
        ...

    def spawn_unique(
        self,
        *,
        repo_id: str,
        kind: RunnerProcessKind,
        argv: Sequence[str],
        cwd: Path,
    ) -> RunnerProcessRecord:
        """按 ``(repo_id, kind)`` 去重启动常驻进程。

        存储适配器可覆盖此默认实现以提供跨进程原子互斥。
        """
        existing = next(
            (
                record
                for record in self.list_processes()
                if record.repo_id == repo_id
                and getattr(record.kind, "value", record.kind) == kind.value
                and record.status == "running"
            ),
            None,
        )
        if existing is not None:
            return existing
        return self.spawn(repo_id=repo_id, kind=kind, argv=argv, cwd=cwd)

    @abstractmethod
    def list_processes(self) -> list[RunnerProcessRecord]:
        """列出全部登记的进程并刷新其存活状态。"""
        ...

    @abstractmethod
    def list_unmanaged_processes(
        self, registry_entries: list[RegistryRepositoryEntry]
    ) -> list[RunnerProcessRecord]:
        """扫描系统进程，返回属于 registry 但未在 pidfile 中登记的 runner 进程。

        结果仅用于观测，不纳入 ``stop`` / ``read_log`` 等托管生命周期操作。
        实现应过滤当前用户拥有的进程，并排除已在 ``list_processes`` 中
        出现的 pid。

        Args:
            registry_entries: 当前 registry 中的仓库条目，用于按 cwd 匹配
                未显式指定 ``--repo-id`` 的手动进程。
        """
        ...

    @abstractmethod
    def get_process(self, process_id: str) -> RunnerProcessRecord | None:
        """按 ID 查询单个进程的最新状态，不存在时返回 ``None``。"""
        ...

    @abstractmethod
    def stop(self, process_id: str, *, timeout_seconds: int) -> RunnerProcessRecord:
        """停止进程：先 SIGTERM，超时后升级 SIGKILL。

        Args:
            process_id: 进程登记 ID。
            timeout_seconds: SIGTERM 后等待的秒数。

        Returns:
            RunnerProcessRecord: 停止后的最终记录。

        Raises:
            KeyError: 进程 ID 未登记。
        """
        ...

    @abstractmethod
    def read_log(self, process_id: str, *, offset: int, max_bytes: int) -> ProcessLogChunk:
        """从指定偏移量续读进程日志。

        Args:
            process_id: 进程登记 ID。
            offset: 起始字节偏移。
            max_bytes: 本次最多读取的字节数。

        Returns:
            ProcessLogChunk: 日志内容、下一偏移与是否到达文件尾。

        Raises:
            KeyError: 进程 ID 未登记。
        """
        ...


class IRunHistoryStore(ABC):
    """运行历史与审计日志的旁路存储端口。"""

    @abstractmethod
    def append_run(self, run_record: RunRecord) -> None:
        """追加一条运行记录。实现必须不抛出阻断 runner 的异常。"""
        ...

    @abstractmethod
    def append_attempt(self, attempt_record: AttemptRecord) -> None:
        """追加一条 attempt 记录。实现必须不抛出阻断 runner 的异常。"""
        ...

    @abstractmethod
    def append_audit(self, audit_entry: AuditEntry) -> None:
        """追加一条审计条目。"""
        ...

    @abstractmethod
    def list_recent_runs(self, *, repo_id: str | None = None, limit: int = 100) -> list[RunRecord]:
        """倒序列出最近的运行记录。"""
        ...

    def list_failure_diagnostic_records(
        self, *, repo_id: str | None, started_from: str | None, started_before: str | None
    ) -> tuple[list[RunRecord], list[FailureAttemptRecord]]:
        """读取失败诊断所需的运行和尝试记录。

        Args:
            repo_id: 仓库过滤；None 表示所有仓库。
            started_from: 包含的 UTC 起始时刻；None 表示无下界。
            started_before: 不包含的 UTC 截止时刻；None 表示无上界。

        Returns:
            同一账本快照内匹配窗口的运行与尝试记录。
        """
        raise NotImplementedError

    def get_latest_lifecycle_terminal(
        self, *, repo_id: str, issue_number: int
    ) -> PrdLifecycleEventRecord | None:
        """读取 Issue 最近一次终态事件，涵盖该 Issue 的所有生命周期 run。

        Args:
            repo_id: 目标仓库标识。
            issue_number: 目标 Issue 编号。

        Returns:
            最近终态事件；后续已解阻、无记录或能力不可用时返回 None。
        """
        return None

    def find_runs_for_invocation_lookup(
        self, lookup: RunInvocationLookup, *, open_window: bool = False
    ) -> list[RunRecord]:
        """读取详情请求起止时间对应的持久化运行。

        Args:
            lookup: 详情请求的仓库、Issue 和 UTC 起止时间。
            open_window: 仅匹配开始时间，用于未指定结束时间的实时查询。

        Returns:
            匹配该窗口的运行记录。
        """
        return []

    def local_recovery_claims(self) -> dict[tuple[str, int], tuple[str, str, str, int, str]]:
        """按仓库和工单返回本机唯一活动主图的编号、开始时间、工单网址、进程号与图名。"""
        return {}

    def workflow_check_states(
        self, roots: Sequence[str]
    ) -> dict[tuple[str, int, str], tuple[str, str, str]]:
        """按仓库、工单与根运行批量读取状态、更新时间和工作流名称。"""
        return {}

    def pending_recovery_handoffs(self) -> set[tuple[str, int]]:
        """读取阻止后台认领、等待人工处理的仓库和工单。"""
        return set()

    def latest_issue_reconciliations(
        self, issues: Sequence[tuple[str, int]]
    ) -> dict[tuple[str, int], tuple[str, str, str]]:
        """按仓库与工单批量读取最近一轮仍处于待核对状态的根工作流。

        Args:
            issues: 需要检查的 ``(repo_id, issue_number)`` 列表。

        Returns:
            以 ``(repo_id, issue_number)`` 为键的 ``(run_id, created_at, updated_at)``。
        """
        return {}

    def issue_workflow_history(self, repo_id: str, issue_number: int) -> list[dict[str, str]]:
        """读取本机该工单的工作流时间范围及状态，不返回配置或触发参数。"""
        return []

    def workflow_steps(self, repo_id: str, issue_number: int, root: str) -> list[dict[str, object]]:
        """读取指定工作流的只读节点时间线。"""
        return []

    def workflow_children(self, roots: Sequence[str]) -> dict[tuple[str, int, str], list[str]]:
        """按仓库和工单列出指定根运行的内置子运行。

        Args:
            roots: 根运行编号。

        Returns:
            以仓库、工单、根运行编号为键的子运行列表。
        """
        return {}

    def read_run_invocation_events(
        self, lookups: Sequence[RunInvocationLookup]
    ) -> tuple[list[InvocationEventRecord], list[RunRecord]]:
        """批量读取目标调用会话及与旧窗口重叠的运行记录。

        Args:
            lookups: 通过会话 ID 或旧时间窗口限定范围的查询条件。

        Returns:
            按发生顺序排列的调用事件，以及用于消解旧窗口歧义的运行记录。
        """
        return [], []

    @abstractmethod
    def list_runs_in_window(
        self,
        *,
        repo_id: str | None,
        since_started_at: str,
        before_started_at: str,
        limit: int = 10000,
    ) -> list[RunRecord]:
        """按开始时间读取 UTC 半开区间内的运行记录，并按最近开始时间倒序返回。

        Args:
            repo_id: 仓库过滤；``None`` 表示全部仓库。
            since_started_at: 包含的 ISO-8601 UTC 下界。
            before_started_at: 不包含的 ISO-8601 UTC 上界。
            limit: 最多返回的运行条数。

        Returns:
            指定时间窗口内的运行历史记录。
        """
        ...

    @abstractmethod
    def list_recent_runs_by_issue(
        self, *, repo_id: str, since_started_at: str, limit: int = 100
    ) -> list[RunRecord]:
        """按起始时间筛选，并为每个 Issue 返回最新写入的一条运行记录。

        Args:
            repo_id: 目标仓库标识。
            since_started_at: 起始时间下界（ISO-8601 UTC），包含该时刻。
            limit: 最多返回的不同 Issue 数量。

        Returns:
            list[RunRecord]: 按最近写入顺序倒排、每个 Issue 至多一条的运行记录。
        """
        ...

    @abstractmethod
    def list_issue_attempts(
        self, *, repo_id: str, issue_number: int, limit: int = 100
    ) -> list[AttemptRecord]:
        """按时间正序列出某个 Issue 的 attempt 记录。

        runner 进程内存中的 attempt 列表在每次跨 agent fallback 与每次重新
        claim 时都会从 1 重新计数，只有存储侧保留该 Issue 的完整尝试轨迹；
        实时 attempt 历史评论据此渲染，才不会把上一个 agent 的历史行覆盖掉。

        Args:
            repo_id: 目标仓库标识。
            issue_number: 目标 Issue 编号。
            limit: 最多返回的记录数；超出时保留最近写入的若干条。

        Returns:
            按写入时间正序（最早在前）排列的 attempt 记录；读取失败时返回空
            列表，实现不得抛出阻断 runner 的异常。
        """
        ...

    @abstractmethod
    def list_recent_audits(self, *, limit: int = 100) -> list[AuditEntry]:
        """倒序列出最近的审计条目。"""
        ...

    @abstractmethod
    def daily_run_trend(self, *, repo_id: str | None, days: int) -> list[DailyRunTrendEntry]:
        """按天聚合最近 ``days`` 天的运行结果。"""
        ...

    @abstractmethod
    def list_agent_performance_records(
        self, *, repo_id: str | None, since_date: str
    ) -> AgentPerformanceRecords:
        """读取统计窗口内的轻量 run 与 attempt 投影。

        Args:
            repo_id: 仓库过滤；``None`` 表示全部仓库。
            since_date: UTC 日历日期下界，包含该日期。

        Returns:
            统计所需的持久化投影，不含 attempt 长文本详情。
        """
        ...

    @abstractmethod
    def prune_expired_summaries(self, *, cutoff: str, batch_size: int = 5000) -> tuple[int, int]:
        """按截止时间删除已完成的 run / attempt 摘要并返回各自删除数。

        实现必须保留审计、队列、设置与其他持久状态；每次调用使用一个事务，
        并以有界批次删除，避免旧数据库一次性产生过大的写锁。
        """
        ...


class IIssueRetryOverrideStore(ABC):
    """本机管理终端请求的单次生命周期执行器覆盖存储端口。"""

    @abstractmethod
    def set_issue_retry_override(
        self, *, repo_id: str, issue_number: int, stage: str, executor: str
    ) -> None:
        """保存或替换某个 Issue 下一次续跑的执行器覆盖。"""
        ...

    @abstractmethod
    def get_issue_retry_override(
        self, *, repo_id: str, issue_number: int
    ) -> tuple[str, str] | None:
        """读取待消费覆盖；在 GitHub 认领成功前不消费。"""
        ...

    @abstractmethod
    def pop_issue_retry_override(
        self, *, repo_id: str, issue_number: int
    ) -> tuple[str, str] | None:
        """原子消费 Issue 覆盖并返回 ``(stage, executor)``。"""
        ...

    @abstractmethod
    def clear_issue_retry_override(self, *, repo_id: str, issue_number: int) -> None:
        """删除待消费覆盖，例如切换回普通重试时。"""
        ...


@dataclass(frozen=True)
class PrdLifecycleRunRecord:
    """一次 PRD 生命周期的稳定身份与终态（追加账本的 run 行）。

    身份固定为 ``repo_id + prd_path + run_id``：``run_id`` 由 core 依据
    ``repo_id`` 与 Issue 编号（无 Issue 时退化为 PRD 路径摘要）确定性推导，
    因此 runner 与 backlog 两侧无需显式传递就能写到同一行，重试与跨进程
    恢复也不会新建重复 run。
    """

    run_id: str
    repo_id: str
    prd_path: str
    issue_number: int | None
    trigger: str
    started_at: str  # ISO8601 UTC
    finished_at: str | None
    outcome: str | None  # completed / failed / blocked
    history_complete: bool


@dataclass(frozen=True)
class PrdLifecycleEventRecord:
    """一条追加式生命周期事件（账本事件行）。

    ``event_key`` 在同一 ``run_id`` 内唯一，用于抵抗重试与并发重复写；
    ``detail_json`` 只允许结构化非敏感摘要（不含 prompt / 终端原文 / 密钥）。
    ``status`` 是写入时按当时 event_type 冻结的事件语义状态（时间线状态徽章的
    事实源），与粗粒度 ``phase`` 分工不同；v8 之前的旧库行为空串，由序列化侧
    回落到 event_type 派生。
    """

    run_id: str
    event_key: str
    event_type: str
    phase: str
    actor: str
    occurred_at: str  # ISO8601 UTC
    detail_json: str
    status: str = ""


class IPrdLifecycleStore(ABC):
    """PRD 生命周期 run/event 追加账本的旁路存储端口。

    与 :class:`IRunHistoryStore` 同库同族：run/event 只是观测账本，不参与
    workflow 决策；写入失败必须降级为日志告警并把对应 run 标记为
    ``history_complete=False``，绝不允许阻断 runner 主流程。
    """

    @abstractmethod
    def upsert_lifecycle_run(self, run_record: PrdLifecycleRunRecord) -> None:
        """创建或刷新一个 lifecycle run。

        首次写入落 ``started_at``；已存在时只允许补齐 ``prd_path`` /
        ``issue_number`` / ``finished_at`` / ``outcome`` / ``history_complete``，
        不覆盖更早的 ``started_at``。失败时抛出异常，由 core 记录函数降级。
        """
        ...

    @abstractmethod
    def append_lifecycle_event(self, event_record: PrdLifecycleEventRecord) -> bool:
        """追加一条生命周期事件。

        Returns:
            ``True`` 表示本次真实插入；``False`` 表示 ``event_key`` 已存在
            （幂等命中，未产生重复事件）。

        Raises:
            Exception: 存储故障时抛出，由 core 记录函数捕获并标记 run 不完整。
        """
        ...

    @abstractmethod
    def mark_lifecycle_run_incomplete(self, run_id: str) -> None:
        """把某个 run 标记为观测历史不完整（事件写入失败后的降级信号）。"""
        ...

    @abstractmethod
    def finish_lifecycle_run(
        self,
        *,
        run_id: str,
        outcome: str,
        finished_at: str,
    ) -> None:
        """写终态：设置 ``finished_at`` 与 ``outcome``，不改动已有事件。"""
        ...

    @abstractmethod
    def reopen_lifecycle_run(self, run_id: str) -> None:
        """重开一个已收口的 run（``finished_at`` 与 ``outcome`` 清空）。

        同一个稳定 run id 在失败/阻塞后可能被再次执行（重试或解除阻塞），此时
        该 run 仍是“进行中”。若不重开，``finished_at`` 会早于后续事件时间，
        使端到端耗时与执行/等待/阻塞拆分互相矛盾。终态由事件历史保留，不因
        重开而丢失（``failed`` / ``blocked`` 事件仍在时间线上）。
        """
        ...

    @abstractmethod
    def get_lifecycle_run(self, run_id: str) -> PrdLifecycleRunRecord | None:
        """按 run id 读取单个 run；不存在时返回 ``None``。"""
        ...

    @abstractmethod
    def get_latest_lifecycle_run(
        self, *, repo_id: str, prd_path: str
    ) -> PrdLifecycleRunRecord | None:
        """按 ``repo_id + prd_path`` 读取最近一次 run；不存在时返回 ``None``。"""
        ...

    @abstractmethod
    def list_lifecycle_events(self, *, run_id: str) -> list[PrdLifecycleEventRecord]:
        """按发生顺序（occurred_at，再按写入顺序）列出某个 run 的全部事件。"""
        ...

    @abstractmethod
    def list_lifecycle_runs(
        self, *, repo_id: str | None = None, since: str | None = None
    ) -> list[PrdLifecycleRunRecord]:
        """列出 run，可按仓库与 ``since``（ISO8601 下界）过滤。

        返回按 ``started_at`` 正序排列的 run；用于仓库级统计聚合。
        """
        ...

    @abstractmethod
    def count_legacy_runs_without_lifecycle(
        self, *, repo_id: str | None = None, since: str | None = None
    ) -> int:
        """统计无法可靠关联 PRD 的旧 ``run_records`` 条数（降级披露用）。

        旧记录只有 Issue 编号、没有稳定 run id，不能并入完整生命周期分位数；
        本方法让统计显式披露被排除的条数，而不是静默丢弃。
        """
        ...


@dataclass(frozen=True)
class InvocationEventRecord:
    """一条追加式 Agent 调用观测事件（通用调用账本的事件行）。

    与 :class:`PrdLifecycleEventRecord` 分工不同：生命周期事件的身份是
    ``repo_id + prd_path``，无 PRD 的 Issue 无法可靠关联；本记录的身份是
    ``repo_id + issue_number + run_id``，**不依赖 PRD**，因此每个 Issue run
    的每次实际进程调用都能落一条事实。

    ``event_key`` 在同一 ``run_id`` 内唯一（约定为
    ``<invocation_id>:<event_type>``），用于抵抗重试与并发重复写；
    ``detail_json`` 只允许结构化非敏感摘要：不含提示词、命令参数、环境变量值
    或密钥，自由文本一律不落库。
    """

    run_id: str
    event_key: str
    event_type: str  # invocation_started / invocation_finished
    invocation_id: str
    repo_id: str
    issue_number: int | None
    phase: str
    role: str
    agent: str
    occurred_at: str  # ISO8601 UTC
    detail_json: str


class IInvocationEventStore(ABC):
    """Agent 调用观测事件账本的旁路存储端口。

    与 :class:`IPrdLifecycleStore` 同库同族：调用事件只是观测账本，不参与
    workflow 决策；写入失败必须降级为日志告警并把该 run 的观测 coverage 标记为
    不完整，绝不允许阻断 runner 主流程或改变业务返回结果。
    """

    @abstractmethod
    def append_invocation_event(self, event_record: InvocationEventRecord) -> bool:
        """追加一条调用观测事件。

        Returns:
            ``True`` 表示本次真实插入；``False`` 表示 ``event_key`` 已存在
            （幂等命中，未产生重复事件）。

        Raises:
            Exception: 存储故障时抛出，由 core 观测函数捕获并降级 coverage。
        """
        ...

    @abstractmethod
    def list_invocation_events(self, *, run_id: str) -> list[InvocationEventRecord]:
        """按发生顺序（occurred_at，再按写入顺序）列出某个 run 的全部调用事件。"""
        ...

    @abstractmethod
    def list_issue_invocation_events(
        self, *, repo_id: str, issue_number: int, limit: int = 500
    ) -> list[InvocationEventRecord]:
        """按发生顺序列出某个 Issue 的调用事件（跨 run，保留最近 ``limit`` 条）。

        旧库（schema v9 之前）没有这张表，实现必须降级为空列表而不是抛出，
        让读取侧显式披露"历史不完整"，不回填推测字段。
        """
        ...


@dataclass(frozen=True)
class RegistryRepositoryEntry:
    """registry 中一个仓库条目的摘要视图。"""

    repo_id: str
    path: str
    enabled: bool
    display_name: str | None
    path_exists: bool


@dataclass(frozen=True)
class DiscoveredRepositoryEntry:
    """本地扫描发现的 KedaCode 仓库候选条目。"""

    repo_id: str
    path: str
    display_name: str | None
    already_registered: bool


@dataclass(frozen=True)
class BrowsableDirectoryEntry:
    """目录选择器中的一个子目录候选。"""

    name: str
    path: str
    is_git_repo: bool
    has_repository_config: bool
    already_registered: bool
    suggested_repo_id: str


@dataclass(frozen=True)
class DirectoryBrowseResult:
    """目录选择器单次浏览的结果：当前目录自身 + 其子目录列表。"""

    path: str
    parent: str | None
    home: str
    suggested_repo_id: str
    suggested_display_name: str
    directories: list[BrowsableDirectoryEntry]


class IRepositoryRegistryEditor(ABC):
    """对仓库 registry（config.toml）的受限读写端口。

    实现只允许触碰 ``agent_runner.repositories.<repo_id>`` 子树，
    其余配置节必须保持原样（含注释与格式）。
    """

    @abstractmethod
    def list_repositories(self) -> list[RegistryRepositoryEntry]:
        """列出 registry 中的全部仓库条目。"""
        ...

    @abstractmethod
    def add_repository(self, *, repo_id: str, path: str, display_name: str | None) -> None:
        """新增一个仓库条目（enabled 默认 true）。

        Raises:
            ValueError: repo_id 已存在。
        """
        ...

    @abstractmethod
    def set_enabled(self, repo_id: str, *, enabled: bool) -> None:
        """启用或停用一个已有条目。

        Raises:
            KeyError: repo_id 不存在。
        """
        ...

    @abstractmethod
    def remove_repository(self, repo_id: str) -> None:
        """从 registry 中删除一个仓库条目。

        Raises:
            KeyError: repo_id 不存在。
        """
        ...


class IRepositoryAutopilotSettingsEditor(ABC):
    """仓库级 Backlog 自动推进设置的受限读写端口。

    Backlog 自动推进的唯一持久事实源是仓库根目录的 ``.kedacode.toml``，因此本端口比
    :class:`IRepositoryRegistryEditor` 更窄：只允许读写
    ``[agent_runner.backlog].auto_advance`` 这一个布尔键，其余配置节、键、子表
    与注释必须逐字保留。

    刻意不提供通用 TOML PATCH：Backlog 调度设置与
    ``autopilot.enabled`` / ``safety.auto_merge`` 合并门禁相互独立。
    """

    @abstractmethod
    def config_source_path(self, repo_root_path: Path) -> Path:
        """返回目标仓库的本地配置文件绝对路径（无论文件是否存在）。"""
        ...

    @abstractmethod
    def read_enabled(self, repo_root_path: Path) -> bool | None:
        """读取仓库本地配置中的 ``backlog.auto_advance``。

        Args:
            repo_root_path: 目标仓库根目录。

        Returns:
            ``True`` / ``False`` 为配置中的显式值；``None`` 表示该文件不存在
            或该键未设置（此时生效值等于全局配置的默认值）。

        Raises:
            ValueError: 本地配置存在但非法（TOML 语法错误或类型不符）。
        """
        ...

    @abstractmethod
    def set_enabled(self, repo_root_path: Path, enabled: bool) -> None:
        """仅修改 ``[agent_runner.backlog].auto_advance`` 并原子替换文件。

        实现必须：保留注释与未知键/子表、只改这一个布尔键、失败时原文件保持
        不变。原子替换与格式保留由共享原语 ``update_toml_table_keys`` 提供，
        实现负责在委托前校验现有配置合法（详见
        ``backend.infrastructure.config.repository_settings_editor``）。

        Args:
            repo_root_path: 目标仓库根目录。
            enabled: 目标布尔值。

        Raises:
            ValueError: 配置非法（文件缺失、结构不符或模型校验不通过）。
            OSError: 文件不可写。
        """
        ...


@dataclass(frozen=True)
class BacklogQueueEntry:
    """backlog 全局调度队列的一条记录（core 侧端口类型）。"""

    repo_id: str
    prd_path: str
    status: str  # queued / running / completed / failed
    trigger: str  # manual / global
    started_at: str | None
    finished_at: str | None
    error_detail: str | None
    entry_id: int | None = None


@dataclass(frozen=True)
class BacklogSettingsEntry:
    """backlog 用户设置（core 侧端口类型）。"""

    repo_id: str
    max_parallel: int
    default_view: str  # timeline / list
    updated_at: str


class IBacklogStore(ABC):
    """backlog 调度队列与设置的旁路存储端口。"""

    @abstractmethod
    def get_backlog_settings(self, repo_id: str) -> BacklogSettingsEntry | None:
        """读取指定仓库的 backlog 设置；不存在时返回 ``None``。"""
        ...

    @abstractmethod
    def save_backlog_settings(self, settings: BacklogSettingsEntry) -> None:
        """保存或更新 backlog 设置；失败时抛出异常。"""
        ...

    @abstractmethod
    def delete_backlog_settings(self, repo_id: str) -> None:
        """删除指定仓库的 backlog 设置行（恢复继承＝删行）。

        行不存在时应静默成功：删除语义是幂等的「此后没有设置行」。
        失败时抛出异常。
        """
        ...

    @abstractmethod
    def enqueue_backlog(self, entry: BacklogQueueEntry) -> int:
        """将 PRD 加入 backlog 队列，返回自增 ID；失败时抛出异常。"""
        ...

    @abstractmethod
    def list_backlog_queue(
        self, *, repo_id: str | None = None, status: str | None = None
    ) -> list[BacklogQueueEntry]:
        """列出 backlog 队列条目，支持按仓库与状态过滤。"""
        ...

    @abstractmethod
    def update_backlog_queue_status(
        self,
        *,
        entry_id: int,
        status: str,
        started_at: str | None = None,
        finished_at: str | None = None,
        error_detail: str | None = None,
    ) -> None:
        """更新队列条目的状态；失败时抛出异常。"""
        ...

    @abstractmethod
    def clear_backlog_queue(self, *, repo_id: str | None = None) -> None:
        """清空 backlog 队列；失败时抛出异常。"""
        ...


#: 同步间隔合法区间（秒）：界面上 5–60 分钟的可调范围。下限 5 分钟是配额约束：
#: 每轮同步要对每个仓库逐个 PRD 查 3~5 次 GitHub REST，再密就会挤占 daemon 与 kc
#: 共用的 5000 次/小时额度。
MONITOR_SYNC_INTERVAL_MIN_SECONDS = 300
MONITOR_SYNC_INTERVAL_MAX_SECONDS = 3600

#: 快照读取接口的状态取值。
SYNC_STATUS_READY = "ready"
SYNC_STATUS_PARTIAL = "partial"
SYNC_STATUS_PENDING_FIRST_SYNC = "pending_first_sync"


@dataclass(frozen=True)
class MonitorSnapshotEntry:
    """一个仓库的监控快照（core 侧端口类型）。

    ``payload_json`` 是单个仓库 overview 的 JSON 序列化结果，结构与
    ``GET /agent-runner/overview`` 返回的 ``repositories[]`` 元素一致。
    """

    repo_id: str
    payload_json: str
    scanned_at: str
    scan_started_ns: int | None = None


@dataclass(frozen=True)
class MonitorSettingsEntry:
    """全局监控同步设置（core 侧端口类型）。

    进程级别的静态默认值来自配置（``AgentRunnerConsoleSettings``），本表只存
    用户在界面上改过的运行时覆盖值；无记录时 core 用例回落到静态默认值。
    """

    sync_enabled: bool
    sync_interval_seconds: int
    updated_at: str


@dataclass(frozen=True)
class MonitorIssueRefresh:
    """独立观察到的 Issue 卡片，和全仓快照分开存储。"""

    repo_id: str
    issue_number: int
    payload_json: str
    observed_ns: int


class IMonitorSnapshotStore(ABC):
    """dashboard 监控快照与全局同步设置的持久化端口。

    与旁路记录端口（``IRunHistoryStore``）不同：本端口是 dashboard 的事实
    读取路径，写入失败必须抛给调用方，避免出现"刷新成功但数据未更新"。
    """

    @abstractmethod
    def upsert_monitor_snapshot(self, entry: MonitorSnapshotEntry) -> None:
        """写入或覆盖一个仓库的监控快照；失败时抛出异常。"""
        ...

    @abstractmethod
    def list_monitor_snapshots(self) -> list[MonitorSnapshotEntry]:
        """列出全部仓库的监控快照；失败时抛出异常。"""
        ...

    @abstractmethod
    def get_monitor_settings(self) -> MonitorSettingsEntry | None:
        """读取全局同步设置；尚无记录时返回 ``None``。"""
        ...

    @abstractmethod
    def save_monitor_settings(self, settings: MonitorSettingsEntry) -> None:
        """保存或更新全局同步设置；失败时抛出异常。"""
        ...


@dataclass(frozen=True)
class BacklogSnapshotEntry:
    """一个仓库某个 Backlog 视图变体的列表响应快照（core 侧端口类型）。

    ``payload_json`` 是 ``GET /agent-runner/backlog/prds`` 完整响应体的 JSON
    序列化结果；``include_archived`` 区分"默认视图"与"显示已归档"两个变体，
    两者各自独立成行、互不覆盖。
    """

    repo_id: str
    include_archived: bool
    payload_json: str
    scanned_at: str


class IBacklogSnapshotStore(ABC):
    """Backlog 列表快照的持久化端口。

    与 :class:`IMonitorSnapshotStore` 同形：本端口是 Backlog 列表的事实读取
    路径，写库失败必须抛给调用方（旧快照因此原样保留），绝不允许在请求线程里
    降级成"顺手扫一次"。
    """

    @abstractmethod
    def upsert_backlog_snapshot(self, entry: BacklogSnapshotEntry) -> None:
        """写入或覆盖一个视图变体的快照；失败时抛出异常。"""
        ...

    @abstractmethod
    def get_backlog_snapshot(
        self, *, repo_id: str, include_archived: bool
    ) -> BacklogSnapshotEntry | None:
        """读取指定视图变体的快照；不存在时返回 ``None``。"""
        ...

    @abstractmethod
    def list_backlog_snapshots(self) -> list[BacklogSnapshotEntry]:
        """列出全部快照行，供调度首圈判定缺失快照的仓库；失败时抛出异常。"""
        ...
