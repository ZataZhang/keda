import type { WorkflowDefinitionView } from "@/lib/api/types";

export const WORKFLOW_NODE_WIDTH = 210;
export const WORKFLOW_NODE_MIN_HEIGHT = 144;

const COLUMN_SPACING = 316;
const ROW_SPACING = 178;
const BASE_NODE_TOP = 48;
const TOP_ROUTE_GAP = 28;
const FEEDBACK_ROUTE_GAP = 28;
const HORIZONTAL_MARGIN = 32;

type WorkflowEdgeDefinition = WorkflowDefinitionView["edges"][number];

export type WorkflowEdgeRoute = "main" | "exception" | "feedback";

export type WorkflowEdgeLayout = {
  edgeIndex: number;
  route: WorkflowEdgeRoute;
  labelOffsetY: number;
  routeY?: number;
};

export type WorkflowGraphLayout = {
  positions: Map<string, { x: number; y: number }>;
  edges: WorkflowEdgeLayout[];
  width: number;
  height: number;
};

type IndexedWorkflowEdge = {
  edge: WorkflowEdgeDefinition;
  edgeIndex: number;
};

/** 按可达拓扑排布节点，并把形成回路的连线分配到画布外沿。 */
export function layoutWorkflowDefinition(
  definition: WorkflowDefinitionView,
): WorkflowGraphLayout {
  const nodeOrder = new Map(definition.nodes.map((node, index) => [node.id, index]));
  const acceptedAdjacency = new Map(
    definition.nodes.map((node) => [node.id, [] as string[]]),
  );
  const acceptedEdges: IndexedWorkflowEdge[] = [];
  const feedbackEdgeIndexes = new Set<number>();

  definition.edges.forEach((edge, edgeIndex) => {
    if (hasPath(acceptedAdjacency, edge.target, edge.source)) {
      feedbackEdgeIndexes.add(edgeIndex);
      return;
    }
    acceptedAdjacency.get(edge.source)?.push(edge.target);
    acceptedEdges.push({ edge, edgeIndex });
  });

  const rankByNodeId = calculateNodeRanks(definition, acceptedAdjacency);
  const rowsByRank = groupNodesByRank(definition, rankByNodeId);
  const rowByNodeId = new Map<string, number>();
  const positions = new Map<string, { x: number; y: number }>();
  const shortcutEdges = definition.edges
    .map((edge, edgeIndex) => ({ edge, edgeIndex }))
    .filter(({ edge, edgeIndex }) => {
      if (feedbackEdgeIndexes.has(edgeIndex)) return false;
      return (rankByNodeId.get(edge.target) ?? 0) > (rankByNodeId.get(edge.source) ?? 0) + 1 ||
        definition.edges.some((other, otherIndex) => otherIndex !== edgeIndex &&
          other.source === edge.source && other.target === edge.target);
    });
  const nodeTop = BASE_NODE_TOP + shortcutEdges.length * TOP_ROUTE_GAP;

  for (const [rank, nodesAtRank] of rowsByRank) {
    const sortedNodes = [...nodesAtRank].sort((leftNode, rightNode) => {
      const leftBarycenter = predecessorBarycenter(leftNode.id, acceptedEdges, rowByNodeId);
      const rightBarycenter = predecessorBarycenter(rightNode.id, acceptedEdges, rowByNodeId);
      return (
        leftBarycenter - rightBarycenter ||
        (nodeOrder.get(leftNode.id) ?? 0) - (nodeOrder.get(rightNode.id) ?? 0)
      );
    });
    sortedNodes.forEach((node, row) => {
      rowByNodeId.set(node.id, row);
      positions.set(node.id, {
        x: HORIZONTAL_MARGIN + rank * COLUMN_SPACING,
        y: nodeTop + row * ROW_SPACING,
      });
    });
  }

  const forwardEdgeIndexesBySource = new Map<string, number[]>();
  definition.edges.forEach((edge, edgeIndex) => {
    if (feedbackEdgeIndexes.has(edgeIndex)) return;
    const edgeIndexes = forwardEdgeIndexesBySource.get(edge.source) ?? [];
    edgeIndexes.push(edgeIndex);
    forwardEdgeIndexesBySource.set(edge.source, edgeIndexes);
  });

  const feedbackLaneByEdgeIndex = new Map<number, number>();
  let feedbackLane = 0;
  for (const edgeIndex of feedbackEdgeIndexes) {
    feedbackLaneByEdgeIndex.set(edgeIndex, feedbackLane);
    feedbackLane += 1;
  }

  const shortcutLaneByEdgeIndex = new Map<number, number>();
  shortcutEdges.forEach(({ edgeIndex }, lane) => shortcutLaneByEdgeIndex.set(edgeIndex, lane));

  const maxRank = Math.max(0, ...rankByNodeId.values());
  const maxRows = Math.max(1, ...[...rowsByRank.values()].map((nodesAtRank) => nodesAtRank.length));
  const nodeAreaBottom = nodeTop + (maxRows - 1) * ROW_SPACING + WORKFLOW_NODE_MIN_HEIGHT;
  const feedbackRouteBaseY = nodeAreaBottom + 24;
  const layoutEdges = definition.edges.map((edge, edgeIndex): WorkflowEdgeLayout => {
    const route = feedbackEdgeIndexes.has(edgeIndex)
      ? "feedback"
      : isExceptionResult(edge.on_result)
        ? "exception"
        : "main";
    const outgoingEdgeIndexes = forwardEdgeIndexesBySource.get(edge.source) ?? [];
    const outgoingEdgePosition = outgoingEdgeIndexes.indexOf(edgeIndex);
    const labelOffsetY = feedbackEdgeIndexes.has(edgeIndex)
      ? 0
      : (outgoingEdgePosition - (outgoingEdgeIndexes.length - 1) / 2) * 18;
    const routeY = feedbackEdgeIndexes.has(edgeIndex)
      ? feedbackRouteBaseY + (feedbackLaneByEdgeIndex.get(edgeIndex) ?? 0) * FEEDBACK_ROUTE_GAP
      : shortcutLaneByEdgeIndex.has(edgeIndex)
        ? BASE_NODE_TOP +
          ((shortcutEdges.length - (shortcutLaneByEdgeIndex.get(edgeIndex) ?? 0) - 1) *
            TOP_ROUTE_GAP) +
          TOP_ROUTE_GAP / 2
        : undefined;

    return { edgeIndex, route, labelOffsetY, routeY };
  });

  const feedbackLaneCount = feedbackEdgeIndexes.size;
  const feedbackAreaHeight =
    feedbackLaneCount > 0
      ? 24 + (feedbackLaneCount - 1) * FEEDBACK_ROUTE_GAP + 36
      : 0;
  return {
    positions,
    edges: layoutEdges,
    width: HORIZONTAL_MARGIN * 2 + maxRank * COLUMN_SPACING + WORKFLOW_NODE_WIDTH,
    height: Math.max(
      260,
      nodeAreaBottom + 28 + feedbackAreaHeight,
    ),
  };
}

