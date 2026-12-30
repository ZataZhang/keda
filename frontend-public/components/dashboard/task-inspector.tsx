"use client"

import { useState, useEffect, type ReactNode } from "react"
import Link from "next/link"
import { CheckCircle2, Clock3, Terminal, GitPullRequest } from "lucide-react"
import { fetchIssueCostStats, fetchModelPricingSettings } from "@/lib/api/console"
import type { RuntimeTaskEntry, IssueCostStatsIssue, ModelTokenPricing } from "@/lib/api/types"
import { describeCall } from "@/lib/invocation-summary"
import { deferredRetryHint } from "./runtime-task-observation"
import { formatLocalDateTime } from "@/lib/utils"
import { isQueuedRuntimeTask } from "@/lib/runtime-task"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { consoleTabClassName } from "@/components/layout/console-page"
import { estimateModelUsageCost, formatUsdCost, modelPriceIndex } from "@/lib/model-pricing"
import { ModelUsageTable, formatIssueCost } from "@/components/stats/issue-cost-ledger-section"
import type { LogScope } from "@/components/backlog/log-context"
import { PrdIssueOutputView } from "@/components/backlog/prd-issue-output-view"
import { RecoveryDetails, recoverySummary } from "./recovery-summary"
import { IssueConfiguration } from "./issue-configuration"
import { IssueExecutions } from "./issue-executions"
import { runtimePhaseLabel } from "./runtime-task-phase"
import { displayStatus, runtimeStatusPresentation } from "./runtime-task-presentation"
import { RuntimeTaskHumanReviewPage } from "./runtime-task-evidence-page"
import { evidenceVideoUrl, runtimeTaskKey } from "./runtime-task-list"
import { useTaskInvocations } from "./runtime-task-run"

type TaskProps = { task: RuntimeTaskEntry }
const panels = ["执行过程", "执行配置", "日志", "交付证据", "成本", "状态与操作"] as const
export type TaskPanel = (typeof panels)[number]

