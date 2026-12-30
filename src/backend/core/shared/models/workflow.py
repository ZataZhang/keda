"""可配置工作流定义与运行事实模型。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import PurePath, PureWindowsPath
from enum import StrEnum
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator


RepairAction = Literal["pass", "retry", "repair_self", "delegate", "blocked"]


class RepairPolicy(BaseModel):
    """冻结定义限定的动作及候选；委派范围只接受显式预设。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    actions: list[RepairAction] = Field(min_length=1, max_length=5)
    delegates: list[str] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def validate_options(self) -> Self:
        """拒绝重复项及没有目标的委派。"""
        if len(set(self.actions)) != len(self.actions) or "pass" not in self.actions:
            raise ValueError("动作不可重复且必须保留 pass")
        if (
            ("delegate" in self.actions) != bool(self.delegates)
            or any(not name.strip() or name != name.strip() for name in self.delegates)
            or len(set(self.delegates)) != len(self.delegates)
        ):
            raise ValueError("delegate 必须与唯一的授权预设列表同时配置")
        return self


class WorkflowNodeKind(StrEnum):
    """工作流节点的执行类别。"""

    AGENT = "agent"
    TOOL = "tool"
    WAIT = "wait"


class WorkflowRunState(StrEnum):
    """工作流运行的持久状态。"""

    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    NEEDS_RECONCILIATION = "needs_reconciliation"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WorkflowNodeState(StrEnum):
    """单次节点激活的持久状态。"""

    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    NEEDS_RECONCILIATION = "needs_reconciliation"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class LocalRecoveryPolicy(BaseModel):
    """受信能力的局部恢复边界，未知副作用按不安全处理。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    handler: Literal["evidence"]
    version: str = Field(min_length=1)
    writes_source: StrictBool = True
    calls_model: StrictBool = True
    writes_remote: StrictBool = True

    @property
    def allows_local_replay(self) -> bool:
        """仅授权明确排除了三类副作用的处理器。"""
        return not (self.writes_source or self.calls_model or self.writes_remote)


class WorkflowCapability(BaseModel):
    """注册能力的可发现描述。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,95}$")
    version: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    kind: WorkflowNodeKind
    description: str = Field(min_length=1, max_length=500)
    inputs: dict[str, str] = Field(default_factory=dict)
    parameters: dict[str, object] = Field(default_factory=dict)
    outputs: dict[str, str] = Field(default_factory=dict)
    recovery: str = Field(min_length=1, max_length=120)
    repeatable: bool = False
    local_recovery: LocalRecoveryPolicy | None = None


class WorkflowNode(BaseModel):
    """工作流中的可复用节点实例。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")
    name: str = Field(min_length=1, max_length=160)
    kind: WorkflowNodeKind
    capability: str = Field(pattern=r"^[a-z][a-z0-9_.-]{1,95}$")
    inputs: dict[str, object] = Field(default_factory=dict)
    parameters: dict[str, object] = Field(default_factory=dict)
    retry_budget: StrictInt = Field(default=0, ge=0, le=100)
    max_activations: StrictInt | None = Field(default=None, gt=0, le=1000)
    budget_seconds: StrictInt | None = Field(default=None, gt=0, le=31_536_000)
    trigger: str | None = Field(default=None, min_length=1, max_length=120)


class WorkflowEdge(BaseModel):
    """按节点结果选择的有向连接。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")
    on_result: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,95}$")
    target: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$")


class WorkflowRunBudget(BaseModel):
    """整个运行共享的绝对时间、Goal 轮次和 token 上限。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seconds: StrictInt | None = Field(default=None, gt=0, le=31_536_000)
    tokens: StrictInt | None = Field(default=None, gt=0)
    max_turns: StrictInt | None = Field(default=None, gt=0, le=1000)


class WorkflowGoal(BaseModel):
    """Agent 节点按已验证驱动和真实完成证据续做的冻结配置。"""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    strategy: Literal["auto", "native", "managed"] = "auto"
    objective: str = Field(min_length=1, max_length=8000)
    expected_outputs: tuple[str, ...] = Field(default_factory=tuple, max_length=32)
    checks: tuple[dict[str, object], ...] = Field(default_factory=tuple, max_length=32)
    max_turns: StrictInt = Field(default=4, ge=1, le=20)
    token_budget: StrictInt = Field(default=90000, ge=1, le=1000000)
    no_progress_turns: StrictInt = Field(default=2, gt=0, le=100)


class WorkflowLoop(BaseModel):
    """标注现有节点、唯一检查与唯一返工边的有限分组。"""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
    members: tuple[str, ...] = Field(min_length=1, max_length=64)
    entry: str
    check: str
    rework_target: str
    max_iterations: StrictInt = Field(gt=0, le=100)

    @model_validator(mode="after")
    def _validate_unique_members(self) -> WorkflowLoop:
        """拒绝重复组员，避免同一节点承担多个轮次身份。"""
        if len(set(self.members)) != len(self.members):
            raise ValueError(f"Loop {self.id} 的 members 必须唯一。")
        return self


class WorkflowDefinition(BaseModel):
    """持久化的工作流定义。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}$")
    revision: str = Field(min_length=1, max_length=128)
    trigger: str = Field(min_length=1, max_length=120)
    run_budget: WorkflowRunBudget | None = None
    nodes: tuple[WorkflowNode, ...] = Field(min_length=1, max_length=256)
    edges: tuple[WorkflowEdge, ...] = Field(default_factory=tuple, max_length=1024)
    loops: tuple[WorkflowLoop, ...] = Field(default_factory=tuple, max_length=64)


