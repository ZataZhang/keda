"use client"
import { useEffect, useState } from "react"
import { CompletionSummaryStrip } from "@/components/agent-runner/completion-summary"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { RepositoryOverview, type IssueScope } from "@/components/agent-runner/repository-overview"
import type {
  ConsoleIssueEntry,
  RepositoryMonitoringOverview,
  IssueMonitoringSnapshot,
  RepositoryCompletionStats,
} from "@/lib/api/types"
import { formatLocalDateTime } from "@/lib/utils"
/** 单仓库卡片的刷新状态。 */
export type RepoRefreshState =
  | { kind: "idle" }
  | { kind: "loading"; startedAt: number }
  | { kind: "ready" }
  | { kind: "error"; message: string }

const STUCK_THRESHOLD_SECONDS = 120

/** 单个仓库的快照或待同步占位。 */
export type RepoSlot =
  /** 当前启用但本地还没有快照：显示"尚未同步"占位卡，等待后端首扫。 */
  { kind: "missing"; repoId: string } | { kind: "ready"; repository: RepositoryMonitoringOverview }

/** 统一读取已加载与待同步仓库的标识。 */
export function getRepoIdFromSlot(slot: RepoSlot): string {
  if (slot.kind === "ready") return slot.repository.repo_id
  return slot.repoId
}

/** 渲染单仓库远端同步按钮及其运行状态。 */
function RepoRefreshButton({
  repoId,
  state,
  onRefresh,
}: {
  repoId: string
  state: RepoRefreshState | undefined
  onRefresh: (repoId: string) => void
}) {
  const kind = state?.kind ?? "idle"
  if (kind === "loading") {
    return (
      <Button size="sm" variant="ghost" disabled data-testid={`dashboard-refresh-repo-${repoId}`}>
        同步中…
      </Button>
    )
  }
  if (kind === "error") {
    return (
      <Button
        size="sm"
        variant="outline"
        onClick={() => onRefresh(repoId)}
        data-testid={`dashboard-refresh-repo-${repoId}`}
      >
        重试
      </Button>
    )
  }
  return (
    <Button
      size="sm"
      variant="ghost"
      onClick={() => onRefresh(repoId)}
      data-testid={`dashboard-refresh-repo-${repoId}`}
    >
      {kind === "ready" ? "✓ 已同步" : "远端同步"}
    </Button>
  )
}

/** 展示该 Issue 当前可用的恢复操作。 */
export function IssueActionBar({
  issue,
  pending,
  onAction,
}: {
  issue: IssueMonitoringSnapshot
  pending: boolean
  onAction: (action: "retry_failed" | "blocked_continue" | "recover_failed_publish") => void
}) {
  const isFailed = issue.primary_label.includes("failed")
  const isBlocked = issue.primary_label.includes("blocked")
  if (!isFailed && !isBlocked) return null
  return (
    <div className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 dark:border-amber-800 dark:bg-amber-950">
      <span className="text-xs text-amber-800 dark:text-amber-200">
        {isFailed
          ? "该 Issue 处于 failed 状态，可重试（label 翻转回 ready）或恢复发布。"
          : "该 Issue 处于 blocked 状态，可继续（启动 blocked-continue 进程）。"}
      </span>
      <Button
        size="sm"
        variant="outline"
        className="ml-auto"
        disabled={pending}
        data-testid="issue-retry-failed"
        onClick={() => onAction(isFailed ? "retry_failed" : "blocked_continue")}
      >
        {pending ? "执行中…" : isFailed ? "重试" : "继续"}
      </Button>
      {isFailed ? (
        <Button
          size="sm"
          variant="outline"
          disabled={pending}
          data-testid="issue-recover-publish"
          onClick={() => onAction("recover_failed_publish")}
        >
          {pending ? "执行中…" : "恢复发布"}
        </Button>
      ) : null}
    </div>
  )
}

