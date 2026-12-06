"use client";

import { useState } from "react";
import "@xyflow/react/dist/style.css";
import { MarkerType, Position, ReactFlow, type Edge, type Node } from "@xyflow/react";
import { Badge } from "@/components/ui/badge";
import type {
  LifecycleAgentKey,
  LifecycleSettingsRow,
  WorkflowCapabilityEntry,
  WorkflowDefinitionEntry,
  WorkflowDefinitionView,
  WorkflowNodeDefinition,
} from "@/lib/api/types";
import { cn } from "@/lib/utils";
import { WorkflowNodeDetail } from "./workflow-node-detail";
import { WORKFLOW_NODE_KIND_BADGE_VARIANT } from "./workflow-capability-catalog";
import {
  layoutWorkflowDefinition,
  WORKFLOW_NODE_MIN_HEIGHT,
  WORKFLOW_NODE_WIDTH,
} from "./workflow-graph-layout";
import { WorkflowResultEdge, type WorkflowGraphEdge } from "./workflow-graph-edge";
import {
  WORKFLOW_NODE_KIND_LABELS,
} from "./workflow-node-kind";

interface LifecycleWorkflowGraphsProps {
  rows: LifecycleSettingsRow[];
  bindings: Partial<Record<LifecycleAgentKey, string | null>>;
  workflows: WorkflowDefinitionEntry[];
  capabilities: WorkflowCapabilityEntry[];
  loadError?: string | null;
  onRoleSelect: (role: LifecycleAgentKey, trigger: HTMLButtonElement) => void;
}

const WORKFLOW_EDGE_TYPES = { "workflow-result": WorkflowResultEdge };

const WORKFLOW_NODE_KIND_CLASS: Record<WorkflowNodeDefinition["kind"], string> = {
  agent:
    "!border-blue-300 dark:!border-blue-800 !border-l-4 !border-l-blue-500 dark:!border-l-blue-400",
  tool:
    "!border-slate-300 dark:!border-slate-700 !border-l-4 !border-l-slate-500 dark:!border-l-slate-400",
  wait:
    "!border-sky-300 dark:!border-sky-800 !border-l-4 !border-l-sky-500 dark:!border-l-sky-400",
};

