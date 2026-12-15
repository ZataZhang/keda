import { useState, useEffect } from "react"
import type { InvocationNode, RunInvocationDetailEntry } from "@/lib/api/types"
import { formatUsdCost } from "@/lib/model-pricing"
import { fetchModelPricingSettings, fetchRunExecutionDetails, fetchRuntimeTasks } from "@/lib/api/console"
import { describeCall } from "@/lib/invocation-summary"
import { formatTaskDuration } from "@/lib/runtime-task"
import { runWithLimit } from "@/lib/run-with-limit"
import { invocationOutcomeBadge } from "@/components/backlog/prd-lifecycle-format"
type Sample = {
  group: string
  groupKey?: string
  duration: number | null
  cost?: number | null
  tokens?: number
  success?: boolean
}
export type BoardSample = Sample & {
  identity?: InvocationNode | null
  phase: string
  usage?: RunInvocationDetailEntry["token_usage"]
  fee?: string
  replay?: { repo: string; run: string; execution: string; tab: string }
  id: string
  task: string
  label: string
  started: string
  outcome: string
}

/** 看板只查每个任务的当前或最近执行窗口，永不猜测对应的工作流节点。 */
async function boardReport(repo: string, signal: AbortSignal, progress: (value: string) => void) {
  const [snapshot, prices] = await Promise.all([
    fetchRuntimeTasks(false),
    fetchModelPricingSettings().catch(() => null),
  ])
  const tasks = snapshot.tasks.filter((t) => !repo || t.repo_id === repo)
  const windows = tasks.filter((t) => t.started_at && (t.finished_at || t.status === "running"))
  const samples = new Map<string, BoardSample>()
  let missing = 0
  let completed = 0
  await runWithLimit(windows, 3, async (task) => {
    if (signal.aborted) return
    try {
      const { invocations } = await fetchRunExecutionDetails({
        repoId: task.repo_id,
        issueNumber: task.issue_number,
        startedAt: task.started_at!,
        finishedAt: task.finished_at ?? undefined,
        invocationRunId: task.invocation_run_id,
        signal,
      })
      const key = task.repo_id + "#" + task.issue_number
      for (const call of invocations) {
        const { caption, cost, fee } = describeCall(call, prices?.models ?? null)
        const elapsed =
          call.started_at && call.finished_at
            ? (Date.parse(call.finished_at) - Date.parse(call.started_at)) / 1000
            : NaN
        const seconds = call.duration_seconds ?? elapsed
        samples.set(JSON.stringify([key, call.invocation_id]), {
          id: call.invocation_id,
          task: key,
          started: call.started_at ?? "",
          group: call.phase,
          phase: call.phase,
          usage: call.token_usage,
          fee,
          identity: call.node_identity,
          label: [call.executor, caption].filter(Boolean).join(" · "),
          outcome: invocationOutcomeBadge(call.outcome).label,
          success:
            call.outcome === "ok"
              ? true
              : ["error", "timeout", "failed"].includes(call.outcome)
                ? false
                : undefined,
          duration: Number.isFinite(seconds) && seconds >= 0 ? seconds : null,
          cost,
          tokens: call.token_usage?.total_tokens,
        })
      }
    } catch {
      missing++
    } finally {
      completed++
      if (!signal.aborted && completed % 5 === 0) progress(completed + " / " + windows.length)
    }
  })
  return {
    samples: [...samples.values()].sort(
      (a, b) => (Date.parse(b.started) || 0) - (Date.parse(a.started) || 0)
    ),
    missing,
    windows: windows.length,
    total: tasks.length,
    partial: snapshot.truncated || snapshot.unavailable_sources?.length || snapshot.missing_repo_ids?.length,
    pricing: !!prices,
  }
}

/** 同列按各自有值的样本计算，缺测不推成零。 */
export function Metrics({ rows }: { rows: Sample[] }) {
  const closed = rows.filter((r) => r.success != null)
  const times = rows.flatMap((r) => (r.duration == null ? [] : [r.duration]))
  const tokens = rows.flatMap((r) => (r.tokens == null ? [] : [r.tokens]))
  const costs = rows.flatMap((r) => (r.cost == null ? [] : [r.cost]))
  const sum = (values: number[]) => values.reduce((a, b) => a + b, 0)
  return (
    <>
      {[
        ["次数", rows.length],
        [
          "成功率",
          closed.length
            ? ((100 * closed.filter((r) => r.success).length) / closed.length).toFixed(1) + "%"
            : "—",
        ],
        ["平均耗时", times.length ? formatTaskDuration(sum(times) / times.length) : "—"],
        ["已知 Token", tokens.length ? sum(tokens).toLocaleString("en-US") : "—"],
        ["已知估价", costs.length ? formatUsdCost(sum(costs)) : "—"],
      ].map(([label, value]) => (
        <span
          key={label}
          className="min-w-0 text-left [overflow-wrap:anywhere] tabular-nums @[32rem]:text-right"
        >
          <span className="block text-muted-foreground @[42rem]:hidden">{label}</span>
          {value}
        </span>
      ))}
    </>
  )
}

/** 在运行分析和节点抽屉使用相同的任务范围、去重和计价规则。 */
export function useBoardReport(repo: string) {
  const [board, setBoard] = useState<Awaited<ReturnType<typeof boardReport>>>()
  const [failed, fail] = useState(false)
  const [progress, setProgress] = useState("")
  const [refresh, reload] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    boardReport(repo, controller.signal, setProgress)
      .then((result) => {
        if (!controller.signal.aborted) setBoard(result)
      })
      .catch(() => {
        if (!controller.signal.aborted) fail(true)
      })
    return () => controller.abort()
  }, [repo, refresh])

  /** 清空上次结果并重新读取任务窗口。 */
  function refreshBoard() {
    setProgress("")
    fail(false)
    setBoard(undefined)
    reload(refresh + 1)
  }
  return { board, failed, progress, refreshBoard }
}
