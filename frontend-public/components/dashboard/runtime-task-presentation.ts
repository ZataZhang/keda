import type { BadgeVariant } from "@/components/ui/badge"
import type { RuntimeTaskEntry, RuntimeTaskStatus } from "@/lib/api/types"

/** 状态分桶的人读文案与配色（唯一事实源，列表/详情/小窗共用）。 */
export const STATUS_PRESENTATION: Record<
  RuntimeTaskStatus,
  { label: string; variant: BadgeVariant }
> = {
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
    STATUS_PRESENTATION[status as RuntimeTaskStatus] ??
    STATUS_PRESENTATION.unknown
  )
}