/** 按需读取本地账本并显式说明统计窗口，不把整段用量当作当前调用的费用。 */
function TaskLedger({ task, historical }: TaskProps & { historical: boolean }) {
  const [ledger, setLedger] = useState<{
    issue?: IssueCostStatsIssue
    prices: ModelTokenPricing[]
    partial: boolean
    pricingError: boolean
  }>()
  const [error, setError] = useState("")
  const { repo_id: repoId, issue_number: issueNumber } = task
  useEffect(() => {
    let active = true
    const end = new Date(),
      start = new Date(end)
    start.setUTCDate(start.getUTCDate() - 29)
    Promise.all([
      fetchIssueCostStats({
        repoId,
        includeGitHub: false,
        startDate: start.toISOString().slice(0, 10),
        endDate: end.toISOString().slice(0, 10),
      }),
      fetchModelPricingSettings().catch(() => null),
    ])
      .then(([stats, prices]) => {
        if (active)
          setLedger({
            issue: stats.repositories
              .find((repo) => repo.repo_id === repoId)
              ?.issues.find((issue) => issue.issue_number === issueNumber),
            prices: prices?.models ?? [],
            partial: stats.truncated_run_history,
            pricingError: !prices,
          })
      })
      .catch(() => {
        if (active) setError("本机账本读取失败。")
      })
    return () => {
      active = false
    }
  }, [repoId, issueNumber])
  const issue = ledger?.issue
  const { invocations, invocationError, hasRunWindow } = useTaskInvocations(
    task, historical, !!ledger && !issue
  )
  const prices = modelPriceIndex(ledger?.prices ?? [])
  const used = invocations?.filter((run) => run.token_usage)
  return (
    <section className="min-w-0 space-y-4 text-sm">
      <p className="text-muted-foreground">当前 Issue · 最近 30 个 UTC 自然日 · 本机账本</p>
      {error ? (
        <p role="alert">{error}</p>
      ) : ledger ? (
        <>
          {ledger.partial && <p>运行历史已截断，以下仅含已返回的记录。</p>}
          {ledger.pricingError && <p role="alert">无法读取报价，仅展示用量。</p>}
          {issue ? (
            <>
              <div className="grid grid-cols-3 gap-3">
                {[
                  ["估算成本", formatIssueCost(issue, ledger.prices)],
                  ["输入 Token", issue.totals.input_tokens.toLocaleString()],
                  ["输出 Token", issue.totals.output_tokens.toLocaleString()],
                ].map(([label, value]) => (
                  <div key={label}>
                    <span className="text-xs text-muted-foreground">{label}</span>
                    <p className="text-lg font-semibold break-words tabular-nums">
                      {label !== "估算成本" && !issue.totals.usage_count ? "—" : value}
                    </p>
                  </div>
                ))}
              </div>
              <div className="space-y-2 text-xs">
                {issue.model_usage.map((usage) => {
                  const price = prices.get(usage.model_id)
                  if (!price) return null
                  const costs = [
                    usage.totals.input_tokens * price.input_usd_per_million,
                    usage.totals.output_tokens * price.output_usd_per_million,
                    usage.totals.cache_read_input_tokens * price.cache_read_usd_per_million,
                    usage.totals.cache_creation_input_tokens * price.cache_creation_usd_per_million,
                  ]
                  const total = estimateModelUsageCost({ [usage.model_id]: usage.totals }, [price]).costUsd
                  return (
                    <details key={usage.model_id} className="rounded-md border p-3">
                      <summary className="cursor-pointer">{usage.model_id} · 单价与费用占比</summary>
                      <p className="my-2 text-muted-foreground">USD / 百万 Token · 按本机当前价格估算</p>
                      {[
                        price.input_usd_per_million,
                        price.output_usd_per_million,
                        price.cache_read_usd_per_million,
                        price.cache_creation_usd_per_million,
                      ].map((rate, i) => (
                        <div className="grid grid-cols-[1fr_1fr_2fr_1fr] gap-2 py-1 tabular-nums" key={i}>
                          <span>{["输入", "输出", "缓存读", "缓存写"][i]}</span>
                          <span>${rate}</span>
                          <span>{formatUsdCost(costs[i] / 1e6)}</span>
                          <span>{total ? (costs[i] / 1e4 / total).toFixed(1) + "%" : "—"}</span>
                        </div>
                      ))}
                    </details>
                  )
                })}
              </div>
              <ModelUsageTable
                modelUsage={issue.model_usage}
                pricingModels={ledger.prices}
                emptyLabel="暂无可关联用量。"
              />
            </>
          ) : invocationError ? (
            <p role="alert">{invocationError}</p>
          ) : hasRunWindow && !invocations ? (
            <p>正在读取本次运行…</p>
          ) : used?.length ? (
            <div className="space-y-2">
              <p className="font-medium">本次运行 · {used.length}/{invocations?.length} 次调用有用量记录</p>
              <p className="text-xs text-muted-foreground">
                近 30 天账本未关联此任务。以下仅列出本次运行的已知用量，费用按本机当前单价估算。
              </p>
              {used.map((run) => {
                const call = describeCall(run, ledger.pricingError ? null : ledger.prices)
                return (
                  <div key={run.invocation_id} className="flex justify-between gap-3 border-t py-2 text-xs">
                    <div className="min-w-0 [overflow-wrap:anywhere]">
                      {runtimePhaseLabel(run.phase)} · {call.model || run.executor}
                    </div>
                    <div className="shrink-0 text-right tabular-nums">
                      {call.fee}
                      <p className="text-muted-foreground">
                        {run.token_usage?.total_tokens.toLocaleString("en-US")} Token
                      </p>
                    </div>
                  </div>
                )
              })}
            </div>
          ) : (
            <p>期间没有该任务的执行用量。</p>
          )}
        </>
      ) : (
        "读取中…"
      )}
      <Link
        href={{
          pathname: "/app/stats/",
          query: {
            repo: repoId,
            q: "#" + issueNumber,
            issue: repoId + "#" + issueNumber,
          },
        }}
        className="text-primary"
      >
        查看统计与计价 ↗
      </Link>
    </section>
  )
}

/** 展示可核验的人审页与视频，不推断证据版本或审核结果。 */
function TaskEvidence({ task }: TaskProps) {
  const [review, open] = useState(false)
  return (
    <div className="space-y-4 text-sm">
      {task.pr_label_warning && <p>{task.pr_label_warning}</p>}
      {task.evidence_page_available && (
        <Button variant="outline" onClick={() => open(true)}>
          查看人审页
        </Button>
      )}
      {task.evidence_video_available && (
        <video src={evidenceVideoUrl(task)} className="max-h-[52vh] w-full rounded-md bg-black" controls />
      )}
      {!task.evidence_page_available && !task.evidence_video_available && (
        <p className="text-muted-foreground">此任务暂无可打开的人审页或证据视频。</p>
      )}
      {review && (
        <RuntimeTaskHumanReviewPage
          repoId={task.repo_id}
          issueNumber={task.issue_number}
          prdPath={task.prd_path}
          identity={runtimeTaskKey(task)}
          onClose={() => open(false)}
        />
      )}
    </div>
  )
}

