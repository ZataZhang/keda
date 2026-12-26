import type { BadgeVariant } from "@/components/ui/badge"
import type { RuntimeTaskEntry, RuntimeTaskStatus } from "@/lib/api/types"

export const HUMAN_TAKEN_OVER = "human/taken-over"
export type TaskDisplayStatus = RuntimeTaskStatus | "taken_over"

/** 控制权独立于执行进度，已关闭的任务仍按终态展示。 */
export function displayStatus(task: RuntimeTaskEntry): TaskDisplayStatus {
  return task.status !== "closed" && task.status !== "completed" &&
    task.labels.some((label) => label.toLowerCase() === HUMAN_TAKEN_OVER)
    ? "taken_over" : task.status
}

/** 将接管任务从原执行分组移入独立分组，保留摘要中未返回的任务计数。 */
export function displayCounts(tasks: RuntimeTaskEntry[], totals?: Record<string, number>) {
  const counts: Record<string, number> = { ...totals }
  for (const task of tasks) {
    const status = displayStatus(task)
    if (totals && status === task.status) continue
    if (totals) counts[task.status] = Math.max(0, (counts[task.status] ?? 0) - 1)
    counts[status] = (counts[status] ?? 0) + 1
  }
  return counts
}

/** 状态分桶的人读文案与配色（唯一事实源，列表/详情/小窗共用）。 */
export const STATUS_PRESENTATION: Record<
  TaskDisplayStatus,
  { label: string; variant: BadgeVariant }
> = {
  taken_over: { label: "人工已接管", variant: "review" },
  running: { label: "运行中", variant: "running" },
  deferred: { label: "暂缓重试", variant: "warning" },
  waiting: { label: "等待处理", variant: "review" },
  blocked: { label: "阻塞", variant: "blocked" },
  failed: { label: "失败", variant: "failed" },
  completed: { label: "已完成", variant: "ready" },
  closed: { label: "已关闭", variant: "default" },
  unknown: { label: "状态未知", variant: "default" },
}

/**
 * 取得生命周期分桶的展示定义。
 *
 * @param status - 后端分桶值；未知取值回落到「状态未知」。
 * @returns 徽章文案与配色。
 */
export function runtimeStatusPresentation(
  status: string,
  waitingReason?: RuntimeTaskEntry["waiting_reason"]
): {
  label: string
  variant: BadgeVariant
} {
  if (status === "blocked" && waitingReason === "needs_reconciliation") {
    return { ...STATUS_PRESENTATION.blocked, label: "待核对" }
  }
  if (status === "waiting" && waitingReason === "interrupted") {
    return { ...STATUS_PRESENTATION.deferred, label: "执行中断" }
  }
  if (status === "waiting" && waitingReason === "claim_sync") {
    return { ...STATUS_PRESENTATION.waiting, label: "等待认领同步" }
  }
  if (status === "waiting" && waitingReason === "ci_recheck") {
    return { ...STATUS_PRESENTATION.waiting, label: "等待监督复核" }
  }
  if (status === "waiting" && waitingReason === "ci") {
    return { ...STATUS_PRESENTATION.waiting, label: "等待 CI" }
  }
  if (status === "waiting") {
    const label =
      waitingReason === "dependency"
        ? "等待依赖"
        : waitingReason === "queued"
          ? "待执行"
          : waitingReason === "human_review"
            ? "待人工评审"
            : "待再次检查"
    return { ...STATUS_PRESENTATION.waiting, label }
  }
  return (
    STATUS_PRESENTATION[status as TaskDisplayStatus] ??
    STATUS_PRESENTATION.unknown
  )
}
