import type { RepositoryCompletionStats } from "@/lib/api/types"

/** 展示已跟踪任务的完成率。 */
export function CompletionSummaryStrip({ stats }: { stats: RepositoryCompletionStats | undefined }) {
  if (!stats || stats.total_tracked === 0) return null
  const percent = stats.completion_rate !== null ? `${Math.round(stats.completion_rate * 100)}%` : "—"
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
      <span className="font-medium text-slate-700 dark:text-slate-300">
        完成率 <strong>{percent}</strong>
      </span>
      <span>✓ {stats.completed}</span>
      <span className="text-red-600 dark:text-red-400">✗ {stats.failed}</span>
      <span className="text-amber-600 dark:text-amber-400">⛔ {stats.blocked}</span>
      <span>进行中 {stats.open_in_pipeline}</span>
    </div>
  )
}
