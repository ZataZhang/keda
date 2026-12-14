"use client"

import { useState } from "react"
import { CompletionSummaryStrip } from "@/components/agent-runner/completion-summary"
import { RecentRunGroups } from "@/components/agent-runner/recent-run-groups"
import { RunDetailDialog } from "@/components/agent-runner/run-detail-dialog"
import { fetchCompletionStats, fetchRecentRuns } from "@/lib/api/console"
import type { RunRecordEntry } from "@/lib/api/types"
import { useResource } from "@/lib/use-console-resource"
import { Button } from "@/components/ui/button"

/** 最近运行接口只支持仓库范围，独立于费用账本的日期区间。 */
const listRuns = (repoId?: string) => fetchRecentRuns({ repoId, limit: 50 })

/** 复用看板的完成率口径，保留同一 Issue 多次运行的独立详情。 */
export function RecentActivity({ repositoryId }: { repositoryId: string }) {
  const [version, refresh] = useState(0)
  const [selected, select] = useState<RunRecordEntry | null>(null)
  const summary = useResource(fetchCompletionStats, undefined, version)
  const history = useResource(listRuns, repositoryId || undefined, version)
  const repositories = summary?.value?.filter((repo) => !repositoryId || repo.repo_id === repositoryId)
  return (
    <section
      id="recent-activity"
      aria-label="近期运行"
      className="scroll-mt-20 space-y-3 rounded-lg border bg-card p-4"
    >
      <header className="flex items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">近期运行</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            当前仓库范围的完成率和最近 50 次运行，不受账本日期限制。
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => refresh((v) => v + 1)}>
          刷新记录
        </Button>
      </header>
      {summary?.error && <p role="alert">完成率读取失败 · {summary.error}</p>}
      {repositories?.map((repo) => (
        <div key={repo.repo_id} className="flex flex-wrap items-center gap-3 border-b pb-2 text-sm">
          <span>{repo.display_name || repo.repo_id}</span>
          {repo.error ? (
            <span>{repo.error}</span>
          ) : repo.total_tracked ? (
            <CompletionSummaryStrip stats={repo} />
          ) : (
            <span>暂无跟踪任务</span>
          )}
          {repo.truncated && <span>仅统计部分任务</span>}
        </div>
      ))}
      {!history ? (
        <p role="status">加载运行记录…</p>
      ) : history.error ? (
        <p role="alert">运行记录读取失败 · {history.error}</p>
      ) : history.value?.length ? (
        <RecentRunGroups recentRuns={history.value} onSelectRun={select} />
      ) : (
        <p className="text-sm text-muted-foreground">暂无运行记录</p>
      )}
      <RunDetailDialog
        run={selected}
        open={!!selected}
        onOpenChange={(open) => {
          if (!open) select(null)
        }}
      />
    </section>
  )
}