/** 在仓库卡片内切换同步范围和选中条目。 */
export function RepoCard({
  slot,
  stats,
  selectedIssueNumber,
  onSelectIssue,
  onRefresh,
  repoRefreshState,
  issueScope,
  onScopeChange,
  allIssues,
  onSelectConsoleIssue,
  onRepoAction,
  repoActionPendingKey,
}: {
  slot: RepoSlot
  stats: RepositoryCompletionStats | undefined
  selectedIssueNumber: number | null
  onSelectIssue: (repoId: string, issue: IssueMonitoringSnapshot) => void
  onRefresh: (repoId: string) => void
  repoRefreshState: RepoRefreshState | undefined
  issueScope: IssueScope
  onScopeChange: (repoId: string, scope: IssueScope) => void
  allIssues: ConsoleIssueEntry[] | null
  onSelectConsoleIssue: (repoId: string, entry: ConsoleIssueEntry) => void
  onRepoAction: (repoId: string, action: "run_once") => void
  repoActionPendingKey: string | null
}) {
  const repoId = getRepoIdFromSlot(slot)
  const repoActionBusy = repoActionPendingKey?.startsWith(`${repoId}:`) ?? false

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2 px-1">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="font-mono text-xs text-slate-700 dark:text-slate-300"
            data-testid="dashboard-repo-header"
          >
            {repoId}
          </span>
          {slot.kind === "ready" ? <CompletionSummaryStrip stats={stats} /> : null}
        </div>
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2 text-xs"
            disabled={slot.kind !== "ready" || repoActionBusy}
            data-testid={`dashboard-run-once-${repoId}`}
            onClick={() => onRepoAction(repoId, "run_once")}
          >
            {repoActionPendingKey === `${repoId}:run_once` ? "启动中…" : "跑一轮"}
          </Button>
          <RepoRefreshButton repoId={repoId} state={repoRefreshState} onRefresh={onRefresh} />
        </div>
      </div>
      {slot.kind === "ready" ? (
        <RepositoryOverview
          repository={slot.repository}
          onSelectIssue={(issue) => onSelectIssue(repoId, issue)}
          selectedIssueNumber={selectedIssueNumber}
          issueScope={issueScope}
          onScopeChange={(scope) => onScopeChange(repoId, scope)}
          allIssues={allIssues}
          onSelectConsoleIssue={(entry) => onSelectConsoleIssue(repoId, entry)}
        />
      ) : (
        <Card data-testid={`dashboard-repo-missing-${repoId}`}>
          <CardContent className="flex items-center gap-3 py-6">
            <Skeleton className="h-10 w-10 rounded-full" />
            <div className="flex-1 space-y-2">
              <Skeleton className="h-3 w-2/3" />
              <Skeleton className="h-3 w-1/2" />
            </div>
            <span className="text-xs text-slate-500">尚未同步，等待后台扫描…</span>
          </CardContent>
        </Card>
      )}
    </div>
  )
}

/** 汇总本轮扫描中可用的仓库快照。 */
export function SummaryStrip({
  repositoryCount,
  loadedCount,
  issueCount,
  anomalyCount,
  scannedAt,
}: {
  repositoryCount: number
  loadedCount: number
  issueCount: number
  anomalyCount: number
  scannedAt: string
}) {
  const allLoaded = loadedCount >= repositoryCount && repositoryCount > 0
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
      <Badge variant={allLoaded ? "ready" : "warning"}>
        仓库 {loadedCount}/{repositoryCount}
      </Badge>
      <Badge variant="default">活跃 Issue {issueCount}</Badge>
      <Badge variant={anomalyCount > 0 ? "warning" : "ready"} className="text-xs">
        异常 {anomalyCount}
      </Badge>
      <span className="ml-auto font-mono text-[11px] text-slate-400">
        {scannedAt ? `scanned_at ${formatLocalDateTime(scannedAt)}` : "等待首批结果…"}
      </span>
    </div>
  )
}

/** 等待本机快照时提供耗时反馈。 */
export function LoadingSkeleton() {
  const [elapsed, setElapsed] = useState(0)

  useEffect(() => {
    const timer = setInterval(() => setElapsed((e) => e + 1), 1000)
    return () => clearInterval(timer)
  }, [])

  const remaining = Math.max(0, 15 - elapsed)
  const isStuck = elapsed > STUCK_THRESHOLD_SECONDS

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs text-slate-500">
          <span>正在扫描仓库状态，请稍候…</span>
          <span className="font-mono">
            {remaining > 0
              ? `预计还需 ${remaining} 秒`
              : isStuck
                ? "用时较长，可点击「立即远端同步」切换异步模式"
                : "即将完成，请稍候…"}
          </span>
        </div>
        <Skeleton className="h-64" />
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs text-slate-500">
          <span>加载 Issue 详情与事件时间线…</span>
          {isStuck ? (
            <span className="text-amber-600 dark:text-amber-400">首次加载 7 个仓库需要较长时间</span>
          ) : null}
        </div>
        <Skeleton className="h-64" />
      </div>
    </div>
  )
}
