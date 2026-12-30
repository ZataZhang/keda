"""Agent 执行状态机的请求契约。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cached_property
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
from backend.core.shared.models.commit_recovery import CommitRecoveryPolicy
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowNodeExecution
from backend.core.use_cases.delivery_diagnosis import DiagnosisChain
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

    commit_definition: WorkflowDefinition | None = None
    prior_candidate_attempts: int = 0
    diagnosis_chain: DiagnosisChain | None = None
    check_repair: bool = False

    def bind_commit_definition(self) -> AgentExecutionRequest:
        """在首次执行前读取一次提交图，诊断追加和节点绑定共享同一份定义。"""
        from backend.core.use_cases.agent_runner_factory import load_delivery_steps

        if self.commit_definition is not None:
            return self
        return replace(self, commit_definition=load_delivery_steps("commit"))

    @cached_property
    def commit_policy(self) -> CommitRecoveryPolicy:
        """解析实现节点策略，不跨运行缓存。"""
        graph = self.bind_commit_definition().commit_definition
        assert graph is not None
        return CommitRecoveryPolicy.from_graph(graph)

    def _limit(self, key: str, node_cap: int | None) -> int:
        configured = max(0, self.config.runner.max_recovery_attempts)
        ceiling = configured if node_cap is None else min(configured, node_cap)
        if self.resume_step:
            inputs = self.resume_step.inputs
            return min(ceiling, int(inputs.get(key, inputs["max_recovery_attempts"])))
        return ceiling

    @property
    def interruption_limit(self) -> int:
        """限制同一提交子图接续次数，独立于已发生的实现返工。"""
        return self._limit("max_interruptions", self.commit_policy.max_interruptions)

    @property
    def recovery_limit(self) -> int:
        """接续原节点时沿用冻结上限，当前配置只能收紧额度。"""
        # 调度器已从仓库上限扣除前序候选的调用，节点的独立上限也只能分配余量。
        cap = self.commit_policy.max_repairs
        remaining = None if cap is None else max(0, cap - self.prior_candidate_attempts)
        return self._limit("max_recovery_attempts", remaining)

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
