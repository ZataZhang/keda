"use client"
import { useEffect, useState, type ReactNode } from "react"
import { Button } from "@/components/ui/button"
import { Badge } from "@/components/ui/badge"
import { ChevronRight, Search } from "lucide-react"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { RepositoryOverview, type IssueScope } from "@/components/agent-runner/repository-overview"
import type {
  ConsoleIssueEntry,
  RepositoryMonitoringOverview,
  IssueMonitoringSnapshot,
  RepositoryCompletionStats,
} from "@/lib/api/types"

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
  if (issue.labels.includes("human/taken-over")) return <span>人工已接管</span>
  const isFailed = issue.primary_label.includes("failed")
  const isBlocked = issue.primary_label.includes("blocked")
  const inProgress = /(?:running|supervising)$/.test(issue.primary_label)
  if (!isFailed && !isBlocked && !inProgress) return null
  return (
    <div className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 dark:border-amber-800 dark:bg-amber-950">
      <span className="text-xs text-amber-800 dark:text-amber-200">
        {inProgress ? "恢复前将核对执行权和原任务进度。" : isFailed
          ? "该 Issue 处于 failed 状态，可重试（label 翻转回 ready）或恢复发布。"
          : "该 Issue 处于 blocked 状态，可继续（启动 blocked-continue 进程）。"}
      </span>
      {!inProgress && <Button
        size="sm"
        variant="outline"
        className="ml-auto"
        disabled={pending}
        data-testid="issue-retry-failed"
        onClick={() => onAction(isFailed ? "retry_failed" : "blocked_continue")}
      >
        {pending ? "执行中…" : isFailed ? "重试" : "继续"}
      </Button>}
      {isFailed || inProgress ? (
        <Button
          size="sm"
          variant="outline"
          disabled={pending}
          data-testid="issue-recover-publish"
          onClick={() => onAction("recover_failed_publish")}
        >
          {pending ? "执行中…" : "恢复任务"}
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

  const repo = slot.kind === "ready" ? slot.repository : null
  const [expanded, setExpanded] = useState<boolean>()
  const attention = needsAttention(slot)
  const open = expanded ?? (attention || !!repo?.issues.length || issueScope === "all")
  const name = repo?.display_name || repoId
  const syncError = repo?.sync_error || repo?.sync_failure?.reason

  return (
    <section data-testid={`monitor-repo-${repoId}`} className="min-w-0 py-1.5">
      <div className="flex flex-wrap items-center gap-x-2">
        <button
          className="flex min-w-0 flex-1 basis-56 items-center gap-2 rounded-md px-1 py-2 text-left hover:bg-muted/60"
          data-testid="dashboard-repo-header"
          aria-expanded={repo ? open : undefined}
          disabled={!repo}
          onClick={() => setExpanded(!open)}
          title={repoId}
        >
          <ChevronRight
            className={`size-4 shrink-0 text-muted-foreground ${repo && open ? "rotate-90" : ""}`}
          />
          <span className="min-w-0 truncate text-sm font-semibold">{name}</span>
          {repo && name !== repoId && (
            <span className="hidden min-w-0 truncate text-xs text-muted-foreground sm:block">{repoId}</span>
          )}
          {repo ? (
            <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">
              {repo.issues.length ? repo.issues.length + " 个 Issue" : "暂无任务"}
            </span>
          ) : (
            <span className="ml-auto shrink-0 text-xs" data-testid={`dashboard-repo-missing-${repoId}`}>
              待同步
            </span>
          )}
          {attention && (
            <Badge variant={repo?.anomaly_summary.error ? "error" : "warning"} className="shrink-0">
              {syncError ? "同步失败" : repo?.anomaly_count ? "异常 " + repo.anomaly_count : "检查未通过"}
            </Badge>
          )}
        </button>
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="ghost"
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
      {repoRefreshState?.kind === "error" && (
        <p className="px-2 text-xs break-words text-destructive">{repoRefreshState.message}</p>
      )}
      {repo && open && (
        <div className="space-y-2 pb-2 sm:pl-7">
          {syncError && <p className="text-xs break-words text-destructive">{syncError}</p>}
          <RepositoryOverview
            repository={repo}
            stats={stats}
            onSelectIssue={(issue) => onSelectIssue(repoId, issue)}
            selectedIssueNumber={selectedIssueNumber}
            issueScope={issueScope}
            onScopeChange={(scope) => onScopeChange(repoId, scope)}
            allIssues={allIssues}
            onSelectConsoleIssue={(entry) => onSelectConsoleIssue(repoId, entry)}
          />
        </div>
      )}
    </section>
  )
}

/** 同步失败和环境检查失败同样需要关注，不计入 Issue 异常总数。 */
function needsAttention(slot: RepoSlot) {
  if (slot.kind !== "ready") return false
  const repo = slot.repository
  return Boolean(
    repo.anomaly_count || repo.sync_error || repo.sync_failure || Object.values(repo.health).includes(false)
  )
}

/** 先列出需关注和有任务的仓库，同组保持注册顺序。 */
export function MonitorList({
  slots,
  selectedRepoId,
  renderRepo,
  children,
}: {
  slots: RepoSlot[]
  selectedRepoId: string | null
  renderRepo: (slot: RepoSlot) => ReactNode
  children: ReactNode
}) {
  const [query, search] = useState("")
  const [filter, select] = useState("全部")
  const needle = query.trim().toLowerCase()
  const rows = slots
    .map((slot) => {
      const repo = slot.kind === "ready" ? slot.repository : null
      const active = !!repo?.issues.length
      const attention = needsAttention(slot)
      return {
        slot,
        active,
        attention,
        priority: attention ? 0 : active ? 1 : repo ? 3 : 2,
        matches:
          getRepoIdFromSlot(slot).toLowerCase().includes(needle) ||
          repo?.display_name.toLowerCase().includes(needle),
      }
    })
    .sort((a, b) => a.priority - b.priority)
  const filters = [
    { name: "全部", rows },
    { name: "需关注", rows: rows.filter((row) => row.attention) },
    { name: "有任务", rows: rows.filter((row) => row.active) },
  ]
  const shown = filters.find((group) => group.name === filter)!.rows.filter((row) => row.matches)
  return (
    <div className="grid min-w-0 grid-cols-1 gap-5 xl:grid-cols-2">
      <div className="min-w-0" data-testid="monitor-list">
        <div className="flex flex-wrap items-center gap-1 border-b pb-2">
          {filters.map((group) => (
            <Button
              key={group.name}
              size="sm"
              variant={filter === group.name ? "secondary" : "ghost"}
              aria-pressed={filter === group.name}
              onClick={() => select(group.name)}
              className="gap-1.5 px-2 text-xs"
            >
              {group.name}
              <span className="text-muted-foreground tabular-nums">{group.rows.length}</span>
            </Button>
          ))}
          <label className="relative ml-auto min-w-36 flex-1 sm:max-w-64">
            <Search aria-hidden className="absolute top-2 left-2.5 size-4 text-muted-foreground" />
            <Input
              type="search"
              aria-label="搜索仓库"
              placeholder="搜索仓库"
              value={query}
              onChange={(e) => search(e.target.value)}
              className="h-8 pl-8"
            />
          </label>
        </div>
        <div className="divide-y border-b">{shown.map((row) => renderRepo(row.slot))}</div>
        {!shown.length && (
          <div className="py-6 text-center text-sm text-muted-foreground">
            没有匹配的仓库。
            {(query || filter !== "全部") && (
              <Button
                size="sm"
                variant="link"
                onClick={() => {
                  search("")
                  select("全部")
                }}
              >
                清空筛选
              </Button>
            )}
          </div>
        )}
      </div>
      {!selectedRepoId || shown.some((row) => getRepoIdFromSlot(row.slot) === selectedRepoId) ? (
        children
      ) : (
        <p className="hidden py-3 text-sm text-muted-foreground xl:block">
          当前 Issue 不在筛选结果中，请从列表选择任务。
        </p>
      )}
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
