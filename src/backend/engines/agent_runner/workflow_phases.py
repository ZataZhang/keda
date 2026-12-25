"""工作流会话和调用观测阶段映射。"""

import re

from backend.core.use_cases.agent_invocation_tracing import (
    PHASE_CLOSEOUT,
    PHASE_CONTENT_GENERATION,
    PHASE_FIX,
    PHASE_IMPLEMENTATION,
    PHASE_REVIEW,
    PHASE_SUPERVISOR,
    PHASE_UNSPECIFIED,
    PHASE_VERIFICATION,
)


def workflow_session_phase(node_id: str) -> str:
    """返回工作流节点隔离的持久 Agent 会话作用域。"""
    normalized_node_id = re.sub(r"[^a-z0-9_]", "_", node_id.lower())
    return f"workflow_{normalized_node_id}"


def workflow_invocation_phase(role_name: str) -> str:
    """将节点角色映射到现有调用观测阶段，未识别角色保留通用阶段。"""
    phase_by_role = {
        "implementation": PHASE_IMPLEMENTATION,
        "fix": PHASE_FIX,
        "closeout": PHASE_CLOSEOUT,
        "verifier": PHASE_VERIFICATION,
        "review": PHASE_REVIEW,
        "security_review": PHASE_REVIEW,
        "supervisor": PHASE_SUPERVISOR,
        "content_generation": PHASE_CONTENT_GENERATION,
        "deliberate": PHASE_REVIEW,
    }
    return phase_by_role.get(role_name, PHASE_UNSPECIFIED)
