"use client";

import {
  BaseEdge,
  EdgeLabelRenderer,
  getSmoothStepPath,
  type Edge,
  type EdgeProps,
} from "@xyflow/react";
import { cn } from "@/lib/utils";
import type { WorkflowEdgeRoute } from "./workflow-graph-layout";

export type WorkflowGraphEdgeData = {
  workflowId: string;
  edgeIndex: number;
  label: string;
  route: WorkflowEdgeRoute;
  labelOffsetY: number;
  routeY?: number;
};

export type WorkflowGraphEdge = Edge<WorkflowGraphEdgeData, "workflow-result">;

const EDGE_LABEL_CLASS: Record<WorkflowEdgeRoute, string> = {
  main: "border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-slate-900 dark:text-emerald-200",
  exception:
    "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-slate-900 dark:text-red-200",
  feedback:
    "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-slate-900 dark:text-amber-200",
};

/** 用圆角折线、状态标签与独立回路通道呈现工作流结果边。 */
export function WorkflowResultEdge({
  id,
  sourceX,
  sourceY,
  sourcePosition,
  targetX,
  targetY,
  targetPosition,
  markerEnd,
  data,
}: EdgeProps<WorkflowGraphEdge>) {
  const route = data?.route ?? "main";
  const routeY = data?.routeY;
  const feedbackPath =
    route === "feedback" && routeY !== undefined
      ? [
          `M ${sourceX} ${sourceY}`,
          `L ${sourceX + 22} ${sourceY}`,
          `L ${sourceX + 22} ${routeY}`,
          `L ${targetX - 22} ${routeY}`,
          `L ${targetX - 22} ${targetY}`,
          `L ${targetX} ${targetY}`,
        ].join(" ")
      : undefined;
  const detourPath =
    route !== "feedback" && routeY !== undefined
      ? [
          `M ${sourceX} ${sourceY}`,
          `L ${sourceX + 22} ${sourceY}`,
          `L ${sourceX + 22} ${routeY}`,
          `L ${targetX - 22} ${routeY}`,
          `L ${targetX - 22} ${targetY}`,
          `L ${targetX} ${targetY}`,
        ].join(" ")
      : undefined;
  const [smoothPath, smoothLabelX, smoothLabelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    borderRadius: 12,
    offset: 28,
  });
  const path = feedbackPath ?? detourPath ?? smoothPath;
  const labelX =
    routeY !== undefined ? (sourceX + targetX) / 2 : smoothLabelX;
  const labelY =
    routeY !== undefined
      ? routeY - 12
      : smoothLabelY + (data?.labelOffsetY ?? 0);
  const edgeLabel = data?.label ?? "";
  const statusLabelClass = getStatusLabelClass(route, edgeLabel);

  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        data-testid={
          data ? `workflow-edge-path-${data.workflowId}-${data.edgeIndex}` : undefined
        }
        className={cn("fill-none", getEdgeStrokeClass(route, edgeLabel))}
        style={{
          strokeWidth: route === "feedback" ? 2 : 1.8,
          ...(route === "feedback" ? { strokeDasharray: "7 5" } : {}),
        }}
      />
      {data?.label ? (
        <EdgeLabelRenderer>
          <span
            data-testid={`workflow-edge-label-${data.workflowId}-${data.edgeIndex}`}
            data-edge-route={route}
            className={cn(
              "pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-md border px-1.5 py-0.5 font-mono text-[10px] leading-4 shadow-sm",
              statusLabelClass,
            )}
            style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}
            title={data.label}
          >
            {data.label}
          </span>
        </EdgeLabelRenderer>
      ) : null}
    </>
  );
}

/** 根据路由与结果给标签分配有文字搭配的状态色。 */
function getStatusLabelClass(route: WorkflowEdgeRoute, label: string): string {
  if (route === "feedback") return EDGE_LABEL_CLASS.feedback;
  if (route === "exception") {
    const normalizedLabel = label.toLowerCase();
    return ["failed", "blocked", "ci_failed", "error"].includes(normalizedLabel)
      ? "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-slate-900 dark:text-red-200"
      : EDGE_LABEL_CLASS.feedback;
  }
  return EDGE_LABEL_CLASS.main;
}

/** 根据主路径、失败状态或返工回路选择连线描边色。 */
function getEdgeStrokeClass(route: WorkflowEdgeRoute, label: string): string {
  if (route === "feedback") return "stroke-amber-600 dark:stroke-amber-400";
  if (["failed", "blocked", "ci_failed", "error"].includes(label.toLowerCase())) {
    return "stroke-red-500 dark:stroke-red-400";
  }
  if (route === "exception") return "stroke-amber-600 dark:stroke-amber-400";
  return "stroke-emerald-600 dark:stroke-emerald-400";
}