/** 按拓扑顺序计算节点层级，令前向结果边尽量连接相邻列。 */
function calculateNodeRanks(
  definition: WorkflowDefinitionView,
  adjacency: Map<string, string[]>,
): Map<string, number> {
  const remainingIncomingCount = new Map(definition.nodes.map((node) => [node.id, 0]));
  for (const targets of adjacency.values()) {
    for (const targetId of targets) {
      remainingIncomingCount.set(targetId, (remainingIncomingCount.get(targetId) ?? 0) + 1);
    }
  }

  const rankByNodeId = new Map(definition.nodes.map((node) => [node.id, 0]));
  const readyNodeIds = definition.nodes
    .filter((node) => remainingIncomingCount.get(node.id) === 0)
    .map((node) => node.id);
  while (readyNodeIds.length > 0) {
    const sourceNodeId = readyNodeIds.shift();
    if (!sourceNodeId) continue;
    for (const targetNodeId of adjacency.get(sourceNodeId) ?? []) {
      rankByNodeId.set(
        targetNodeId,
        Math.max(
          rankByNodeId.get(targetNodeId) ?? 0,
          (rankByNodeId.get(sourceNodeId) ?? 0) + 1,
        ),
      );
      const incomingCount = (remainingIncomingCount.get(targetNodeId) ?? 0) - 1;
      remainingIncomingCount.set(targetNodeId, incomingCount);
      if (incomingCount === 0) readyNodeIds.push(targetNodeId);
    }
  }
  return rankByNodeId;
}

/** 按层级聚合节点，并保留每层的定义顺序作为稳定排序依据。 */
function groupNodesByRank(
  definition: WorkflowDefinitionView,
  rankByNodeId: Map<string, number>,
): Map<number, WorkflowDefinitionView["nodes"]> {
  const rowsByRank = new Map<number, WorkflowDefinitionView["nodes"]>();
  for (const node of definition.nodes) {
    const rank = rankByNodeId.get(node.id) ?? 0;
    const nodesAtRank = rowsByRank.get(rank) ?? [];
    nodesAtRank.push(node);
    rowsByRank.set(rank, nodesAtRank);
  }
  return new Map([...rowsByRank.entries()].sort(([leftRank], [rightRank]) => leftRank - rightRank));
}

/** 计算节点前驱所在的平均行，用于减少相邻层连线交叉。 */
function predecessorBarycenter(
  nodeId: string,
  acceptedEdges: IndexedWorkflowEdge[],
  rowByNodeId: Map<string, number>,
): number {
  const predecessorRows = acceptedEdges
    .filter(({ edge }) => edge.target === nodeId)
    .map(({ edge }) => rowByNodeId.get(edge.source))
    .filter((row): row is number => row !== undefined);
  if (predecessorRows.length === 0) return Number.POSITIVE_INFINITY;
  return predecessorRows.reduce((sum, row) => sum + row, 0) / predecessorRows.length;
}

/** 判断当前已接受的前向边是否已存在从起点到终点的路径。 */
function hasPath(
  adjacency: Map<string, string[]>,
  startNodeId: string,
  destinationNodeId: string,
): boolean {
  if (startNodeId === destinationNodeId) return true;
  const pendingNodeIds = [startNodeId];
  const visitedNodeIds = new Set<string>();
  while (pendingNodeIds.length > 0) {
    const currentNodeId = pendingNodeIds.pop();
    if (!currentNodeId || visitedNodeIds.has(currentNodeId)) continue;
    visitedNodeIds.add(currentNodeId);
    for (const nextNodeId of adjacency.get(currentNodeId) ?? []) {
      if (nextNodeId === destinationNodeId) return true;
      pendingNodeIds.push(nextNodeId);
    }
  }
  return false;
}

/** 判断结果标签是否表达失败、状态变化或返工分支。 */
function isExceptionResult(result: string): boolean {
  return ["failed", "blocked", "ci_failed", "error", "changed", "repairable"].includes(
    result.toLowerCase(),
  );
}
