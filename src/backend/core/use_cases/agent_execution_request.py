"""Agent 执行状态机的请求契约。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import (
    AppConfig,
    AttemptResult,
    IssueSummary,
    TokenUsage,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.shared.models.workflow import WorkflowNodeExecution
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    resolve_resumable_session_id,
)


@dataclass(frozen=True)
class AgentExecutionRequest:
    """Agent recovery 状态机的一次执行请求。"""

    selected_agent: str
    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    process_runner: IProcessRunner
    before_sha: str
    expected_branch: str
    #: 读取 Issue 最新状态的 GitHub 客户端。必填：「执行期间关闭且无变更」门禁依赖它，
    #: 漏传客户端的调用面应当在构造请求时直接报错，而不是静默退回 no-commit 失败行为。
    github_client: IGitHubClient
    prompt_override: str | None = None
    recovery_prd_baseline: str | None = None
    recovery_prd_source: str = ""
    on_attempt_recorded: Callable[[AttemptResult, list[AttemptResult]], None] | None = None
    #: 旁路观测回调：本 Issue 处理期间每次非 attempt 主体的 agent 调用
    #: （fix / closeout / verifier）产出可用 usage 时以 ``(flow, agent, usage)``
    #: 回调；agent 名允许与主 agent 不同（如 verifier 走了候选回退）。
    on_agent_usage: Callable[[str, str, TokenUsage], None] | None = None
    #: RV 证据与仓库命令通过后、独立 verifier 启动前调用；用于先发布未签核的 Draft PR。
    before_verifier_callback: Callable[[], None] | None = None
    #: 实现阶段绑定的模型选择；``None`` 表示无绑定。fix / closeout 未自绑时继承它（同一 agent）。
    model_selection: ModelSelection | None = None
    #: 首轮要续传的原会话 id（崩溃对账判定为「可续传」时由领取侧从 worktree 局部
    #: 会话记录读出并注入）；``None`` 表示全新会话。仅对声明了续传能力的 agent 生效。
    resume_session_id: str | None = None
    #: 发布档位（normal / fast / direct）：决定 Phase 2 起各门禁是否旁路。默认 normal
    #: = 与历史行为完全一致。
    publish_stage: PublishStage = PublishStage.NORMAL
    #: 兼容旧调用面的快速通道布尔：``kc run --fast-merge`` 的等价写法。唯一事实源是
    #: :attr:`publish_stage`，本字段在 ``__post_init__`` 里被归一化为该档位的派生视图，
    #: 因此不可能出现「stage=direct 且 fast_merge=True」这类矛盾状态。
    fast_merge: bool | None = None
    #: 稳定的仓库 registry id；兼容调用未提供时才回退到 worktree 名。
    repo_id: str | None = None
    resume_step: WorkflowNodeExecution | None = None
    interruptions: int = 0

    def latest_implementation_session(self) -> str | None:
        """按当前工单、执行器与剩余预算读取最新可续传的实施会话。"""
        return resolve_resumable_session_id(
            self.worktree_path,
            config=self.config,
            agent_name=self.selected_agent,
            scope=AgentSessionScope(
                issue_number=self.issue.number,
                not_before=self.resume_step.created_at if self.resume_step else None,
            ),
        )

    def __post_init__(self) -> None:
        """把 ``fast_merge`` 布尔收进 :attr:`publish_stage`，并回填其派生视图。"""
        if self.fast_merge and self.publish_stage is PublishStage.NORMAL:
            object.__setattr__(self, "publish_stage", PublishStage.FAST)
        object.__setattr__(self, "fast_merge", self.publish_stage is PublishStage.FAST)


def attempt_resume_session_id(request: AgentExecutionRequest, *, attempt_index: int) -> str | None:
    """首轮仅用注入会话 id，recovery 轮次读回 worktree 最新可续传会话。"""
    if attempt_index == 0:
        return request.resume_session_id
    return request.latest_implementation_session()
