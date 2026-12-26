"""在一条已有连线上插入节点，并构造可一次保存的候选图。"""

from __future__ import annotations

import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowNodeKind,
)
from backend.core.use_cases.workflow_definitions import (
    ApplyWorkflowRequest,
    WorkflowDefinitionError,
    WorkflowDefinitionService,
)

_NON_PASS_RESULTS = frozenset(
    {
        "failed",
        "blocked",
        "needs_human",
        "waiting",
        "rework",
        "unknown",
        "needs_reconciliation",
    }
)
_PASS_RESULTS = frozenset(
    {
        "success",
        "succeeded",
        "approved",
        "passed",
        "claimed",
        "ready",
        "created",
        "completed",
        "repaired",
        "unchanged_success",
        "changed",
        "repairable",
        "issue",
        "prd",
        "draft_pr",
    }
)


@dataclass(frozen=True)
class InsertWorkflowNodeRequest:
    """一次插入所需的仓库、选边条件和新节点。"""

    repository_root: Path
    workflow_id: str
    node: WorkflowNode
    continue_on: str
    after_node: str | None
    before_node: str | None
    on_result: str | None
    expected_revision: str | None


@dataclass(frozen=True)
class InsertWorkflowNodeResult:
    """插入成功后的定义与被替换连线。"""

    definition: WorkflowDefinition
    replaced_edge: WorkflowEdge
    inserted_edges: tuple[WorkflowEdge, WorkflowEdge]


@dataclass(frozen=True)
class InsertNodeShortcut:
    """CLI 快捷方式解析后的节点与继续结果。"""

    node: WorkflowNode
    continue_on: str


@dataclass(frozen=True)
class InsertShortcutRequest:
    """互斥的节点快捷方式或规格文件输入。"""

    node_id: str | None
    node_name: str | None
    command_text: str | None
    prompt_text: str | None
    agent_name: str | None
    node_type: str | None
    spec_node: WorkflowNode | None
    continue_on: str | None


def parse_command_argv(command_text: str) -> list[str]:
    """按 POSIX 引号规则拆分命令，不插值、不展开通配符。

    Args:
        command_text: 用户给出的命令字符串。

    Returns:
        非空参数数组。

    Raises:
        WorkflowDefinitionError: 引号不配对或拆分结果为空。
    """
    try:
        argv = shlex.split(command_text, posix=True)
    except ValueError as exc:
        raise WorkflowDefinitionError(f"命令引号无效：{exc}") from exc
    if not argv or any(not argument for argument in argv):
        raise WorkflowDefinitionError("命令必须拆出至少一个非空参数。")
    return argv


def build_shortcut_node(request: InsertShortcutRequest) -> InsertNodeShortcut:
    """把互斥的快捷方式或规格文件收成一个节点和继续结果。

    Args:
        request: 快捷方式参数或完整节点规格。

    Returns:
        待插入节点及其通过后的结果名。
    """
    provided_modes = [
        request.command_text is not None,
        request.prompt_text is not None,
        request.node_type is not None,
        request.spec_node is not None,
    ]
    if sum(provided_modes) != 1:
        raise WorkflowDefinitionError(
            "必须且只能提供一种节点：--command、--prompt、--type human-review 或 --spec。"
        )
    if request.spec_node is not None:
        if (
            request.node_id is not None
            or request.node_name is not None
            or request.agent_name is not None
        ):
            raise WorkflowDefinitionError("使用 --spec 时不要叠加快捷参数。")
        if not request.continue_on:
            raise WorkflowDefinitionError("使用 --spec 时必须提供 --continue-on。")
        return InsertNodeShortcut(request.spec_node, request.continue_on)
    if request.continue_on is not None:
        raise WorkflowDefinitionError("快捷方式已固定继续结果，不要再传 --continue-on。")
    if not request.node_id:
        raise WorkflowDefinitionError("快捷方式必须提供 --id。")
    display_name = request.node_name or request.node_id
    if request.command_text is not None:
        if request.agent_name is not None:
            raise WorkflowDefinitionError("--agent 只能与 --prompt 一起使用。")
        return InsertNodeShortcut(
            WorkflowNode(
                id=request.node_id,
                name=display_name,
                kind=WorkflowNodeKind.TOOL,
                capability="tool.command",
                parameters={"argv": parse_command_argv(request.command_text)},
            ),
            "succeeded",
        )
    if request.prompt_text is not None:
        parameters: dict[str, object] = {
            "role": "security_review",
            "instructions": request.prompt_text,
        }
        if request.agent_name:
            parameters["agent"] = request.agent_name
        return InsertNodeShortcut(
            WorkflowNode(
                id=request.node_id,
                name=display_name,
                kind=WorkflowNodeKind.AGENT,
                capability="agent.lifecycle",
                inputs={"issue_number": {"source": "trigger"}},
                parameters=parameters,
            ),
            "approved",
        )
    if request.node_type != "human-review":
        raise WorkflowDefinitionError("--type 目前只接受 human-review。")
    if request.agent_name is not None:
        raise WorkflowDefinitionError("--agent 只能与 --prompt 一起使用。")
    return InsertNodeShortcut(
        WorkflowNode(
            id=request.node_id,
            name=display_name,
            kind=WorkflowNodeKind.WAIT,
            capability="wait.human_review",
        ),
        "approved",
    )


