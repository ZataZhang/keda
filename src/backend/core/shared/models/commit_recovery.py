"""受控提交子图的恢复参数。指令与限额随节点冻结，执行权限由调用方核对。"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveInt, StringConstraints

from backend.core.shared.models.workflow import WorkflowDefinition

NodeInstruction = Annotated[str, StringConstraints(pattern=r"\S", max_length=8000)]


class DiagnosisPolicy(BaseModel):
    """随诊断图冻结的授权上限，切换候选不能重置。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    max_rounds: int = Field(ge=1, le=20)
    stalled_after: int = Field(ge=1, le=20)
    allow_switch: bool
    wait_seconds: int = Field(ge=0, le=300)


class CommitRecoveryPolicy(BaseModel):
    """实现节点的分类恢复指引与上限，空限额继承当前仓库的执行配置。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    max_repairs: NonNegativeInt | None
    max_interruptions: NonNegativeInt | None
    diagnose_after: PositiveInt | None = None
    fresh_session_after: PositiveInt
    stalled: NodeInstruction
    prd_context: NodeInstruction
    implementation: NodeInstruction
    baseline: NodeInstruction
    prd_delivery: NodeInstruction
    evidence: NodeInstruction
    verification: NodeInstruction

    def delivery_instructions(self, focus: str | None) -> str | None:
        """未知故障沿用仓库检查指引，禁止用故障文本访问任意属性。"""
        return {
            "implementation": self.implementation,
            "baseline": self.baseline,
            "prd_delivery": self.prd_delivery,
            "evidence": self.evidence,
        }.get(focus or "")

    @classmethod
    def from_graph(cls, graph: WorkflowDefinition) -> CommitRecoveryPolicy:
        """从受控提交图提取实现节点策略，供阶段启动和中断对账共用。"""
        return cls.model_validate(commit_parameters(graph, "delivery.implement")["recovery_policy"])


def commit_parameters(graph: WorkflowDefinition, capability: str) -> dict[str, object]:
    """只读取提交子图内唯一匹配的能力，不按节点显示名猜测。"""
    matches = [node for node in graph.nodes if node.capability == capability]
    if graph.id != "commit-stages" or len(matches) != 1:
        raise ValueError(f"提交子图必须包含唯一的 {capability}。")
    return matches[0].parameters