/** 从 API 工作流定义生成可读的拓扑图和节点详情入口。 */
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
    return (
      <p role="alert" className="text-sm text-destructive">
        工作流定义加载失败：{loadError}
      </p>
    );
  }
  if (workflows.length === 0) {
    return <p className="text-sm text-muted-foreground">当前没有可显示的工作流定义。</p>;
  }

  return (
    <div className="space-y-4">
      {workflows.map(({ definition, source }) => {
        const layout = layoutWorkflowDefinition(definition);
        const nodes: Node[] = definition.nodes.map((node) => {
          const roleValue = node.parameters.role;
          const role =
            typeof roleValue === "string" && roles.has(roleValue as LifecycleAgentKey)
              ? (roleValue as LifecycleAgentKey)
              : undefined;
          const row = role ? roles.get(role) : undefined;
          if (role) assignedRoles.add(role);
          const binding = row && row.key in bindings ? bindings[row.key] : undefined;
          const bindingLabel = row
            ? binding !== undefined
              ? `${binding ?? "解除绑定"} · 待保存`
              : row.preset_name ??
                (row.follows_implementation ? "继承实现" : row.effective_agent ?? "Agent 默认")
            : "";
          return {
            id: node.id,
            position: layout.positions.get(node.id) ?? { x: 32, y: 48 },
            sourcePosition: Position.Right,
            targetPosition: Position.Left,
            selectable: false,
            style: { width: WORKFLOW_NODE_WIDTH, minHeight: WORKFLOW_NODE_MIN_HEIGHT },
            data: {
              label: (
                <div className="nodrag nopan w-full px-2.5 py-2 text-left">
                  <div className="mb-1 flex min-w-0 items-center justify-between gap-2">
                    <span
                      className="min-w-0 truncate font-mono text-[10px] leading-4 text-muted-foreground"
                      title={`runner 节点 ID：${node.id}`}
                    >
                      ID · {node.id}
                    </span>
                    <Badge
                      variant={WORKFLOW_NODE_KIND_BADGE_VARIANT[node.kind]}
                      className="shrink-0 px-1.5 py-0 text-[10px] leading-4"
                    >
                      {WORKFLOW_NODE_KIND_LABELS[node.kind]}
                    </Badge>
                  </div>
                  <button
                    type="button"
                    className="group block w-full rounded-sm px-1 py-0.5 text-left transition-colors hover:bg-muted/70 hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
                    onClick={() => setSelectedNode({ node, definition })}
                    aria-label={`查看节点详情：${node.name}（${node.id}）`}
                    title="点击查看节点详情"
                    data-testid={`workflow-node-details-${definition.id}-${node.id}`}
                  >
                    <span className="line-clamp-2 block break-words text-sm font-semibold leading-5">
                      {node.name}
                    </span>
                  </button>
                  <p
                    className="mt-0.5 truncate font-mono text-[10px] leading-4 text-muted-foreground"
                    title={node.capability}
                  >
                    {node.capability}
                  </p>
                  {row ? (
                    <button
                      type="button"
                      className="mt-1 flex w-full min-w-0 items-center gap-1.5 rounded-sm px-1 py-1 text-left text-xs text-foreground transition-colors hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
                      onClick={(event) => onRoleSelect(row.key, event.currentTarget)}
                      aria-label={`编辑 ${row.label} 阶段预设绑定，当前 ${bindingLabel}`}
                      title={`编辑 ${row.label} 阶段预设绑定；当前值：${bindingLabel}`}
                      data-testid={`workflow-node-preset-${definition.id}-${node.id}`}
                    >
                      <span className="shrink-0 text-muted-foreground">{row.label}预设</span>
                      <span className="min-w-0 truncate font-medium">{bindingLabel}</span>
                    </button>
                  ) : null}
                </div>
              ),
            },
            className: cn(
              "!pointer-events-auto !overflow-visible !rounded-lg !border !bg-card !p-0 !text-card-foreground shadow-sm transition-shadow hover:shadow-md",
              WORKFLOW_NODE_KIND_CLASS[node.kind],
            ),
          };
        });
        const edges: WorkflowGraphEdge[] = definition.edges.map((edge, edgeIndex) => {
          const edgeLayout = layout.edges[edgeIndex];
          return {
            id: `${definition.id}-${edgeIndex}-${edge.source}-${edge.target}`,
            source: edge.source,
            target: edge.target,
            type: "workflow-result",
            data: {
              workflowId: definition.id,
              edgeIndex,
              label: edge.on_result,
              route: edgeLayout?.route ?? "main",
              labelOffsetY: edgeLayout?.labelOffsetY ?? 0,
              routeY: edgeLayout?.routeY,
            },
            markerEnd: {
              type: MarkerType.ArrowClosed,
              color: "var(--muted-foreground)",
            },
            selectable: false,
            focusable: false,
          };
        });

        return (
          <section
            key={definition.id}
            data-testid={`workflow-graph-${definition.id}`}
            className="rounded-lg border border-border bg-muted/20 p-3"
          >
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-semibold">{definition.id}</h3>
              <span className="rounded-md bg-muted px-2 py-0.5 text-xs">
                {source === "builtin" ? "内置模板" : "仓库定义"}
              </span>
              <code className="text-xs text-muted-foreground">revision {definition.revision}</code>
              <span className="text-xs text-muted-foreground">触发：{definition.trigger}</span>
            </div>
            <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] leading-4 text-muted-foreground">
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-0.5 w-4 rounded-full bg-emerald-600 dark:bg-emerald-400" />
                主路径
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-0.5 w-4 rounded-full bg-red-500 dark:bg-red-400" />
                失败 / 阻塞
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-0.5 w-4 rounded-full bg-amber-600 dark:bg-amber-400" />
                状态分支
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span
                  aria-hidden="true"
                  className="h-0.5 w-4 border-t-2 border-dashed border-amber-600 dark:border-amber-400"
                />
                返工回路
              </span>
            </div>
            <div
              role="region"
              aria-label={`${definition.id} 工作流图，可横向滚动查看`}
              tabIndex={0}
              className="overflow-auto rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              data-testid={`workflow-canvas-${definition.id}`}
            >
              <div className="relative" style={{ width: layout.width, height: layout.height }}>
                <ReactFlow
                  nodes={nodes}
                  edges={edges as Edge[]}
                  edgeTypes={WORKFLOW_EDGE_TYPES}
                  defaultViewport={{ x: 0, y: 0, zoom: 1 }}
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
      {rows
        .filter((row) => !assignedRoles.has(row.key))
        .map((row) => (
          <button
            key={row.key}
            type="button"
            className="rounded-md px-2 py-1 text-sm text-primary underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            onClick={(event) => onRoleSelect(row.key, event.currentTarget)}
          >
            {row.key === "planner" ? "独立问答配置 · kc ask" : row.label}
          </button>
        ))}
      <WorkflowNodeDetail
        open={selectedNode !== null}
        node={selectedNode?.node ?? null}
        definition={selectedNode?.definition ?? null}
        capability={
          selectedNode ? capabilityById.get(selectedNode.node.capability) ?? null : null
        }
        onOpenChange={(open) => {
          if (!open) setSelectedNode(null);
        }}
      />
    </div>
  );
}
