"""可信能力定义局部接续权限。节点名和仓库参数都不能自行授权。"""

from __future__ import annotations

import hashlib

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
