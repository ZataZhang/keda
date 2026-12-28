"""冻结节点的执行策略。每次启动进程前重新计算剩余预算。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from pydantic import ConfigDict, NonNegativeInt, PositiveInt, TypeAdapter, with_config
from typing_extensions import TypedDict

from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.workflow import WorkflowNode, WorkflowNodeKind


@with_config(ConfigDict(extra="forbid", strict=True))
class AgentExecutionPolicy(TypedDict, total=False):
    """只覆盖节点显式声明的字段，零表示关闭静默超时或额外续接。"""

    timeout_seconds: PositiveInt
    inactivity_timeout_seconds: NonNegativeInt
    timeout_resume_attempts: NonNegativeInt


_POLICY = TypeAdapter(AgentExecutionPolicy)


def supports_agent_policy(kind: WorkflowNodeKind, capability: str) -> bool:
    """独立验证是调用 Agent 的工具节点，普通命令保持自身超时契约。"""
    if capability.startswith("delivery."):
        return capability in {
            "delivery.implement",
            "delivery.review",
            "delivery.verifier",
            "delivery.repair",
        }
    return kind == WorkflowNodeKind.AGENT or capability == "runner.verifier"


def agent_policy_parameters(kind: WorkflowNodeKind, capability: str) -> dict[str, object]:
    """统一公开能力和内置交付子图的参数描述。"""
    if not supports_agent_policy(kind, capability):
        return {}
    return {
        "execution_policy": {
            "type": "object",
            "schema": _POLICY.json_schema(),
            "description": "单次超时、静默超时和同会话续接次数；未填字段继承阶段或全局设置。",
        }
    }


def node_execution_policy(node: WorkflowNode) -> AgentExecutionPolicy:
    """解析节点覆盖值，拒绝单次或独立预算入口不支持的选项。"""
    raw = node.parameters.get("execution_policy", {})
    policy = _POLICY.validate_python(raw)
    if "goal" in node.parameters and (
        policy.get("inactivity_timeout_seconds") or policy.get("timeout_resume_attempts")
    ):
        raise ValueError("Goal 使用独立的总预算和同会话续做策略，请配置 goal 和 budget_seconds。")
    if policy.get("timeout_resume_attempts") and (
        node.capability == "runner.deliberation"
        or node.parameters.get("role") in ("planner", "content_generation")
    ):
        raise ValueError("单次生成或多方辩论不支持超时续接。")
    return policy


@dataclass(frozen=True)
class NodeAgentBudget:
    """节点尝试共享的策略与绝对截止时间，不随换人或续传重置。"""

    policy: AgentExecutionPolicy
    deadline: datetime | None
    execution_id: str
    role: str

    def timeout(self, fallback: int | None) -> int | None:
        """按最早截止时间截断单次执行窗口。"""
        limit = self.policy.get("timeout_seconds") or fallback
        if self.deadline is None:
            return limit
        remaining = int((self.deadline - datetime.now(UTC)).total_seconds())
        if remaining < 1:
            raise TimeoutError("工作流执行预算已耗尽，停止启动 Agent。")
        return min(limit, remaining) if limit else remaining

    def inactivity(self, fallback: int | None) -> int | None:
        """保留显式关闭语义。"""
        override = self.policy.get("inactivity_timeout_seconds")
        return (fallback if override is None else override) or None


_ACTIVE: ContextVar[NodeAgentBudget | None] = ContextVar("node_agent_budget", default=None)


@contextmanager
def bind_agent_budget(
    node: WorkflowNode, execution_id: str, deadline: datetime | None
) -> Iterator[None]:
    """仅在当前节点执行期间启用策略，嵌套工作流退出时恢复外层状态。"""
    budget = None
    # 内置子图沿用现有交付会话路径；显式覆盖时才绑定新策略。
    legacy_step = (
        node.capability.startswith("delivery.") and "execution_policy" not in node.parameters
    )
    if not legacy_step and supports_agent_policy(node.kind, node.capability):
        policy = node_execution_policy(node)
        if "goal" not in node.parameters:
            budget = NodeAgentBudget(
                policy, deadline, execution_id, str(node.parameters.get("role", ""))
            )
    token = _ACTIVE.set(budget)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def current_agent_budget() -> NodeAgentBudget | None:
    """读取本次节点执行的预算，供独立协议适配器在启动前捕获。"""
    return _ACTIVE.get()


def agent_resume_limit(config: AppConfig) -> int:
    """统一历史会话查询和续接扣减采用的预算。"""
    budget = _ACTIVE.get()
    if budget and "timeout_resume_attempts" in budget.policy:
        return budget.policy["timeout_resume_attempts"]
    return config.runner.timeout_resume_attempts


def agent_session_phase(phase: str) -> str:
    """隔离不同激活及其子阶段；原生 Runner 保留原记录路径。"""
    budget = _ACTIVE.get()
    if budget is None:
        return phase
    key = sha256(f"{budget.execution_id}:{phase}".encode()).hexdigest()[:32]
    return f"workflow_{key}"


def agent_timeouts(
    config: AppConfig, phase: str, wall: int | None, idle: int | None
) -> tuple[int | None, int | None]:
    """依次使用节点覆盖、调用方或角色所在阶段的配置、全局执行器配置。"""
    budget = _ACTIVE.get()
    if budget is None:
        return wall, idle
    role = budget.role or phase
    if role in ("review", "security_review", "review_repair"):
        default_wall = config.pre_pr_review.timeout_seconds
        default_idle = config.pre_pr_review.inactivity_timeout_seconds
    elif role in ("verification", "verifier"):
        default_wall = config.validation.verifier_timeout_seconds
        default_idle = config.validation.verifier_inactivity_timeout_seconds
    else:
        default_wall = config.runner.timeout_seconds
        default_idle = config.runner.inactivity_timeout_seconds
        if role == "fix":
            default_wall = config.runner.fix_timeout_seconds or default_wall
        elif role == "closeout":
            default_wall = config.runner.closeout_timeout_seconds or default_wall
    return budget.timeout(wall or default_wall), budget.inactivity(
        default_idle if idle is None else idle
    )
