"use client"
import { useEffect, useState, useRef } from "react"
import { NodeCalls } from "./node-calls"
import { linkedInvocations, LinkedInvocations, legacyInvocation } from "./linked-invocations"
import { describeCall } from "@/lib/invocation-summary"
import Link from "next/link"
import { fetchWorkflowRunDetail, fetchWorkflowRuns } from "@/lib/api/workflows"
import { fetchModelPricingSettings } from "@/lib/api/console"
import { runWithLimit } from "@/lib/run-with-limit"
import { formatLocalDateTime } from "@/lib/utils"
import { estimateModelUsageCost, formatUsdCost } from "@/lib/model-pricing"
import type { WorkflowRunDetail, ModelTokenPricing, TokenUsageTotals } from "@/lib/api/types"
import { stateName, workflowName } from "./workflow-data"
import { Button } from "@/components/ui/button"

/** 只按运行时定义归属节点。重试分开计数，优先汇总实际调用费用，旧记录回退到成功尝试的产出用量。 */
function usageRows(detail: WorkflowRunDetail, prices: ModelTokenPricing[]) {
  const { run, executions, attempts } = detail
  const nodeIds = new Map(run.frozen_definition.nodes.map((node) => [node.id, node.capability]))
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
        const actual = linkedInvocations(detail, call)
        const measured = actual.filter((row) => row.token_usage)
        const fees = measured.flatMap((row) => describeCall(row, prices).cost ?? [])
        const config = call.effective_agent_config
        const model = (call === last && usage?.reported_model) || config?.model
        const tokens = call === last ? usage?.totals?.total_tokens : undefined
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
          capability: nodeIds.get(execution.node_id)!,
          actual,
          tokens: measured.length
            ? measured.reduce((sum, row) => sum + row.token_usage!.total_tokens, 0)
            : tokens,
          configLabel: [
            config?.agent,
            typeof model === "string" &&
              model &&
              (call === last && usage?.reported_model ? "上报模型 " : "配置模型 ") + model,
            config?.reasoning_effort && "思考 " + config.reasoning_effort,
          ]
            .filter((v) => typeof v === "string" && v)
            .join(" · "),
          duration: Number.isFinite(duration) && duration >= 0 ? duration : null,
          cost: measured.length
            ? fees.length
              ? fees.reduce((a, b) => a + b, 0)
              : null
            : estimate?.pricedTokenCount
              ? estimate.costUsd
              : null,
        }
      })
    })
}

/** 打开统计后按当前仓库读取近期轨迹，未闭合与结果未知的尝试不进入成功率。 */
export function useWorkflowReport(repo?: string) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState("")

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
          rows.push(...usageRows(detail, prices))
        } catch {
          missing++
        }
      })
      if (!active.current) return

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
  const initialLoad = useRef(load)
  useEffect(() => {
    void initialLoad.current(false)
  }, [])
  return { report, pending, error, load }
}

/** 展示当前节点的尝试和可追溯用量。 */
export function CapabilityUsage({ capability, repo }: { capability: string; repo?: string }) {
  const { report, pending, error, load } = useWorkflowReport(repo)
  const [day, chooseDay] = useState("")
  const all = report?.rows.filter((row) => row.capability === capability) ?? []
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
  const tokens = rows.flatMap((row) => (typeof row.tokens === "number" ? [row.tokens] : []))
  const prices = rows.flatMap((row) => (row.cost === null ? [] : [row.cost]))
  return (
    <section className="space-y-2 px-4 text-xs">
      <NodeCalls capability={capability} repo={repo ?? ""} />
      <h3 className="pt-4 text-sm font-semibold">工作流尝试</h3>
      <Button
        size="sm"
        variant="outline"
        disabled={pending}
        onClick={() => {
          chooseDay("")
          void load(false)
        }}
      >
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
          <div className="grid grid-cols-2 gap-2 border-y py-3 sm:grid-cols-4">
            {[
              ["成功率", closed.length ? ((100 * success) / closed.length).toFixed(1) + "%" : "—"],
              [
                "平均耗时",
                times.length ? (times.reduce((a, b) => a + b, 0) / times.length).toFixed(1) + "s" : "—",
              ],
              [
                "已知 Token",
                tokens.length ? tokens.reduce((sum, t) => sum + t, 0).toLocaleString("en-US") : "—",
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
          {!rows.length && <p>已读取的运行中暂无该能力的尝试记录。</p>}
          <div className="divide-y [overflow-wrap:anywhere]">
            {rows.map(({ run, call, node, duration, cost, tokens, configLabel, actual }) => (
              <div className="space-y-1.5 py-3" key={run.run_id + "/" + call.attempt_id}>
                <Link
                  className="flex flex-wrap justify-between gap-1 font-medium hover:text-primary"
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
                    <span className="text-primary">回放 ↗ </span>
                    {workflowName(run.workflow_id)} · {node} · 尝试 {call.attempt_index} ·{" "}
                    {formatLocalDateTime(call.started_at)}
                  </span>
                  <span>
                    {stateName(call.state)}　{duration === null ? "—" : duration.toFixed(1) + "s"}　
                    {cost === null ? "—" : formatUsdCost(cost)}
                  </span>
                </Link>
                <p className="text-muted-foreground">
                  {run.repository_id} · {configLabel && configLabel + " · "}
                  {tokens == null ? "Token 未记录" : tokens.toLocaleString("en-US") + " Token"}
                </p>
                <LinkedInvocations calls={actual} />
                <div className="flex flex-wrap gap-3 text-primary">
                  {run.issue_number != null && (
                    <Link
                      href={{
                        pathname: "/app/dashboard/",
                        query: {
                          task: run.repository_id + "#" + run.issue_number,
                          panel: "timeline",
                          invocation: legacyInvocation(call.invocation_id),
                        },
                      }}
                    >
                      #{run.issue_number} ·{" "}
                      {legacyInvocation(call.invocation_id) ? "查看本次调用" : "执行时间线"}
                    </Link>
                  )}
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </section>
  )
}