class WorkflowRun(BaseModel):
    """与定义 revision 绑定的运行快照。"""

    @property
    def is_supervision_child(self) -> bool:
        """监督子运行只允许由持有工单的主图调度。"""
        return (
            self.workflow_id == "pr-supervision"
            and self.selection_source == "builtin_default"
            and self.issue_number is None
            and bool(self.trigger_inputs.get("parent_run_id"))
        )

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    repository_id: str
    issue_number: int | None = None
    workflow_id: str
    selection_source: str = "unknown"
    revision: str
    definition_digest: str
    frozen_definition: WorkflowDefinition
    state: WorkflowRunState
    trigger_inputs: dict[str, object] = Field(default_factory=dict)
    explicit_invocation_overrides: dict[str, object] = Field(default_factory=dict)
    created_at: str
    updated_at: str
    current_commit: str | None = None


class WorkflowNodeExecution(BaseModel):
    """工作流节点的一次激活和其恢复位置。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    execution_id: str
    run_id: str
    node_id: str
    activation_index: int = Field(ge=1)
    state: WorkflowNodeState
    input_fingerprint: str
    inputs: dict[str, object] = Field(default_factory=dict)
    outputs: dict[str, object] = Field(default_factory=dict)
    result: str | None = None
    checkpoint: dict[str, object] | None = None
    resume_after: str | None = None
    deadline: str | None = None
    created_at: str
    updated_at: str


class WorkflowNodeAttempt(BaseModel):
    """一次实际能力调用及其当时生效的配置。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    attempt_id: str
    execution_id: str
    attempt_index: int = Field(ge=1)
    state: Literal["running", "succeeded", "failed", "unknown"]
    effective_agent_config: dict[str, object] | None = None
    invocation_id: str | None = None
    error_summary: str | None = None
    started_at: str
    finished_at: str | None = None


@dataclass(frozen=True)
class WorkflowWaitingCheckpoint:
    """一次节点等待事务及其可选失败尝试。"""

    execution_id: str
    checkpoint: dict[str, object]
    resume_after: str
    deadline: str
    result: str
    outputs: dict[str, object]
    attempt_id: str | None = None
    attempt_state: Literal["succeeded", "failed"] = "succeeded"
    error_summary: str | None = None


def workflow_definition_digest(definition: WorkflowDefinition) -> str:
    """计算不包含 revision 字段的规范化定义摘要。"""
    return _digest_fields(definition, {"revision"})


def matches_delivery_definition(frozen: WorkflowDefinition, current: WorkflowDefinition) -> bool:
    """核对内置交付图正文和版本，兼容预算和循环字段引入前生成的摘要。

    Args:
        frozen: 原运行持久化的定义。
        current: 当前包内受信任的定义。

    Returns:
        正文一致且版本来自当前或兼容的旧版编码时返回真。
    """
    # v5 只有 PRD 选择参数缺省。仍校验完整旧正文与旧摘要，绝不把新策略补进运行。
    if (
        current.id == "commit-stages"
        and current.revision == "builtin-v6"
        and all("repair_decision" not in node.parameters for node in frozen.nodes)
    ):
        current = current.model_copy(
            update={
                "nodes": tuple(
                    node.model_copy(
                        update={
                            "parameters": {
                                key: value
                                for key, value in node.parameters.items()
                                if key != "repair_decision"
                            }
                        }
                    )
                    if node.capability == "delivery.prd"
                    else node
                    for node in current.nodes
                )
            }
        )
    if frozen != current.model_copy(update={"revision": frozen.revision}):
        return False
    if frozen.revision == workflow_definition_digest(current):
        return True
    # 仅允许旧版编码省略仍为空的字段，不能跳过有效的循环或预算。
    legacy_fields = []
    if current.run_budget is None:
        legacy_fields.append({"revision", "run_budget"})
    if not current.loops:
        legacy_fields.append({"revision", "loops"})
        if current.run_budget is None:
            legacy_fields.append({"revision", "loops", "run_budget"})
    return any(frozen.revision == _digest_fields(current, fields) for fields in legacy_fields)


def _digest_fields(definition: WorkflowDefinition, excluded: set[str]) -> str:
    canonical_definition_json = json.dumps(
        definition.model_dump(mode="json", exclude=excluded),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical_definition_json.encode("utf-8")).hexdigest()


def is_safe_workflow_relative_path(path_value: str) -> bool:
    """判断工作流命令路径是否为跨平台、非上跳的相对路径。"""
    posix_path = PurePath(path_value)
    windows_path = PureWindowsPath(path_value)
    return (
        bool(path_value.strip())
        and not posix_path.is_absolute()
        and not windows_path.is_absolute()
        and not windows_path.drive
        and ".." not in posix_path.parts
        and ".." not in windows_path.parts
    )


def is_safe_workflow_env_allowlist(value: object) -> bool:
    """判断命令环境白名单是否只包含合法变量名。"""
    return isinstance(value, list) and all(
        isinstance(variable_name, str)
        and re.fullmatch(r"[A-Z_][A-Z0-9_]*", variable_name) is not None
        for variable_name in value
    )


def is_safe_workflow_output_path(path_value: str) -> bool:
    """判断预期产物路径是否为相对路径或受支持的输入路径模板。"""
    template_path = re.sub(r"\{\{inputs\.[a-zA-Z0-9_.-]+}}", "input", path_value)
    return is_safe_workflow_relative_path(template_path)
