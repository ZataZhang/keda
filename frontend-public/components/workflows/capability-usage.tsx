"use client"
import { useEffect, useState, useRef } from "react"
import Link from "next/link"
import { fetchWorkflowRunDetail, fetchWorkflowRuns } from "@/lib/api/workflows"
import { fetchModelPricingSettings } from "@/lib/api/console"
import { runWithLimit } from "@/lib/run-with-limit"
import { formatLocalDateTime } from "@/lib/utils"
import { estimateModelUsageCost, formatUsdCost } from "@/lib/model-pricing"
import type { WorkflowRunDetail, ModelTokenPricing, TokenUsageTotals } from "@/lib/api/types"
import { stateName, workflowName } from "./workflow-data"
import { Button } from "@/components/ui/button"

/** 只按运行时定义归属节点。重试分开计数，费用只归入产出用量的成功调用。 */
function usageRows(detail: WorkflowRunDetail, capability: string, prices: ModelTokenPricing[]) {
  const { run, executions, attempts } = detail
  const nodeIds = new Set(
    run.frozen_definition.nodes.filter((node) => node.capability === capability).map((node) => node.id)
  )
  return executions
    .filter((execution) => nodeIds.has(execution.node_id))
    .flatMap((execution) => {
      const usage = execution.outputs.invocation_usage as {
        reported_model?: string
        totals?: TokenUsageTotals
      } | null
      const calls = attempts.filter((call) => call.execution_id === execution.execution_id)
      const last = calls
        .filter((call) => call.state === "succeeded")
        .sort((a, b) => b.attempt_index - a.attempt_index)[0]
      return calls.map((call) => {
        const model = usage?.reported_model || call.effective_agent_config?.model
        const estimate =
          call === last && typeof model === "string" && usage?.totals
            ? estimateModelUsageCost({ [model]: usage.totals }, prices)
            : null
        const duration = call.finished_at
          ? (Date.parse(call.finished_at) - Date.parse(call.started_at)) / 1000
          : NaN
        return {
          run,
          call,
          node: execution.node_id,
          duration: Number.isFinite(duration) && duration >= 0 ? duration : null,
          cost: estimate?.pricedTokenCount ? estimate.costUsd : null,
        }
      })
    })
}

