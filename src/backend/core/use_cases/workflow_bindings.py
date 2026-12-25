"""解析工作流激活输入与上游输出的绑定。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from backend.core.shared.models.workflow import WorkflowNodeExecution, WorkflowNodeState


def resolve_workflow_bindings(
    bindings: Mapping[str, object],
    *,
    trigger_inputs: Mapping[str, object],
    executions: Sequence[WorkflowNodeExecution],
    previous_outputs: Mapping[str, object] | None = None,
    saved_inputs: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """将 trigger 和上游节点输出引用解析成实际节点输入。"""
    latest_outputs: dict[str, dict[str, object]] = {}
    for execution in executions:
        if execution.state in {
            WorkflowNodeState.SUCCEEDED,
            WorkflowNodeState.FAILED,
        }:
            latest_outputs[execution.node_id] = execution.outputs

    def resolve(
        value: object,
        binding_name: str | None = None,
        saved_value: object | None = None,
    ) -> object:
        if isinstance(value, Mapping):
            if value == {"source": "previous"}:
                # 调度时绑定触发边的输出，执行或重启后只读取该次激活已保存的输入。
                if saved_value is not None:
                    return saved_value
                if not binding_name or not previous_outputs or binding_name not in previous_outputs:
                    raise ValueError(f"当前上游节点未产生所需输出 {binding_name}。")
                return previous_outputs[binding_name]
            if value == {"source": "trigger"}:
                if saved_value is not None:
                    return saved_value
                if binding_name is not None and binding_name in trigger_inputs:
                    return trigger_inputs[binding_name]
                return dict(trigger_inputs)
            if set(value) == {"node", "output"}:
                if saved_value is not None:
                    return saved_value
                source_node_id = str(value["node"])
                output_name = str(value["output"])
                source_outputs = latest_outputs.get(source_node_id, {})
                if output_name not in source_outputs:
                    raise ValueError(f"上游节点 {source_node_id} 未产生所需输出 {output_name}。")
                return source_outputs[output_name]
            saved_mapping = saved_value if isinstance(saved_value, Mapping) else {}
            return {
                str(key): resolve(
                    child_value,
                    str(key),
                    saved_mapping.get(key) if saved_mapping else None,
                )
                for key, child_value in value.items()
            }
        if isinstance(value, list):
            saved_items = saved_value if isinstance(saved_value, list) else []
            return [
                resolve(
                    child_value,
                    binding_name,
                    saved_items[child_index] if child_index < len(saved_items) else None,
                )
                for child_index, child_value in enumerate(value)
            ]
        return value

    saved_mapping = saved_inputs or {}
    return {
        binding_name: resolve(
            binding_value,
            binding_name,
            saved_mapping.get(binding_name) if binding_name in saved_mapping else None,
        )
        for binding_name, binding_value in bindings.items()
    }
