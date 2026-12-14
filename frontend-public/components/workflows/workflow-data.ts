"use client"

import { useResource } from "@/lib/use-console-resource"
export { useResource }
import { fetchRegistryRepositories } from "@/lib/api/console"
import { fetchWorkflowDefinitions, fetchWorkflowCapabilities } from "@/lib/api/workflows"

/** 定义、仓库与能力分开读取，以便单个资源失败时仍可回看冻结定义。 */
export function useWorkflowDirectory(repo: string, refresh = 0) {
  const definitions = useResource(fetchWorkflowDefinitions, repo || undefined, refresh)
  const capabilities = useResource(fetchWorkflowCapabilities, undefined, refresh)
  const repositories = useResource(fetchRegistryRepositories, undefined, refresh)
  return { definitions, capabilities, repositories }
}

const names = new Map([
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