def select_insert_edge(
    definition: WorkflowDefinition,
    *,
    after_node: str | None,
    before_node: str | None,
    on_result: str | None,
) -> WorkflowEdge:
    """选出恰好一条待拆开的已有连线。

    Args:
        definition: 当前工作流定义。
        after_node: 原连线来源节点。
        before_node: 原连线目标节点。
        on_result: 原连线结果名。

    Returns:
        唯一匹配的连线。
    """
    if not after_node and not before_node:
        raise WorkflowDefinitionError("插入必须提供 --after 或 --before。")
    matched_edges = [
        workflow_edge
        for workflow_edge in definition.edges
        if (after_node is None or workflow_edge.source == after_node)
        and (before_node is None or workflow_edge.target == before_node)
        and (on_result is None or workflow_edge.on_result == on_result)
    ]
    if len(matched_edges) == 1:
        return matched_edges[0]
    candidate_edges = matched_edges or [
        workflow_edge
        for workflow_edge in definition.edges
        if (after_node is None or workflow_edge.source == after_node)
        and (before_node is None or workflow_edge.target == before_node)
    ]
    candidate_lines = [
        f"{workflow_edge.source} --{workflow_edge.on_result}--> {workflow_edge.target}"
        for workflow_edge in candidate_edges
    ]
    if not candidate_lines:
        raise WorkflowDefinitionError(
            "没有匹配的已有连线。请用 --after、--before 或 --on 指定一条现有边；"
            "首尾扩展请继续使用 node add 与 connect。"
        )
    listed = "；".join(candidate_lines)
    raise WorkflowDefinitionError(
        f"匹配到 {len(matched_edges)} 条连线，必须恰好一条。候选：{listed}。"
        "请补上 --after、--before 或 --on 后再保存。"
    )


def validate_continue_result(
    capability: WorkflowCapability,
    continue_on: str,
) -> None:
    """确认继续结果是能力可返回的实际通过结果。

    Args:
        capability: 新节点能力。
        continue_on: 通过后连向原目标的结果名。
    """
    if continue_on not in capability.outputs:
        raise WorkflowDefinitionError(
            f"能力 {capability.id} 不能返回 {continue_on}。无法确认继续条件时请改用 workflow apply。"
        )
    if continue_on in _NON_PASS_RESULTS or continue_on not in _PASS_RESULTS:
        raise WorkflowDefinitionError(
            f"{continue_on} 不是可继续的通过结果。等待、拒绝、失败和数据字段都不能作为 --continue-on；"
            "请改用 workflow apply。"
        )


def node_uses_previous_input(workflow_node: WorkflowNode) -> bool:
    """判断节点是否依赖直接上一步输出。"""

    def contains_previous(value: object) -> bool:
        if isinstance(value, Mapping):
            if value == {"source": "previous"}:
                return True
            return any(contains_previous(child_value) for child_value in value.values())
        if isinstance(value, list):
            return any(contains_previous(child_value) for child_value in value)
        return False

    return contains_previous(workflow_node.inputs)


