import type { RuntimeTaskEntry } from "@/lib/api/types";
import { formatLifecycleDuration } from "@/components/backlog/prd-lifecycle-format";
import { formatLocalClockTime, formatLocalDateTime } from "@/lib/utils";
import { isQueuedRuntimeTask } from "@/lib/runtime-task";
import { runtimeStatusPresentation } from "./runtime-task-presentation";

/** 运行结果文案在行内与详情说明中共用。 */
export const OUTCOME_LABELS: Record<string, string> = {
  completed: "成功",
  success: "成功",
  failed: "失败",
  blocked: "阻塞",
  deferred: "暂缓重试",
};

/** 仅在本轮有可靠的自动恢复依据时给出时间，跨日保留日期。 */
export function deferredRetryHint(task: RuntimeTaskEntry): string | null {
  const summary = task.recovery_summary;
  if (task.status !== "deferred" || summary?.owner !== "runner") return null;
  const deadline = task.retry_at && new Date(task.retry_at);
  const now = new Date();
  if (!deadline || !(deadline > now)) return `${summary.reason}，${summary.next_step}`;
  const localTime = deadline.toDateString() === now.toDateString()
    ? formatLocalClockTime(task.retry_at)
    : formatLocalDateTime(task.retry_at);
  return `${summary.reason}，预计 ${localTime} 后自动重试`;
}

/** 共享运行耗时口径，区分历史运行和当前轮次。 */
export function RuntimeTaskDuration({
  task,
  historical = false,
  compact = false,
}: {
  task: RuntimeTaskEntry;
  historical?: boolean;
  compact?: boolean;
}) {
  if (!historical && isQueuedRuntimeTask(task)) return null;
  if (task.duration_seconds === null) return null;
  const label = task.finished_at ? "上次运行耗时" : task.status === "running" ? "本轮耗时" : "记录耗时";
  return (
    <span title={label}>
      <span className={compact ? "md:sr-only" : undefined}>{label}：</span>
      {formatLifecycleDuration(task.duration_seconds)}
    </span>
  );
}

/**
 * 展示当前卡点和下一步，旧响应仅展示已知的阻塞原因。
 *
 * @param props.task - 当前任务摘要。
 * @param props.compact - 是否使用任务行和桌面小窗的紧凑样式。
 * @returns 阻塞原因；没有对应监督摘要时返回 ``null``。
 */
export function RuntimeTaskBlockingReason({
  task,
  compact = false,
}: {
  task: RuntimeTaskEntry;
  compact?: boolean;
}) {
  const summary = task.recovery_summary;
  const retry = deferredRetryHint(task);
  if (retry) {
    return (
      <span className="mt-1 block text-xs break-words text-muted-foreground" data-testid="runtime-task-recovery-summary">
        {retry}
      </span>
    );
  }
  if (summary) {
    const owner = {
      runner: "执行器", human: "人工", ci: "CI", upstream: "上游", unknown: "待核实",
    }[summary.owner] ?? "待核实";
    return (
      <span
        className="mt-1 block text-xs break-words text-muted-foreground"
        data-testid="runtime-task-recovery-summary"
      >
        <span className={compact ? "line-clamp-2" : "block whitespace-pre-wrap"} title={summary.reason}>
          当前原因：{summary.reason}
        </span>
        <span className="block">责任方：{owner} · 下一步：{summary.next_step}</span>
      </span>
    );
  }
  const blockingReason = task.blocking_reason?.trim();
  if (task.status !== "blocked" || !blockingReason) return null;

  return (
    <span
      className={
        compact
          ? "mt-1 line-clamp-2 block max-w-full text-xs break-words text-amber-800 dark:text-amber-300"
          : "block rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm break-words whitespace-pre-wrap text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
      }
      title={blockingReason}
      data-testid="runtime-task-blocking-reason"
    >
      阻塞原因：{blockingReason}
    </span>
  );
}

/** 活动列表包含状态待核实的任务，避免未知状态被历史任务掩盖。 */
export function isActiveRuntimeTask(task: RuntimeTaskEntry): boolean {
  return task.status !== "completed" && task.status !== "closed";
}

/** 在列表、小窗和详情中直接披露运行依据及历史终态。 */
export function RuntimeTaskObservation({
  task,
  showLastOutcome = !isQueuedRuntimeTask(task),
}: {
  task: RuntimeTaskEntry;
  /** 当前状态区域可隐藏历史结果，历史区域和列表默认保留。 */
  showLastOutcome?: boolean;
}) {
  const lastObservedStatus = task.last_observed_status
    ? runtimeStatusPresentation(task.last_observed_status, task.waiting_reason).label
    : null;
  const staleObservation = task.sync_error
    ? task.last_observed_at
      ? lastObservedStatus
        ? `最后确认状态：${lastObservedStatus} · ${formatLocalDateTime(task.last_observed_at)}（快照已过期）`
        : `最后一次同步：${formatLocalDateTime(task.last_observed_at)}（快照已过期；当时状态未能判定）`
      : "尚无可用的成功快照，GitHub 恢复后会重新确认。"
    : null;
  const reason = deferredRetryHint(task)
    ? staleObservation
    : task.sync_error
    ? `状态同步失败，正在自动重试：${task.sync_error}。${staleObservation}`
    : task.status === "running"
      ? `${task.status_reason ?? "监控标记运行"}；运行标记不代表执行进程已探活。`
      : task.status === "unknown" || task.status === "closed" || task.status === "deferred"
        ? task.status_reason
        : null;
  const lastOutcome = showLastOutcome ? task.last_outcome : null;
  if (!reason && !lastOutcome) return null;
  return (
    <span className="mt-1 block text-xs text-slate-500" data-testid="runtime-task-observation">
      {reason}
      {reason && lastOutcome ? " · " : ""}
      {lastOutcome ? `上次运行结果：${OUTCOME_LABELS[lastOutcome] ?? lastOutcome}` : ""}
    </span>
  );
}
