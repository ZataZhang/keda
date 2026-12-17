"use client"

import { useResource } from "@/lib/use-console-resource"
export { useResource }
import type { WorkflowDefinitionView, WorkflowRunSummary } from "@/lib/api/types"
import { fetchRegistryRepositories } from "@/lib/api/console"
import {
  fetchWorkflowRunDetail,
  fetchWorkflowDefinitions,
  fetchWorkflowCapabilities,
} from "@/lib/api/workflows"

/** 未打开回放时跳过详情请求。 */
export async function readRun(id?: string) {
  return id ? fetchWorkflowRunDetail(id) : null
}

const systemDirectory = (repo?: string) => fetchWorkflowDefinitions(repo, true)

/** 定义、仓库与能力分开读取，以便单个资源失败时仍可回看冻结定义。 */
export function useWorkflowDirectory(repo: string, refresh = 0, includeSystem = false) {
  const definitions = useResource(
    includeSystem ? systemDirectory : fetchWorkflowDefinitions,
    repo || undefined,
    refresh
  )
  const capabilities = useResource(fetchWorkflowCapabilities, undefined, refresh)
  const repositories = useResource(fetchRegistryRepositories, undefined, refresh)
  return { definitions, capabilities, repositories }
}

/** 只读视图用私有能力区分同名图，保留 CLI 及持久化 ID。 */
export function flowKey(flow: WorkflowDefinitionView) {
  return flow.nodes.some((node) => node.capability.startsWith("delivery.") || (flow.id === "pr-supervision" && node.capability === "runner.pr_handoff")) ? "system:" + flow.id : flow.id
}

/** 旧响应缺少快照时仍允许按原 ID 查找。 */
export function runKey(run: WorkflowRunSummary) {
  return run.frozen_definition ? flowKey(run.frozen_definition) : run.workflow_id
}

const names = new Map([
  ["system:delivery", "代码交付主流程"],
  ["system:commit-stages", "AI 开发与验证"],
  ["system:pr-supervision", "监督与修复"],
  ["system:publication", "代码审核与发布"],
  ["system:discussion", "内置讨论"],
  ["system:validation", "交付验收"],
  ["system:aggregate", "汇总交付"],
  ["system:rework", "返修"],
  ["system:blocked", "解阻交付"],
  ["system:recovery", "恢复发布"],
  ["system:prd-rework", "PRD 返修"],
  ["delivery", "代码交付"],
  ["discussion", "讨论与内容生成"],
])
/** 仓库自定义工作流保留其注册 ID。 */
export const workflowName = (id: string) => names.get(id) ?? id

const states = new Map(
  Object.entries({
    pending: "待执行",
    running: "运行中",
    waiting: "等待中",
    needs_reconciliation: "待核对",
    succeeded: "成功",
    failed: "失败",
    cancelled: "已取消",
    skipped: "跳过",
  })
)
/** 未知状态保留服务端原值。 */
export const stateName = (state: string) => states.get(state) ?? state

/** 仅缩短完整的哈希修订号。 */
export const revisionLabel = (revision: string) =>
  /^[a-f0-9]{40,64}$/i.test(revision) ? revision.slice(0, 12) : revision
