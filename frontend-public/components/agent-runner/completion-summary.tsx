import type { RepositoryCompletionStats } from "@/lib/api/types"

/** 展示已跟踪任务的完成率。 */
export function CompletionSummaryStrip({ stats }: { stats: RepositoryCompletionStats | undefined }) {
  if (!stats || stats.total_tracked === 0) return null
  const percent = stats.completion_rate !== null ? `${Math.round(stats.completion_rate * 100)}%` : "—"
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground tabular-nums">
      <span className="font-medium text-foreground">
        完成率 <strong>{percent}</strong>
      </span>
      <span>完成 {stats.completed}</span>
      <span className={stats.failed ? "text-destructive" : undefined}>失败 {stats.failed}</span>
      <span className={stats.blocked ? "text-amber-700 dark:text-amber-400" : undefined}>阻塞 {stats.blocked}</span>
      <span>进行中 {stats.open_in_pipeline}</span>
    </div>
  )
}
