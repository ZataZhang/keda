"""工作流定义的版本计算、结构校验与安全更新规则。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from backend.core.use_cases.workflow_agent_policy import node_execution_policy
from backend.core.shared.interfaces.workflow import (
    IWorkflowDefinitionRepository,
    WorkflowRevisionConflict,
)
from backend.core.shared.models.workflow_goal import workflow_goal
from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    is_safe_workflow_env_allowlist,
    is_safe_workflow_output_path,
    is_safe_workflow_relative_path,
    workflow_definition_digest,
)
from backend.core.use_cases.workflow_completion import (
    validate_completion_checks,
    validate_goal_completion_checks,
)
from backend.core.use_cases.workflow_loops import validate_workflow_loops


class WorkflowDefinitionError(ValueError):
    """工作流定义不满足结构或能力契约。"""


@dataclass(frozen=True)
class CreateWorkflowRequest:
    """从内置模板创建仓库级副本的请求。"""

    repository_root: Path
    workflow_id: str
    template_id: str


@dataclass(frozen=True)
class ApplyWorkflowRequest:
    """按预期 revision 应用完整工作流定义的请求。"""

    repository_root: Path
    definition: WorkflowDefinition
    expected_revision: str | None
    create_if_missing: bool = False


@dataclass(frozen=True)
class AddWorkflowNodeRequest:
    """向工作流新增节点的请求。"""

    repository_root: Path
    workflow_id: str
    node: WorkflowNode
    expected_revision: str


@dataclass(frozen=True)
class UpdateWorkflowNodeRequest:
    """更新一个已有节点的请求。"""

    repository_root: Path
    workflow_id: str
    node_id: str
    node: WorkflowNode
    expected_revision: str


@dataclass(frozen=True)
class ConnectWorkflowNodesRequest:
    """添加按结果分流连接的请求。"""

    repository_root: Path
    workflow_id: str
    edge: WorkflowEdge
    expected_revision: str


class WorkflowDefinitionService:
    """为 CLI 和 API 提供同一套工作流读取、校验与版本更新规则。"""

    def __init__(
        self,
        repository: IWorkflowDefinitionRepository,
        capabilities: Mapping[str, WorkflowCapability],
    ) -> None:
        """保存定义仓库端口与唯一能力目录。

        Args:
            repository: 内置与仓库定义的读写端口。
            capabilities: 当前注册的能力描述。
        """
        self._repository = repository
        self._capabilities = capabilities

    @property
    def capabilities(self) -> Mapping[str, WorkflowCapability]:
        """返回只读能力目录快照，供校验和运行调度共用。"""
        return self._capabilities

    def list(self, repository_root: Path) -> list[tuple[WorkflowDefinition, str]]:
        """读取并校验所有定义。

        Args:
            repository_root: 当前目标仓库根目录。

        Returns:
            定义与来源元组。
        """
        definitions = self._repository.list_definitions(repository_root)
        for workflow_definition, _source in definitions:
            validate_workflow_definition(workflow_definition, self._capabilities)
        return definitions

    def get(self, repository_root: Path, workflow_id: str) -> tuple[WorkflowDefinition, str]:
        """读取并校验一个定义。

        Args:
            repository_root: 当前目标仓库根目录。
            workflow_id: 工作流稳定 ID。

        Returns:
            工作流定义及来源。
        """
        definition_and_source = self._repository.get_definition(repository_root, workflow_id)
        validate_workflow_definition(definition_and_source[0], self._capabilities)
        return definition_and_source

    def validate(self, repository_root: Path, workflow_id: str) -> WorkflowDefinition:
        """读取并验证一个定义，返回可执行定义。

        Args:
            repository_root: 当前目标仓库根目录。
            workflow_id: 工作流稳定 ID。

        Returns:
            通过能力目录校验的工作流定义。
        """
        return self.get(repository_root, workflow_id)[0]

    def builtin(self, template_id: str) -> WorkflowDefinition:
        """只读加载随包模板，避免仓库同名定义遮蔽内置默认。

        Args:
            template_id: 随包模板标识。

        Returns:
            已通过能力目录校验的定义。
        """
        definition = self._repository.get_builtin_template(template_id)
        validate_workflow_definition(definition, self._capabilities)
        return definition

    def create(self, request: CreateWorkflowRequest) -> WorkflowDefinition:
        """从只读内置模板创建独立仓库副本。

        Args:
            request: 仓库、目标 ID 和内置模板 ID。

        Returns:
            新建且已持久化的工作流定义。
        """
        if any(
            existing_definition.id == request.workflow_id
            for existing_definition, _source in self._repository.list_definitions(
                request.repository_root
            )
        ):
            raise FileExistsError(f"工作流 ID {request.workflow_id} 已存在。")
        builtin_definition = self.builtin(request.template_id)
        copied_definition = WorkflowDefinition.model_validate(
            builtin_definition.model_dump(mode="json")
            | {"id": request.workflow_id, "revision": "pending"}
        )
        validate_workflow_definition(copied_definition, self._capabilities)
        return self._repository.save_definition(request.repository_root, copied_definition, None)

    def apply(self, request: ApplyWorkflowRequest) -> WorkflowDefinition:
        """校验并按预期 revision 原子应用完整定义。

        Args:
            request: 完整定义、仓库和预期 revision。

        Returns:
            新 revision 的已保存定义。
        """
        try:
            _existing_definition, existing_source = self._repository.get_definition(
                request.repository_root, request.definition.id
            )
        except FileNotFoundError:
            existing_source = "missing"
        if request.create_if_missing and request.expected_revision is not None:
            raise WorkflowDefinitionError("--create 不能与 --expected-revision 同时使用。")
        if existing_source == "missing" and not request.create_if_missing:
            raise FileNotFoundError(f"工作流 {request.definition.id} 不存在；新建请使用 --create。")
        if existing_source != "missing" and request.create_if_missing:
            raise FileExistsError(
                f"工作流 ID {request.definition.id} 已存在；更新请使用 --expected-revision。"
            )
        if existing_source == "builtin":
            raise FileExistsError(f"内置工作流 {request.definition.id} 不能覆盖。")
        if existing_source == "repository" and request.expected_revision is None:
            raise WorkflowDefinitionError("更新已有工作流必须提供 --expected-revision。")
        versioned_definition = with_workflow_revision(request.definition)
        validate_workflow_definition(versioned_definition, self._capabilities)
        return self._repository.save_definition(
            request.repository_root,
            versioned_definition,
            request.expected_revision,
        )

    def add_node(self, request: AddWorkflowNodeRequest) -> WorkflowDefinition:
        """新增节点并使用与完整 apply 相同的 revision 校验。

        Args:
            request: 工作流 ID、节点内容和预期 revision。

        Returns:
            新 revision 的工作流定义。
        """
        current_definition = self.validate(request.repository_root, request.workflow_id)
        definition_payload = current_definition.model_dump(mode="json")
        candidate_definition = WorkflowDefinition.model_validate(
            definition_payload
            | {"nodes": [*definition_payload["nodes"], request.node.model_dump(mode="json")]}
        )
        return self.apply(
            ApplyWorkflowRequest(
                request.repository_root,
                candidate_definition,
                request.expected_revision,
            )
        )

    def update_node(self, request: UpdateWorkflowNodeRequest) -> WorkflowDefinition:
        """更新一个节点但保留其稳定 ID。

        Args:
            request: 工作流、节点身份、新内容和预期 revision。

        Returns:
            新 revision 的工作流定义。
        """
        if request.node.id != request.node_id:
            raise WorkflowDefinitionError("节点更新不能改变稳定 node_id。")
        current_definition = self.validate(request.repository_root, request.workflow_id)
        replacement_found = False
        updated_nodes: list[dict[str, object]] = []
        for workflow_node in current_definition.nodes:
            if workflow_node.id == request.node_id:
                replacement_found = True
                updated_nodes.append(request.node.model_dump(mode="json"))
            else:
                updated_nodes.append(workflow_node.model_dump(mode="json"))
        if not replacement_found:
            raise FileNotFoundError(
                f"工作流 {request.workflow_id} 中找不到节点 {request.node_id}。"
            )
        candidate_definition = WorkflowDefinition.model_validate(
            current_definition.model_dump(mode="json") | {"nodes": updated_nodes}
        )
        return self.apply(
            ApplyWorkflowRequest(
                request.repository_root,
                candidate_definition,
                request.expected_revision,
            )
        )

    def connect(self, request: ConnectWorkflowNodesRequest) -> WorkflowDefinition:
        """添加一条结果连接并重新校验整个图。

        Args:
            request: 工作流、连接和预期 revision。

        Returns:
            新 revision 的工作流定义。
        """
        current_definition = self.validate(request.repository_root, request.workflow_id)
        definition_payload = current_definition.model_dump(mode="json")
        candidate_definition = WorkflowDefinition.model_validate(
            definition_payload
            | {"edges": [*definition_payload["edges"], request.edge.model_dump(mode="json")]}
        )
        return self.apply(
            ApplyWorkflowRequest(
                request.repository_root,
                candidate_definition,
                request.expected_revision,
            )
        )


def with_workflow_revision(definition: WorkflowDefinition) -> WorkflowDefinition:
    """返回 revision 等于当前定义内容摘要的不可变副本。

    Args:
        definition: 待版本化的工作流定义。

    Returns:
        revision 已更新的定义。
    """
    return definition.model_copy(update={"revision": workflow_definition_digest(definition)})


def validate_workflow_definition(
    definition: WorkflowDefinition,
    capabilities: Mapping[str, WorkflowCapability],
) -> None:
    """校验节点身份、能力、输入引用、结果边和有界循环。

    Args:
        definition: 待校验的工作流定义。
        capabilities: 能力 ID 到已注册描述的映射。

    Raises:
        WorkflowDefinitionError: 任一引用无效、能力不匹配或循环无界。
    """
    nodes_by_id: dict[str, WorkflowNode] = {}
    for workflow_node in definition.nodes:
        if workflow_node.id in nodes_by_id:
            raise WorkflowDefinitionError(f"节点 ID 重复：{workflow_node.id}。")
        nodes_by_id[workflow_node.id] = workflow_node
        capability_spec = capabilities.get(workflow_node.capability)
        if capability_spec is None:
            raise WorkflowDefinitionError(
                f"节点 {workflow_node.id} 引用了未知能力：{workflow_node.capability}。"
            )
        if workflow_node.kind != capability_spec.kind:
            raise WorkflowDefinitionError(
                f"节点 {workflow_node.id} 的 kind={workflow_node.kind.value} 与能力 "
                f"{workflow_node.capability} 的 kind={capability_spec.kind.value} 不一致。"
            )
        unknown_inputs = sorted(set(workflow_node.inputs) - set(capability_spec.inputs))
        if unknown_inputs:
            raise WorkflowDefinitionError(
                f"节点 {workflow_node.id} 有未知输入：{', '.join(unknown_inputs)}。"
            )
        missing_inputs = sorted(
            input_name
            for input_name, input_description in capability_spec.inputs.items()
            if input_description.startswith("required:") and input_name not in workflow_node.inputs
        )
        if missing_inputs:
            raise WorkflowDefinitionError(
                f"节点 {workflow_node.id} 缺少必填输入：{', '.join(missing_inputs)}。"
            )
        unknown_parameters = sorted(set(workflow_node.parameters) - set(capability_spec.parameters))
        if unknown_parameters:
            raise WorkflowDefinitionError(
                f"节点 {workflow_node.id} 有未知参数：{', '.join(unknown_parameters)}。"
            )
        if "execution_policy" in workflow_node.parameters:
            try:
                node_execution_policy(workflow_node)
            except ValueError as exc:
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 execution_policy 配置无效：{exc}"
                ) from exc
        for parameter_name, parameter_schema in capability_spec.parameters.items():
            if not isinstance(parameter_schema, Mapping):
                continue
            if parameter_schema.get("required") and parameter_name not in workflow_node.parameters:
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 缺少必填参数：{parameter_name}。"
                )
            allowed_values = parameter_schema.get("enum")
            parameter_value = workflow_node.parameters.get(parameter_name)
            if (
                isinstance(allowed_values, list)
                and parameter_name in workflow_node.parameters
                and parameter_value not in allowed_values
            ):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的参数 {parameter_name} 只接受："
                    f"{', '.join(str(value) for value in allowed_values)}。"
                )
        if workflow_node.capability == "agent.lifecycle":
            try:
                workflow_goal(workflow_node)
            except ValueError as exc:
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 Goal 配置无效：{exc}"
                ) from exc
        if workflow_node.capability == "tool.command":
            argv = workflow_node.parameters.get("argv")
            if (
                not isinstance(argv, list)
                or not argv
                or any(not isinstance(argument, str) or not argument.strip() for argument in argv)
            ):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 tool.command argv 必须是非空字符串数组。"
                )
            cwd_value = workflow_node.parameters.get("cwd", ".")
            if not isinstance(cwd_value, str) or not is_safe_workflow_relative_path(cwd_value):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 tool.command cwd 必须是仓库内相对路径。"
                )
            timeout_value = workflow_node.parameters.get("timeout_seconds", 300)
            if type(timeout_value) is not int or not 1 <= timeout_value <= 3600:
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 tool.command timeout_seconds 必须在 1 到 3600 之间。"
                )
            expected_outputs = workflow_node.parameters.get("expected_outputs", [])
            if not isinstance(expected_outputs, list) or any(
                not isinstance(output_path, str) or not is_safe_workflow_output_path(output_path)
                for output_path in expected_outputs
            ):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 tool.command expected_outputs 必须是相对路径或输入路径模板数组。"
                )
            env_allowlist = workflow_node.parameters.get("env_allowlist", [])
            if not is_safe_workflow_env_allowlist(env_allowlist):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 tool.command env_allowlist 必须是环境变量名数组。"
                )
        if workflow_node.capability == "tool.completion_check":
            try:
                validate_completion_checks(workflow_node.parameters.get("checks"))
            except ValueError as exc:
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的完成条件无效：{exc}"
                ) from exc
            baseline_binding = workflow_node.inputs.get("baseline_ref")
            if not (
                isinstance(baseline_binding, Mapping)
                and (
                    (
                        set(baseline_binding) == {"node", "output"}
                        and baseline_binding.get("output") == "baseline_ref"
                    )
                    or baseline_binding == {"source": "previous"}
                )
            ):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 必须用 baseline_ref 输入显式引用上游基线。"
                )
        if workflow_node.capability == "agent.lifecycle" and "goal" in workflow_node.parameters:
            try:
                validate_goal_completion_checks(workflow_goal(workflow_node))
            except ValueError as exc:
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 Goal 配置无效：{exc}"
                ) from exc
        if workflow_node.capability == "tool.command":
            reconcile_argv = workflow_node.parameters.get("reconcile_argv")
            if reconcile_argv is not None and (
                not isinstance(reconcile_argv, list)
                or not reconcile_argv
                or any(
                    not isinstance(argument, str) or not argument.strip()
                    for argument in reconcile_argv
                )
            ):
                raise WorkflowDefinitionError(
                    f"节点 {workflow_node.id} 的 reconcile_argv 必须是非空字符串数组。"
                )

    edges_by_source_result: set[tuple[str, str]] = set()
    connected_node_pairs: set[tuple[str, str]] = set()
    incoming_node_ids: set[str] = set()
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in nodes_by_id}
    for workflow_edge in definition.edges:
        source_node = nodes_by_id.get(workflow_edge.source)
        target_node = nodes_by_id.get(workflow_edge.target)
        if source_node is None:
            raise WorkflowDefinitionError(f"连接引用了不存在的来源节点：{workflow_edge.source}。")
        if target_node is None:
            raise WorkflowDefinitionError(f"连接引用了不存在的目标节点：{workflow_edge.target}。")
        source_capability = capabilities[source_node.capability]
        if workflow_edge.on_result not in source_capability.outputs:
            raise WorkflowDefinitionError(
                f"连接 {workflow_edge.source} --{workflow_edge.on_result}--> "
                f"{workflow_edge.target} 引用了能力未声明的结果。"
            )
        edge_identity = (workflow_edge.source, workflow_edge.on_result)
        if edge_identity in edges_by_source_result:
            raise WorkflowDefinitionError(
                f"节点 {workflow_edge.source} 的结果 {workflow_edge.on_result} 有多个去向。"
            )
        edges_by_source_result.add(edge_identity)
        connected_node_pairs.add((workflow_edge.source, workflow_edge.target))
        adjacency[workflow_edge.source].append(workflow_edge.target)
        incoming_node_ids.add(workflow_edge.target)

    graph_index = _WorkflowGraphIndex(
        connected_node_pairs=connected_node_pairs,
        adjacency=adjacency,
        entry_node_ids=set(nodes_by_id) - incoming_node_ids,
    )
    for target_node in definition.nodes:
        _validate_input_references(
            node_id=target_node.id,
            node_inputs=target_node.inputs,
            nodes_by_id=nodes_by_id,
            capabilities=capabilities,
            graph_index=graph_index,
        )

    if not set(nodes_by_id) - incoming_node_ids:
        raise WorkflowDefinitionError("工作流没有入口节点。")
    cyclic_node_ids = _nodes_in_cycles(adjacency)
    for node_id in sorted(cyclic_node_ids):
        if nodes_by_id[node_id].max_activations is None:
            raise WorkflowDefinitionError(f"循环节点 {node_id} 必须声明正数 max_activations。")
    try:
        from backend.core.use_cases.repair_decision import validate_repair_graph

        validate_repair_graph(definition)
        validate_workflow_loops(definition, nodes_by_id, capabilities)
    except ValueError as exc:
        raise WorkflowDefinitionError(str(exc)) from exc


@dataclass(frozen=True)
class _WorkflowGraphIndex:
    """校验输入引用时复用的连线、邻接表和原入口。"""

    connected_node_pairs: set[tuple[str, str]]
    adjacency: Mapping[str, list[str]]
    entry_node_ids: set[str]


def _reachable_node_ids(
    adjacency: Mapping[str, list[str]],
    start_node_ids: set[str],
    *,
    skipped_node_id: str | None = None,
) -> set[str]:
    """从固定入口遍历可达节点；跳过指定来源时不把它当成新入口。"""
    reachable_node_ids: set[str] = set()
    pending_node_ids = [node_id for node_id in start_node_ids if node_id != skipped_node_id]
    while pending_node_ids:
        current_node_id = pending_node_ids.pop()
        if current_node_id in reachable_node_ids or current_node_id == skipped_node_id:
            continue
        reachable_node_ids.add(current_node_id)
        pending_node_ids.extend(adjacency.get(current_node_id, []))
    return reachable_node_ids


def _named_source_dominates_target(
    *,
    source_node_id: str,
    target_node_id: str,
    graph_index: _WorkflowGraphIndex,
) -> bool:
    """判断从来源以外的原入口是否再也到达不了目标。"""
    reachable_from_entries = _reachable_node_ids(graph_index.adjacency, graph_index.entry_node_ids)
    if (
        source_node_id == target_node_id
        or source_node_id not in reachable_from_entries
        or target_node_id not in reachable_from_entries
    ):
        return False
    reachable_without_source = _reachable_node_ids(
        graph_index.adjacency,
        graph_index.entry_node_ids,
        skipped_node_id=source_node_id,
    )
    return target_node_id not in reachable_without_source


def _validate_input_references(
    *,
    node_id: str,
    node_inputs: Mapping[str, object],
    nodes_by_id: Mapping[str, WorkflowNode],
    capabilities: Mapping[str, WorkflowCapability],
    graph_index: _WorkflowGraphIndex,
) -> None:
    """校验输入中的上游输出引用存在且由连接允许到达。"""

    def find_references(value: object, binding_path: str) -> list[tuple[str, str]]:
        """递归提取结构化上游输出引用。"""
        if isinstance(value, Mapping):
            if value == {"source": "previous"}:
                parents = sorted(
                    source
                    for source, target in graph_index.connected_node_pairs
                    if target == node_id
                )
                if not parents or "." in binding_path or "[" in binding_path:
                    raise WorkflowDefinitionError(
                        f"节点 {node_id} 的 previous 输入必须是有上游的顶层字段。"
                    )
                return [(parent, binding_path) for parent in parents]
            if value.get("source") == "trigger" and set(value) == {"source"}:
                return []
            if "node" in value or "output" in value:
                if set(value) != {"node", "output"}:
                    raise WorkflowDefinitionError(
                        f"节点 {node_id} 的输入 {binding_path} 必须只包含 node/output。"
                    )
                source_node_id = value.get("node")
                output_name = value.get("output")
                if not isinstance(source_node_id, str) or not isinstance(output_name, str):
                    raise WorkflowDefinitionError(
                        f"节点 {node_id} 的输入 {binding_path} 必须引用字符串 node/output。"
                    )
                return [(source_node_id, output_name)]
            return [
                reference
                for child_name, child_value in value.items()
                for reference in find_references(child_value, f"{binding_path}.{child_name}")
            ]
        if isinstance(value, list):
            return [
                reference
                for child_index, child_value in enumerate(value)
                for reference in find_references(child_value, f"{binding_path}[{child_index}]")
            ]
        return []

    for binding_name, binding_value in node_inputs.items():
        for source_node_id, output_name in find_references(binding_value, binding_name):
            source_node = nodes_by_id.get(source_node_id)
            if source_node is None:
                raise WorkflowDefinitionError(
                    f"节点 {node_id} 的输入 {binding_name} 引用了不存在的节点 {source_node_id}。"
                )
            if output_name not in capabilities[source_node.capability].outputs:
                raise WorkflowDefinitionError(
                    f"节点 {node_id} 的输入 {binding_name} 引用了节点 {source_node_id} "
                    f"未声明的输出 {output_name}。"
                )
            if (source_node_id, node_id) in graph_index.connected_node_pairs:
                continue
            target_node = nodes_by_id[node_id]
            if target_node.capability == "tool.completion_check" and binding_name == "baseline_ref":
                raise WorkflowDefinitionError(
                    f"节点 {node_id} 的 baseline_ref 必须与生产者 {source_node_id} 直接相连。"
                )
            if not _named_source_dominates_target(
                source_node_id=source_node_id,
                target_node_id=node_id,
                graph_index=graph_index,
            ):
                raise WorkflowDefinitionError(
                    f"节点 {node_id} 的输入 {binding_name} 引用了 {source_node_id} 的 "
                    f"{output_name}，但存在绕过该来源到达目标的路径。"
                )


def _nodes_in_cycles(adjacency: Mapping[str, list[str]]) -> set[str]:
    """返回位于至少一个有向环中的节点。"""
    cyclic_nodes: set[str] = set()
    for candidate_node_id in adjacency:
        pending_node_ids = list(adjacency[candidate_node_id])
        visited_node_ids: set[str] = set()
        while pending_node_ids:
            current_node_id = pending_node_ids.pop()
            if current_node_id == candidate_node_id:
                cyclic_nodes.add(candidate_node_id)
                break
            if current_node_id in visited_node_ids:
                continue
            visited_node_ids.add(current_node_id)
            pending_node_ids.extend(adjacency[current_node_id])
    return cyclic_nodes


__all__ = [
    "AddWorkflowNodeRequest",
    "ApplyWorkflowRequest",
    "WorkflowDefinitionService",
    "ConnectWorkflowNodesRequest",
    "CreateWorkflowRequest",
    "UpdateWorkflowNodeRequest",
    "WorkflowDefinitionError",
    "WorkflowRevisionConflict",
    "validate_workflow_definition",
    "with_workflow_revision",
    "workflow_definition_digest",
]
