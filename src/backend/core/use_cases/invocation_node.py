"""为调用账本绑定节点身份，区分调度事实、历史推断和无法归属的阶段。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class InvocationNode:
    """调用所属的原生 Runner 步骤或冻结工作流尝试。"""

    source: Literal["runner", "workflow", "inferred", "unknown"]
    workflow_id: str | None = None
    node_id: str | None = None
    capability_id: str | None = None
    workflow_run_id: str | None = None
    execution_id: str | None = None
    attempt_id: str | None = None


# 原生执行路径拥有独立命名空间，不暗示执行了某个版本的可配置工作流。
_STEPS = {
    "implementation": ("implement", "agent.lifecycle"),
    "fix": ("fix", "agent.lifecycle"),
    "review": ("review", "runner.pre_pr_review"),
    "review_repair": ("review_repair", "runner.pre_pr_review"),
    "verification": ("verify", "runner.verifier"),
    "verification_recovery": ("repair_evidence", "agent.lifecycle"),
    "closeout": ("closeout", "runner.delivery_closeout"),
    "supervisor": ("supervisor", "runner.post_pr_supervisor"),
    "supervisor_repair": ("repair_pr", "runner.repair_pr"),
    "content_generation": ("generate_content", "agent.lifecycle"),
}
_STEP: ContextVar[str | None] = ContextVar("runner_step", default=None)
_WORKFLOW: ContextVar[InvocationNode | None] = ContextVar("workflow_node", default=None)


@contextmanager
def runner_step(phase: str) -> Iterator[None]:
    """在原生业务入口声明步骤，不把嵌套的其他阶段记到当前节点。"""
    token = _STEP.set(phase)
    try:
        yield
    finally:
        _STEP.reset(token)


@contextmanager
def workflow_node(identity: InvocationNode) -> Iterator[None]:
    """绑定一次冻结节点尝试，内部重试与执行器回退共享同一尝试。"""
    token = _WORKFLOW.set(identity)
    try:
        yield
    finally:
        _WORKFLOW.reset(token)


def current_node(phase: str) -> InvocationNode:
    """只接受调度器或业务调用点实际声明的身份。"""
    explicit = _WORKFLOW.get()
    if explicit:
        return explicit
    if phase == _STEP.get() and phase in _STEPS:
        return InvocationNode("runner", "runner.lifecycle", *_STEPS[phase])
    return InvocationNode("unknown")


def read_node(detail: dict[str, object], phase: str) -> InvocationNode:
    """无身份字段的旧事件只给出阶段候选，损坏或明确未知的记录不推断。"""
    if detail and "node_identity" not in detail and phase in _STEPS:
        return InvocationNode("inferred", None, *_STEPS[phase])
    raw = detail.get("node_identity")
    if isinstance(raw, dict):
        if raw.get("source") == "runner" and phase in _STEPS:
            expected = InvocationNode("runner", "runner.lifecycle", *_STEPS[phase])
            if (
                raw.get("node_id") == expected.node_id
                and raw.get("capability_id") == expected.capability_id
                and raw.get("workflow_id") == expected.workflow_id
            ):
                return expected
        if raw.get("source") == "workflow":
            values = [
                raw.get(key)
                for key in (
                    "workflow_id",
                    "node_id",
                    "capability_id",
                    "workflow_run_id",
                    "execution_id",
                    "attempt_id",
                )
            ]
            if all(isinstance(value, str) and value for value in values):
                return InvocationNode("workflow", *values)
    return InvocationNode("unknown")
