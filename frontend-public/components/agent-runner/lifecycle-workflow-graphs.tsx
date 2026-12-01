"use client";

import { useState } from "react";
import "@xyflow/react/dist/style.css";
import { MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import type {
  LifecycleAgentKey,
  LifecycleSettingsRow,
  WorkflowCapabilityEntry,
  WorkflowDefinitionEntry,
  WorkflowDefinitionView,
  WorkflowNodeDefinition,
} from "@/lib/api/types";
import { WorkflowNodeDetail } from "./workflow-node-detail";

interface LifecycleWorkflowGraphsProps {
  rows: LifecycleSettingsRow[];
  bindings: Partial<Record<LifecycleAgentKey, string | null>>;
  workflows: WorkflowDefinitionEntry[];
  capabilities: WorkflowCapabilityEntry[];
  loadError?: string | null;
  onRoleSelect: (role: LifecycleAgentKey, trigger: HTMLButtonElement) => void;
}

/** 从 API 返回的 workflow definition 渲染节点和结果连接。 */
export function LifecycleWorkflowGraphs({
  rows,
  bindings,
  workflows,
  capabilities,
  loadError,
  onRoleSelect,
}: LifecycleWorkflowGraphsProps) {
  const roles = new Map(rows.map((row) => [row.key, row]));
  const capabilityById = new Map(capabilities.map((capability) => [capability.id, capability]));
  const assignedRoles = new Set<LifecycleAgentKey>();
  const [selectedNode, setSelectedNode] = useState<{
    node: WorkflowNodeDefinition;
    definition: WorkflowDefinitionView;
  } | null>(null);

  if (loadError) {
    return <p role="alert" className="text-sm text-destructive">工作流定义加载失败：{loadError}</p>;
  }
  if (workflows.length === 0) {
    return <p className="text-sm text-muted-foreground">当前没有可显示的工作流定义。</p>;
  }

  return (
    <div className="space-y-4">
      {workflows.map(({ definition, source }) => {
        const columns = 5;
        const nodes: Node[] = definition.nodes.map((node, index) => {
          const roleValue = node.parameters.role;
          const role = typeof roleValue === "string" && roles.has(roleValue as LifecycleAgentKey)
            ? roleValue as LifecycleAgentKey
            : undefined;
          const row = role ? roles.get(role) : undefined;
          if (role) assignedRoles.add(role);
          const binding = row && row.key in bindings ? bindings[row.key] : undefined;
          const x = (index % columns) * 220;
          const y = Math.floor(index / columns) * 135;
          return {
            id: node.id,
            position: { x, y },
            sourcePosition: Position.Right,
            targetPosition: Position.Left,
            selectable: false,
            data: {
              label: (
                <div className="nodrag nopan pointer-events-auto rounded-md px-2.5 py-2 text-left">
                  <button
                    type="button"
                    className="block w-full text-left hover:text-primary focus-visible:outline-2"
                    onClick={() => setSelectedNode({ node, definition })}
                    aria-label={`查看 ${node.name} 节点详情`}
                  >
                    <strong className="block">{node.name} ›</strong>
                    <span className="block text-xs text-muted-foreground">{node.capability} · {node.kind}</span>
                  </button>
                  {row ? (
                    <button
                      type="button"
                      className="mt-1 block w-full text-left text-xs text-violet-700 underline-offset-2 hover:underline dark:text-violet-300"
                      onClick={(event) => onRoleSelect(row.key, event.currentTarget)}
                    >
                      {binding !== undefined
                        ? `${binding ?? "解除绑定"} · 待保存`
                        : row.follows_implementation
                          ? "继承实现"
                          : row.preset_name ?? row.effective_agent ?? "Agent 默认"}
                      · 编辑阶段预设
                    </button>
                  ) : null}
                </div>
              ),
            },
            className: "!border-border !bg-card !text-card-foreground",
          };
        });
        const edges: Edge[] = definition.edges.map((edge, index) => ({
          id: `${definition.id}-${index}-${edge.source}-${edge.target}`,
          source: edge.source,
          target: edge.target,
          label: edge.on_result,
          animated: false,
        }));
        const graphHeight = Math.max(250, Math.ceil(nodes.length / columns) * 145);
        const graphWidth = Math.max(
          columns * 220,
          Math.max(...nodes.map((node) => node.position.x + 200)),
        );
        return (
          <section key={definition.id} className="rounded-lg border bg-muted/20 p-3">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold">{definition.id}</h3>
              <span className="rounded bg-muted px-2 py-0.5 text-xs">{source === "builtin" ? "内置模板" : "仓库定义"}</span>
              <code className="text-xs text-muted-foreground">revision {definition.revision}</code>
              <span className="text-xs text-muted-foreground">触发：{definition.trigger}</span>
            </div>
            <div aria-label={`${definition.id} 工作流`} tabIndex={0} className="overflow-x-auto">
              <div className="relative" style={{ width: graphWidth, height: graphHeight }}>
                <ReactFlow
                  nodes={nodes}
                  edges={edges}
                  defaultEdgeOptions={{ markerEnd: { type: MarkerType.ArrowClosed }, selectable: false }}
                  defaultViewport={{ x: 12, y: 22, zoom: 0.85 }}
                  nodesDraggable={false}
                  nodesConnectable={false}
                  panOnDrag={false}
                  zoomOnScroll={false}
                  zoomOnPinch={false}
                  zoomOnDoubleClick={false}
                  preventScrolling={false}
                />
              </div>
            </div>
          </section>
        );
      })}
      {rows.filter((row) => !assignedRoles.has(row.key)).map((row) => (
        <button
          key={row.key}
          type="button"
          className="rounded-md px-2 py-1 text-sm text-primary underline-offset-4 hover:underline"
          onClick={(event) => onRoleSelect(row.key, event.currentTarget)}
        >
          {row.key === "planner" ? "独立问答配置 · kc ask" : row.label}
        </button>
      ))}
      <WorkflowNodeDetail
        open={selectedNode !== null}
        node={selectedNode?.node ?? null}
        definition={selectedNode?.definition ?? null}
        capability={selectedNode ? capabilityById.get(selectedNode.node.capability) ?? null : null}
        onOpenChange={(open) => { if (!open) setSelectedNode(null); }}
      />
    </div>
  );
}
