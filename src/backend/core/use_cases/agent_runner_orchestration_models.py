"""Agent Runner 编排请求模型。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.interfaces.runner_console import IRunHistoryStore
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.interfaces.runner_live_view import IRunnerLiveView
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.agent_runner_progress import RunProgressEvent
from backend.core.shared.models.pass_activity import PassActivity
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.daemon_execution_slots import DaemonExecutionSlots


@dataclass(frozen=True)
class PrdReworkRequest:
    """一轮 PRD rework Issue 处理请求。"""

    repo_path: Path
    config: AppConfig
    github_client: IGitHubClient
    process_runner: IProcessRunner
    content_generator: IContentGenerator | None = None
    max_issues: int = 1
    repo_id: str | None = None


@dataclass(frozen=True)
class RunOnceRequest:
    """Agent Runner 单轮队列调度请求。"""

    repo_path: Path
    config: AppConfig
    dry_run: bool
    agent: str
    max_issues: int
    github_client: IGitHubClient
    process_runner: IProcessRunner
    content_generator: IContentGenerator | None = None
    run_history_store: IRunHistoryStore | None = None
    loop_state_store: ILoopStateStore | None = None
    run_trigger: str = "cli_run"
    repo_id: str | None = None
    concurrency: int = 1
    output_view: IRunnerLiveView | None = None
    #: 定向目标 Issue 编号（``kc run --issue``）。非 ``None`` 时只处理该
    #: Issue（仍走依赖门禁与 claim）；``None`` 保持"按优先级捞队列"行为。
    target_issue: int | None = None
    #: PRD 路径入口沿用既有生命周期，不读取仓库工作流默认值。
    prd_target: bool = False
    takeover_requested: bool = False
    #: 发布档位（``kc run --fast-merge`` / ``--direct-pr``）：本次运行执行 agent
    #: 之后还剩多少门禁与第二个 agent。``NORMAL`` 即默认全量路径；daemon 与其余
    #: 调用方传的仍是 ``NORMAL``（默认值），但它是**调用侧请求档位**——认领后
    #: core 会用 Issue 上的 ``direct-pr`` 标签把它升级为 ``DIRECT``（逐 Issue 独立）。
    publish_stage: PublishStage = PublishStage.NORMAL
    #: 仅显式队列运行聚合；必须等待本轮全部 worker 完成后才可调用聚合用例。
    aggregate_pr: bool = False
    #: 并行上限（由调用方经 ``resolve_execution_ceiling`` 解析出的单一生效值）。
    #: 非 ``None`` 时只约束 **ready 通道的新认领**：本轮认领数 =
    #: max(0, ceiling − 在途 running 数)，认领数不足即少领；``None`` 表示不设
    #: 闸门——人显式点名的路径（``kc run --issue`` / 控制台单PRD 开始）保持全量。
    #: running / blocked / cleanup 通道是恢复性处理，不新增并发，不受该值约束。
    execution_ceiling: int | None = None
    #: 资源不足时在创建 claim/worktree 前拒绝新任务；None 表示沿用原行为。
    issue_admission_check: Callable[[], bool] | None = None
    #: daemon 传入的活动信号：``run_once`` 读到 ready 队列后回填数量，daemon 据此判断空闲。
    pass_activity: PassActivity | None = None
    #: daemon 的常驻执行名单。非 ``None`` 时为补位模式：本轮最多接
    #: ``concurrency − 本机在执行数`` 个 Issue，所有通道跳过名单里的 Issue，领到的
    #: Issue 提交到名单后立即返回、不等待完成。``None`` 保持一次性运行的语义。
    execution_slots: DaemonExecutionSlots | None = None
    #: 已由持久工作流接管的 Issue，不交给普通队列推进。
    workflow_issues: frozenset[int] = frozenset()
    #: 可选的实时阶段通知；仅由前台 ``kc run --progress`` 注入。
    progress_callback: Callable[[RunProgressEvent], None] | None = None
    #: per-Issue 日志根目录（见 ``RepositoryRunContext.log_base``）；``None`` 时取
    #: ``repo_path / "logs"``。
    log_base: Path | None = None