def insert_workflow_node(
    service: WorkflowDefinitionService,
    request: InsertWorkflowNodeRequest,
) -> InsertWorkflowNodeResult:
    """选中唯一连线，校验候选图，再按读取版本一次保存。

    Args:
        service: 已装配的定义服务。
        request: 仓库、选边条件、新节点和可选预期 revision。

    Returns:
        保存后的定义与连线差异。
    """
    current_definition, definition_source = service.get(
        request.repository_root, request.workflow_id
    )
    if definition_source != "repository":
        raise FileExistsError(f"内置工作流 {request.workflow_id} 不能直接修改，请先复制到仓库。")
    capability_spec = service.capabilities.get(request.node.capability)
    if capability_spec is None:
        raise WorkflowDefinitionError(
            f"节点 {request.node.id} 引用了未知能力：{request.node.capability}。"
        )
    validate_continue_result(capability_spec, request.continue_on)
    replaced_edge = select_insert_edge(
        current_definition,
        after_node=request.after_node,
        before_node=request.before_node,
        on_result=request.on_result,
    )
    candidate_definition, inserted_edges = rewrite_definition_for_insert(
        current_definition,
        replaced_edge=replaced_edge,
        inserted_node=request.node,
        continue_on=request.continue_on,
    )
    saved_definition = service.apply(
        ApplyWorkflowRequest(
            request.repository_root,
            candidate_definition,
            request.expected_revision or current_definition.revision,
        )
    )
    return InsertWorkflowNodeResult(
        definition=saved_definition,
        replaced_edge=replaced_edge,
        inserted_edges=inserted_edges,
    )


def rewrite_definition_for_insert(
    definition: WorkflowDefinition,
    *,
    replaced_edge: WorkflowEdge,
    inserted_node: WorkflowNode,
    continue_on: str,
) -> tuple[WorkflowDefinition, tuple[WorkflowEdge, WorkflowEdge]]:
    """用两条新连线替换选中边，并保留其余图结构。

    Args:
        definition: 当前定义。
        replaced_edge: 被拆开的原连线。
        inserted_node: 新节点。
        continue_on: 新节点通过后的结果名。

    Returns:
        候选定义与两条新连线。
    """
    if any(workflow_node.id == inserted_node.id for workflow_node in definition.nodes):
        raise WorkflowDefinitionError(f"节点 ID 重复：{inserted_node.id}。")
    target_node = next(
        workflow_node
        for workflow_node in definition.nodes
        if workflow_node.id == replaced_edge.target
    )
    if node_uses_previous_input(target_node):
        previous_fields = sorted(
            field_name
            for field_name, field_value in target_node.inputs.items()
            if field_value == {"source": "previous"}
        )
        field_text = "、".join(previous_fields) or "previous"
        raise WorkflowDefinitionError(
            f"节点 {target_node.id} 的输入 {field_text} 依赖直接上一步 "
            f"{replaced_edge.source}，插入会更换该来源。请改用完整 apply 显式调整。"
        )
    incoming_edge = WorkflowEdge(
        source=replaced_edge.source,
        on_result=replaced_edge.on_result,
        target=inserted_node.id,
    )
    outgoing_edge = WorkflowEdge(
        source=inserted_node.id,
        on_result=continue_on,
        target=replaced_edge.target,
    )
    rewritten_edges = [
        incoming_edge if workflow_edge == replaced_edge else workflow_edge
        for workflow_edge in definition.edges
    ]
    rewritten_edges.append(outgoing_edge)
    candidate_definition = WorkflowDefinition.model_validate(
        definition.model_dump(mode="json")
        | {
            "nodes": [
                *[workflow_node.model_dump(mode="json") for workflow_node in definition.nodes],
                inserted_node.model_dump(mode="json"),
            ],
            "edges": [workflow_edge.model_dump(mode="json") for workflow_edge in rewritten_edges],
        }
    )
    return candidate_definition, (incoming_edge, outgoing_edge)


__all__ = [
    "InsertNodeShortcut",
    "InsertShortcutRequest",
    "InsertWorkflowNodeRequest",
    "InsertWorkflowNodeResult",
    "build_shortcut_node",
    "insert_workflow_node",
    "node_uses_previous_input",
    "parse_command_argv",
    "rewrite_definition_for_insert",
    "select_insert_edge",
    "validate_continue_result",
]
