import { includesTerms } from "./console-search"
import type { RuntimeTaskEntry } from "@/lib/api/types"

const LOOP_LABEL_PREFIX = "loop/"

/** 从 Issue 标签中提取定时任务标识（形如 `loop/<id>`）；非定时任务返回 `null`。 */
export function extractLoopId(labels: readonly string[]): string | null {
  for (const label of labels) {
    if (label.startsWith(LOOP_LABEL_PREFIX) && label.length > LOOP_LABEL_PREFIX.length) {
      return label.slice(LOOP_LABEL_PREFIX.length)
    }
  }
  return null
}

/** 按触发方式区分定时任务、PRD 和直接创建的 Issue。 */
export function runtimeTaskOrigin(
  task: Pick<RuntimeTaskEntry, "labels" | "prd_path">
): "Loop" | "PRD" | "Issue" {
  if (extractLoopId(task.labels)) return "Loop"
  return task.prd_path || task.labels.includes("source/prd") ? "PRD" : "Issue"
}

/** 判断任务是否等待新一轮认领；此时运行字段属于历史，不代表本轮进度。 */
export function isQueuedRuntimeTask(task: RuntimeTaskEntry): boolean {
  return (
    task.status === "waiting" &&
    (task.waiting_reason === "queued" ||
      isDependencyWaitingRuntimeTask(task) ||
      (!task.waiting_reason && task.labels.includes("agent/ready")))
  )
}

/** 判断任务是否尚未执行并在等待上游依赖。 */
export function isDependencyWaitingRuntimeTask(task: RuntimeTaskEntry): boolean {
  return task.status === "waiting" && task.waiting_reason === "dependency"
}

/** 列表与命令面板采用同一套任务搜索字段。 */
export function matchesRuntimeTask(task: RuntimeTaskEntry, needle: string) {
  const loopId = extractLoopId(task.labels)
  const commit = task.head_sha?.toLowerCase()
  const words = needle
    .split(/\s+/)
    .filter((word) => !(word.length >= 4 && commit?.startsWith(word.toLowerCase())))
  return includesTerms(words.join(" "), [
    task.repo_id,
    task.repo_display_name ?? "",
    task.issue_title ?? "",
    task.agent ?? "",
    task.unclosed_invocation_executor ?? "",
    task.model ?? "",
    task.preset ?? "",
    task.executor_host ?? "",
    task.phase ?? "",
    task.pr_number ? "PR#" + task.pr_number : "",
    runtimeTaskOrigin(task),
    ...task.labels,
    `#${task.issue_number}`,
    task.repo_id + "#" + task.issue_number,
    loopId ? `loop/${loopId} ${loopId}` : "",
  ])
}

/** 面板以秒为最小刻度，避免分钟取整后不同阶段显示相同时间。 */
export function formatTaskDuration(value: number | null) {
  if (value == null) return "—"
  const seconds = Math.round(value)
  return seconds < 60
    ? seconds + "s"
    : Math.floor(seconds / 60) + "m " + String(seconds % 60).padStart(2, "0") + "s"
}
