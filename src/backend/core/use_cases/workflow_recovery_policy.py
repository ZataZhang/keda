"""可信能力定义局部接续权限。节点名和仓库参数都不能自行授权。"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.workflow import (
    LocalRecoveryPolicy,
    WorkflowDefinition,
    WorkflowNode,
    WorkflowNodeKind,
)

_LOCAL_RECOVERY = {
    "delivery.evidence": LocalRecoveryPolicy(
        handler="evidence",
        version="1",
        writes_source=False,
        calls_model=False,
        writes_remote=False,
    )
}


def local_recovery_policy(node: WorkflowNode) -> LocalRecoveryPolicy | None:
    """按注册能力查找处理器，拒绝不同类别和未经审计的参数。"""
    if node.kind != WorkflowNodeKind.TOOL or node.parameters or node.inputs:
        return None
    policy = _LOCAL_RECOVERY.get(node.capability)
    return policy if policy and policy.allows_local_replay else None


def recovery_policy_for_step(graph: WorkflowDefinition, node_id: str) -> LocalRecoveryPolicy | None:
    """在冻结的原图内定位唯一节点，避免跨图或同名能力误用。"""
    matches = [node for node in graph.nodes if node.id == node_id]
    if graph.id != "commit-stages" or len(matches) != 1:
        return None
    return local_recovery_policy(matches[0])


def recovery_contract(policy: LocalRecoveryPolicy, config: AppConfig) -> str:
    """绑定局部执行策略、验证配置及原预算，不存储命令原文。"""
    settings = (
        policy.model_dump_json(),
        config.validation,
        config.runner.verification_commands,
        config.runner.max_recovery_attempts,
    )
    return hashlib.sha256(repr(settings).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class InterruptionPolicy:
    """受信任能力对进程中断的处理契约，未注册能力默认保留现场。"""

    strategy: Literal["retry", "resume", "resume_or_retry", "reconcile", "manual"]
    proof: Literal[
        "workspace", "digest", "checked_digest", "verified_input", "published_session", ""
    ] = ""

    @property
    def can_continue(self) -> bool:
        """只有带核验规则的策略可进入原激活。"""
        return bool(self.proof) and self.strategy in {"retry", "resume", "resume_or_retry"}


# 主图能力绑定可进入的子图，子图能力决定核验方式。外部写入必须另有回执核对器。
CHILD_BINDINGS = {
    "delivery.implement": ("commit-stages", "commit"),
    "delivery.publish": ("publication", "publication"),
}
active_session_observer: ContextVar[Callable[[str], None] | None] = ContextVar(
    "delivery_session_observer", default=None
)
_MANUAL = InterruptionPolicy("manual")
_RECONCILE = InterruptionPolicy("reconcile")
_INTERRUPTION_POLICIES = {
    ("commit-stages", "delivery.implement", "agent"): InterruptionPolicy(
        "resume_or_retry", "workspace"
    ),
    ("commit-stages", "delivery.check", "tool"): InterruptionPolicy("retry", "digest"),
    ("commit-stages", "delivery.prd", "tool"): InterruptionPolicy("retry", "checked_digest"),
    ("commit-stages", "delivery.verifier", "agent"): InterruptionPolicy("retry", "verified_input"),
    ("commit-stages", "delivery.commit", "tool"): _RECONCILE,
    ("publication", "delivery.push", "tool"): _RECONCILE,
    ("publication", "delivery.review", "tool"): InterruptionPolicy("resume", "published_session"),
    ("publication", "delivery.final_verify", "tool"): _RECONCILE,
    ("publication", "delivery.publish", "tool"): _RECONCILE,
}


def interruption_policy(graph: WorkflowDefinition, node_id: str) -> InterruptionPolicy:
    """从原图解析能力，不能用同名节点或仓库参数自行授权。"""
    nodes = [node for node in graph.nodes if node.id == node_id]
    if len(nodes) != 1:
        return _MANUAL
    node = nodes[0]
    return _INTERRUPTION_POLICIES.get((graph.id, node.capability, node.kind.value), _MANUAL)
