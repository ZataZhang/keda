import type { WorkflowRunDetail } from "@/lib/api/types"
import { readRun } from "./workflow-data"

export const phases: Record<string, string> = {
  implement: "commit-stages",
  publish: "publication",
  supervise: "pr-supervision",
}

/** 主图和内嵌画布共用一次读取的冻结记录，单个子图失败时保留父步骤。 */
export async function readBranches(key?: string) {
  const ids: string[] = key ? JSON.parse(key) : []
  const results = await Promise.allSettled(ids.map(readRun))
  return results.flatMap((result, i) =>
    result.status === "fulfilled" && result.value?.run.run_id === ids[i] ? [result.value] : []
  )
}

/** 按父激活顺序展开已执行的子图。同一父节点多次激活时只接受唯一的尝试时间窗口。 */
export function replaySteps(
  root: WorkflowRunDetail,
  children: WorkflowRunDetail[],
  directId?: string | null
) {
  const groups = new Map<number, WorkflowRunDetail[]>()
  for (const child of children) {
    const candidates = root.executions.flatMap((step, i) =>
      phases[step.node_id] === child.run.workflow_id ? [i] : []
    )
    const start = Date.parse(child.run.created_at)
    const matching =
      candidates.length <= 1
        ? candidates
        : candidates.filter((i) =>
            root.attempts.some(
              (attempt) =>
                attempt.execution_id === root.executions[i].execution_id &&
                Date.parse(attempt.started_at) <= start &&
                (!attempt.finished_at || start <= Date.parse(attempt.finished_at))
            )
          )
    if (matching.length !== 1 || !child.executions.length) continue
    const index = matching[0]
    groups.set(index, [...(groups.get(index) ?? []), child])
  }
  return root.executions.flatMap((parent, rootIndex) => {
    const runs = parent.execution_id === directId ? [root] : (groups.get(rootIndex) ?? [root])
    return runs
      .sort((a, b) => Date.parse(a.run.created_at) - Date.parse(b.run.created_at))
      .flatMap((owner) =>
        (owner === root ? [parent] : owner.executions).map((step, i) => ({
          step,
          owner,
          rootIndex,
          localIndex: owner === root ? rootIndex : i,
          branch: owner === root ? "" : parent.node_id,
        }))
      )
  })
}