/** 打开统计后按当前仓库读取近期轨迹，未闭合与结果未知的尝试不进入成功率。 */
export function CapabilityUsage({ capability, repo }: { capability: string; repo?: string }) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")
  const [day, chooseDay] = useState("")
  const active = useRef(true)
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  const [report, setReport] = useState<{
    rows: ReturnType<typeof usageRows>
    missing: number
    pricing: boolean
    offset: number
    more: boolean
    seen: Set<string>
    prices: ModelTokenPricing[]
  }>()
  /** 只补取新页。分页期间出现新运行时按运行 ID 去重，同一批统计沿用相同单价。 */
  async function load(append: boolean) {
    setPending(true)
    setError("")
    const previous = append ? report : undefined
    const offset = previous?.offset ?? 0
    try {
      const [runs, settings] = await Promise.all([
        fetchWorkflowRuns(repo || undefined, offset),
        previous ? null : fetchModelPricingSettings().catch(() => null),
      ])
      const prices = previous?.prices ?? settings?.models ?? []
      const seen = new Set(previous?.seen)
      const rows = [...(previous?.rows ?? [])]
      let missing = previous?.missing ?? 0
      await runWithLimit(runs, 3, async (run) => {
        if (!active.current || seen.has(run.run_id)) return
        seen.add(run.run_id)
        try {
          const detail = await fetchWorkflowRunDetail(run.run_id)
          rows.push(...usageRows(detail, capability, prices))
        } catch {
          missing++
        }
      })
      if (!active.current) return
      if (!append) chooseDay("")
      setReport({
        rows: rows.sort((a, b) => Date.parse(b.call.started_at) - Date.parse(a.call.started_at)),
        prices,
        seen,
        offset: offset + runs.length,
        more: runs.length === 100 && seen.size !== previous?.seen.size,
        missing,
        pricing: previous?.pricing ?? !!settings,
      })
    } catch {
      if (active.current) setError("运行列表读取失败，请重试。")
    } finally {
      if (active.current) setPending(false)
    }
  }
  const all = report?.rows ?? []
  const days = new Map<string, { total: number; closed: number; passed: number }>()
  for (const { call } of all) {
    const key = formatLocalDateTime(call.started_at).slice(0, 10)
    const bucket = days.get(key) ?? { total: 0, closed: 0, passed: 0 }
    bucket.total++
    if (["succeeded", "failed"].includes(call.state)) bucket.closed++
    if (call.state === "succeeded") bucket.passed++
    days.set(key, bucket)
  }
  const rows = day ? all.filter(({ call }) => formatLocalDateTime(call.started_at).startsWith(day)) : all
  const closed = rows.filter((row) => ["succeeded", "failed"].includes(row.call.state))
  const success = closed.filter((row) => row.call.state === "succeeded").length
  const times = rows.flatMap((row) => (row.duration === null ? [] : [row.duration]))
  const prices = rows.flatMap((row) => (row.cost === null ? [] : [row.cost]))
  return (
    <section className="space-y-2 px-4 text-xs">
      <Button size="sm" variant="outline" disabled={pending} onClick={() => void load(false)}>
        {pending ? "正在读取运行…" : report ? "刷新执行统计" : "查看近期执行统计"}
      </Button>
      {report?.more && (
        <Button
          className="ml-2"
          variant="outline"
          size="sm"
          disabled={pending}
          onClick={() => void load(true)}
        >
          加载更早的运行
        </Button>
      )}
      {error && <p role="alert">{error}</p>}
      {report && (
        <>
          <p>
            已读取 {report.seen.size} 次运行 · {report.more ? "可继续加载" : "已到最早记录"}
          </p>
          {days.size > 0 && (
            <div className="max-h-40 space-y-1 overflow-auto">
              <button className="text-primary" onClick={() => chooseDay("")}>
                {day ? "清除日期筛选" : "每日成功率 · 选择日期查看明细"}
              </button>
              {[...days].map(([date, bucket]) => {
                const rate = bucket.closed ? (100 * bucket.passed) / bucket.closed : null
                return (
                  <button
                    key={date}
                    aria-pressed={day === date}
                    onClick={() => chooseDay(day === date ? "" : date)}
                    className="flex w-full items-center gap-3 rounded px-2 py-1 hover:bg-muted aria-pressed:bg-primary/10"
                  >
                    <span>{date}</span>
                    <span className="h-1.5 flex-1 rounded bg-muted">
                      <span
                        className="block h-full rounded bg-primary"
                        style={{ width: (rate ?? 0) + "%" }}
                      />
                    </span>
                    <span>
                      {bucket.total} 次 · {rate === null ? "—" : rate.toFixed(1) + "%"}
                    </span>
                  </button>
                )
              })}
            </div>
          )}
          <div className="grid grid-cols-3 gap-2 border-y py-3">
            {[
              ["成功率", closed.length ? ((100 * success) / closed.length).toFixed(1) + "%" : "—"],
              [
                "平均耗时",
                times.length ? (times.reduce((a, b) => a + b, 0) / times.length).toFixed(1) + "s" : "—",
              ],
              ["已知估价", prices.length ? formatUsdCost(prices.reduce((a, b) => a + b, 0)) : "—"],
            ].map(([label, value]) => (
              <div key={label}>
                {label}
                <strong className="mt-1 block text-sm">{value}</strong>
              </div>
            ))}
          </div>
          <p className="text-muted-foreground">
            {day || "已读取范围"} · {rows.length} 次尝试，已结束 {closed.length} 次，成功 {success} 次。
            {times.length} 次有耗时，{prices.length} 次有可计价用量。
            {report.missing ? `${report.missing} 条运行读取失败。` : ""}
            {!report.pricing && "单价加载失败。"}
          </p>
          <div className="max-h-60 overflow-y-auto">
            {rows.map(({ run, call, node, duration, cost }) => (
              <Link
                className="flex flex-wrap justify-between gap-1 border-b py-2 hover:text-primary"
                key={call.attempt_id}
                href={{
                  pathname: "/app/workflows/",
                  query: {
                    repo: run.repository_id,
                    run: run.run_id,
                    execution: call.execution_id,
                    tab: "runs",
                  },
                }}
              >
                <span>
                  {workflowName(run.workflow_id)} · {node} · {formatLocalDateTime(call.started_at)}
                </span>
                <span>
                  {stateName(call.state)}　{duration === null ? "—" : duration.toFixed(1) + "s"}　
                  {cost === null ? "—" : formatUsdCost(cost)}
                </span>
              </Link>
            ))}
          </div>
        </>
      )}
    </section>
  )
}
