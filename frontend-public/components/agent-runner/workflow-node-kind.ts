import type { WorkflowCapabilityEntry } from "@/lib/api/types";

export type WorkflowNodeKind = WorkflowCapabilityEntry["kind"];

export const WORKFLOW_NODE_KIND_LABELS: Record<WorkflowNodeKind, string> = {
  agent: "Agent",
  tool: "Tool",
  wait: "Wait",
};
