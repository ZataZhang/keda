import { get, patch, post } from "./client";
import type {
  WorkflowCapabilityEntry,
  WorkflowControlRequestPayload,
  WorkflowControlResponse,
  WorkflowDefinitionEntry,
  WorkflowGoalCapabilityPreview,
  WorkflowNodeDefinition,
  WorkflowRunDetail,
  WorkflowRunSummary,
} from "./types";

const BASE_PATH = "/v1/agent-runner";

/**
 * 读取当前 Console 仓库视角的最近工作流运行。
 *
 * @param repoId - 可选的仓库注册 ID。
 * @returns 最近工作流运行摘要。
 */
export async function fetchWorkflowRuns(repoId?: string, offset = 0): Promise<WorkflowRunSummary[]> {
  const searchParams = new URLSearchParams();
  if (repoId) {
    searchParams.set("repo_id", repoId);
  }
  if (offset) searchParams.set("offset", String(offset));
  const queryString = searchParams.toString();
  const response = await get<{ runs: WorkflowRunSummary[] }>(
    `${BASE_PATH}/workflow-runs${queryString ? `?${queryString}` : ""}`,
  );
  return response.runs;
}

/**
 * 从工作流定义 API 读取流程列表。
 *
 * @param repoId - 仓库视角 ID；省略时只读内置模板。
 * @param includeSystem - 同时列出只读的系统流程。
 * @returns 带来源标记的工作流定义。
 */
export async function fetchWorkflowDefinitions(
  repoId?: string,
  includeSystem = false,
): Promise<WorkflowDefinitionEntry[]> {
  const searchParams = new URLSearchParams();
  if (includeSystem) searchParams.set("include_system", "true");
  if (repoId) {
    searchParams.set("repo_id", repoId);
  }
  const queryString = searchParams.toString();
  const response = await get<{ workflows: WorkflowDefinitionEntry[] }>(
    `${BASE_PATH}/workflows${queryString ? `?${queryString}` : ""}`,
  );
  return response.workflows;
}

/**
 * 读取已注册工作流能力及恢复语义。
 *
 * @returns 能力元数据。
 */
export async function fetchWorkflowCapabilities(): Promise<WorkflowCapabilityEntry[]> {
  const response = await get<{ capabilities: WorkflowCapabilityEntry[] }>(
    `${BASE_PATH}/workflow-capabilities`,
  );
  return response.capabilities;
}

/**
 * 读取指定运行的冻结定义、节点轨迹与实际调用配置。
 *
 * @param runId - CLI 输出的稳定运行 ID。
 * @returns 持久运行详情。
 */
export async function fetchWorkflowRunDetail(runId: string): Promise<WorkflowRunDetail> {
  return get<WorkflowRunDetail>(
    `${BASE_PATH}/workflow-runs/${encodeURIComponent(runId)}`,
  );
}

/** 按节点、策略和未保存的执行器草稿读取真实 Goal 能力。 */
export async function fetchWorkflowGoalCapabilities({
  repoId,
  workflowId,
  nodeId,
  strategy,
  agent,
}: {
  repoId: string;
  workflowId: string;
  nodeId: string;
  strategy: "auto" | "native" | "managed";
  agent?: string;
}): Promise<WorkflowGoalCapabilityPreview> {
  const searchParams = new URLSearchParams({ repo_id: repoId, strategy });
  if (agent) searchParams.set("agent", agent);
  return get<WorkflowGoalCapabilityPreview>(
    `${BASE_PATH}/workflows/${encodeURIComponent(workflowId)}/nodes/${encodeURIComponent(nodeId)}/goal-capabilities?${searchParams}`,
  );
}

/** 以 expected_revision 保存完整节点，409 响应由调用方保留草稿处理。 */
export async function updateWorkflowNode({
  repoId,
  workflowId,
  nodeId,
  expectedRevision,
  node,
}: {
  repoId: string;
  workflowId: string;
  nodeId: string;
  expectedRevision: string;
  node: WorkflowNodeDefinition;
}): Promise<WorkflowDefinitionEntry> {
  return patch<WorkflowDefinitionEntry>(
    `${BASE_PATH}/workflows/${encodeURIComponent(workflowId)}/nodes/${encodeURIComponent(nodeId)}`,
    { repo_id: repoId, expected_revision: expectedRevision, node },
  );
}

/** 向精确运行、激活和尝试投递一次控制请求并读取真实回执。 */
export async function controlWorkflowRun(
  runId: string,
  request: WorkflowControlRequestPayload,
): Promise<WorkflowControlResponse> {
  return post<WorkflowControlResponse>(
    `${BASE_PATH}/workflow-runs/${encodeURIComponent(runId)}/control`,
    request,
  );
}