/** 连续浏览时保留当前栏目，各任务的日志和账本在身份变化时重新挂载。 */
export function TaskInspector({
  task,
  timelineTarget,
  panel,
  select,
  children,
}: TaskProps & {
  timelineTarget?: { invocation?: string; event?: string; top?: number }
  panel: TaskPanel
  select: (name: TaskPanel) => void
  children: ReactNode
}) {
  const invocation = timelineTarget?.invocation
  const status = runtimeStatusPresentation(task.status, task.waiting_reason)
  const held = displayStatus(task) === "taken_over"
  const historical = task.status !== "running" || Boolean(task.finished_at || task.last_outcome)
  const queued = isQueuedRuntimeTask(task)
  const recovery = !task.blocking_reason && !task.sync_error && recoverySummary(task)
  const problem =
    task.blocking_reason || deferredRetryHint(task) || task.sync_error || (!queued && (task.failure_reason || task.last_error_summary))
  const showProblemLog = problem && task.started_at && task.waiting_reason !== "needs_reconciliation"
  const [scope, selectScope] = useState<LogScope>()
  const linked = useTaskInvocations(task, historical, !!invocation && !scope && panel === "日志")
  const call = linked.invocations?.find((row) => row.invocation_id === invocation)
  const [history, show] = useState(false)
  return (
    <article
      className="min-w-0 space-y-4 px-5 py-4 xl:px-8"
      data-testid={panel === "状态与操作" ? undefined : "runtime-task-detail"}
    >
      <header className="space-y-3">
        {held && <Badge variant="review">人工已接管</Badge>}
        <Badge variant={status.variant}>{held && "原状态 · "}{status.label}</Badge>
        <h2 className="text-xl leading-snug font-semibold break-words xl:text-2xl">
          {task.issue_title || runtimeTaskKey(task)}
        </h2>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-muted-foreground empty:hidden">
          {task.agent && (
            <span className="flex items-center gap-1">
              <Terminal className="size-4" />
              {task.agent}
            </span>
          )}
          {task.pr_number && (
            <span className="flex items-center gap-1">
              <GitPullRequest className="size-4" />
              PR #{task.pr_number}
            </span>
          )}
          {task.started_at && (
            <span className="flex items-center gap-1">
              <Clock3 className="size-3.5" />
              {formatLocalDateTime(task.started_at)}
            </span>
          )}
        </div>
      </header>
      <div className="flex overflow-x-auto border-b">
        {panels.map((name) => (
          <button
            key={name}
            className={consoleTabClassName(name === panel) + " whitespace-nowrap"}
            aria-pressed={name === panel}
            onClick={() => select(name)}
          >
            {name}
          </button>
        ))}
      </div>
      {panel === "状态与操作" ? (
        children
      ) : panel === "执行配置" ? (
        <IssueConfiguration task={task} historical={historical} />
      ) : panel === "成本" ? (
        <TaskLedger task={task} historical={historical} />
      ) : panel === "交付证据" ? (
        <TaskEvidence task={task} />
      ) : (
        <>
          {queued && !history ? (
            <div className="space-y-3 text-sm">
              <p>本轮尚未开始。{task.status_reason}</p>
              {task.started_at && (
                <Button variant="outline" onClick={() => show(true)}>
                  查看上次运行
                </Button>
              )}
            </div>
          ) : panel === "日志" ? (
            task.started_at ? (
              <div className="flex min-h-80 flex-col">
                <p className="mb-2 text-sm">{historical ? "历史输出" : "实时输出"}</p>
                <PrdIssueOutputView
                  scope={{
                    commit: task.head_sha ?? undefined,
                    agent: task.agent ?? undefined,
                    runner: task.executor_host ?? undefined,
                    ...(scope ?? {
                      invocation,
                      phase: call?.phase,
                      attempt: call?.log_attempt_id ?? undefined,
                    }),
                  }}
                  repoId={task.repo_id}
                  issueNumber={task.issue_number}
                  mode={historical ? "history" : "live"}
                />
              </div>
            ) : (
              <p>没有可关联的日志。</p>
            )
          ) : (
            <IssueExecutions
              key={invocation ?? timelineTarget?.event}
              initialTarget={timelineTarget}
              task={task}
              historical={historical}
              openLog={(run) => {
                selectScope({
                  phase: run.phase,
                  agent: run.executor,
                  invocation: run.invocation_id,
                  attempt: run.log_attempt_id ?? undefined,
                })
                select("日志")
              }}
            />
          )}
          {panel === "执行过程" && (
            <div className="space-y-2 border-t pt-4 text-sm">
              <p className="flex items-center gap-2 font-medium">
                {task.status === "completed" && <CheckCircle2 className="size-4 text-emerald-600" />}
                {held ? "接管前的执行情况" : problem ? "需要关注" : status.label}
              </p>
              {recovery ? (
                <RecoveryDetails summary={recovery} />
              ) : (
                <p className="break-words whitespace-pre-wrap text-muted-foreground">
                  {problem || task.status_reason || runtimePhaseLabel(task.phase)}
                </p>
              )}
              <Button
                size="sm"
                variant="outline"
                onClick={() => select(showProblemLog ? "日志" : "状态与操作")}
              >
                {showProblemLog ? "查看日志" : "查看状态与操作"}
              </Button>
            </div>
          )}
        </>
      )}
    </article>
  )
}
