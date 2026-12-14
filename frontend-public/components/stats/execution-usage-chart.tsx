"use client"

import { useMemo } from "react"
import { Button } from "@/components/ui/button"
import { formatTokenCount } from "@/components/backlog/prd-lifecycle-format"
import { estimateModelUsageCost, formatUsdCost } from "@/lib/model-pricing"
import { formatLocalDateTime } from "@/lib/utils"
import type { IssueCostStatsIssue, IssueModelUsage, ModelTokenPricing } from "@/lib/api/types"

/** 账本和趋势图使用一致的模型报价。 */
export function estimateLedgerUsage(usage: IssueModelUsage[], prices: ModelTokenPricing[]) {
  return estimateModelUsageCost(
    Object.fromEntries(usage.map((model) => [model.model_id, model.totals])),
    prices
  )
}

type Bucket = { value: number; known: boolean; partial: boolean; count: number }
const colors = ["bg-primary", "bg-teal-500", "bg-sky-500", "bg-amber-500", "bg-rose-500"]
const empty = (): Bucket => ({ value: 0, known: false, partial: false, count: 0 })

/** 按本地执行日期与执行器分组，保留计价缺口。 */
export function ExecutionUsageChart({
  issues,
  prices,
  selection,
  change,
}: {
  issues: IssueCostStatsIssue[]
  prices: ModelTokenPricing[]
  selection: { day: string; agent: string; tokens: boolean }
  change: (patch: Record<string, string>) => void
}) {
  const { tokens, day, agent } = selection
  const { days, agents } = useMemo(() => {
    const days = new Map<string, Map<string, Bucket>>(),
      agents = new Map<string, Bucket>()
    for (const issue of issues)
      for (const run of issue.executions) {
        const date = formatLocalDateTime(run.started_at).slice(0, 10),
          name = run.agent || "未知"
        const estimate = estimateLedgerUsage(run.model_usage, prices)
        const known = estimate.usageCount > 0 && (tokens || estimate.pricedTokenCount > 0)
        const daily = days.get(date) ?? new Map<string, Bucket>()
        days.set(date, daily)
        for (const group of [daily, agents]) {
          const bucket = group.get(name) ?? empty()
          if (known) {
            bucket.value += tokens ? estimate.tokenCount : estimate.costUsd
            bucket.count++
          }
          bucket.known ||= known
          bucket.partial ||=
            !known ||
            issue.truncated ||
            run.missing_usage_count > 0 ||
            (!tokens && estimate.unpricedModelIds.length > 0)
          group.set(name, bucket)
        }
      }
    const dates = [...days.keys()].sort()
    const calendar = dates.flatMap((date, i) => {
      const gap = (Date.parse(dates[i + 1]) - Date.parse(date)) / 86400000
      return [
        date,
        ...Array.from({ length: gap > 1 && gap <= 366 ? gap - 1 : 0 }, (_, n) =>
          new Date(Date.parse(date) + (n + 1) * 86400000).toISOString().slice(0, 10)
        ),
      ]
    })
    return {
      days: calendar.map((date) => {
        const entries = days.get(date) ?? new Map<string, Bucket>()
        const bucket = empty()
        for (const part of entries.values()) {
          bucket.value += part.value
          bucket.known ||= part.known
          bucket.partial ||= part.partial
        }
        return { date, entries, ...bucket }
      }),
      agents: [...agents].sort((a, b) => b[1].value - a[1].value),
    }
  }, [issues, prices, tokens])
  if (!days.length) return null
  const peak = days.filter((d) => d.known).sort((a, b) => b.value - a.value)[0]
  const total = agents.reduce((sum, [, bucket]) => sum + bucket.value, 0)
  const format = tokens ? formatTokenCount : formatUsdCost
  const label = (bucket: Bucket) =>
    bucket.known ? format(bucket.value) + (bucket.partial ? "*" : "") : "—"
  const select = (date: string) => change({ day: date === day ? "" : date, agent: "" })
  return (
    <section className="space-y-4 border-y py-4 text-xs tabular-nums" aria-label="执行用量">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="text-sm">每日用量</strong>
        <span className="mr-auto text-muted-foreground">已知合计 {peak ? format(total) : "—"}</span>
        {peak && (
          <Button variant="ghost" size="sm" onClick={() => select(peak.date)}>
            峰值 · {peak.date.slice(5)}
          </Button>
        )}
        {["估算成本", "Token"].map((name, index) => (
          <Button
            key={name}
            size="sm"
            aria-pressed={tokens === !!index}
            variant={tokens === !!index ? "secondary" : "ghost"}
            onClick={() => change({ unit: index ? "tokens" : "" })}
          >
            {name}
          </Button>
        ))}
      </div>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(245px,1fr)]">
        <div className="flex gap-1 overflow-x-auto pb-1">
          {days.map((d) => (
            <button
              key={d.date}
              disabled={!d.entries.size}
              title={[d.date, ...[...d.entries].map(([name, b]) => name + " " + label(b))].join("\n")}
              aria-label={d.date + " " + label(d)}
              aria-pressed={day === d.date}
              onClick={() => select(d.date)}
              className="flex min-w-20 flex-1 flex-col items-center gap-1 rounded py-1 hover:bg-muted aria-pressed:bg-primary/10"
            >
              <span>{label(d)}</span>
              <span className="flex h-28 w-full flex-col-reverse items-center border-b">
                {agents.map(([name], index) => {
                  const part = d.entries.get(name)
                  return part?.value && peak ? (
                    <span
                      key={name}
                      className={
                        "w-7 " +
                        colors[index % colors.length] +
                        ((agent && agent !== name) || (day && day !== d.date) ? " opacity-30" : "")
                      }
                      style={{ height: (part.value / peak.value) * 100 + "%" }}
                    />
                  ) : null
                })}
              </span>
              <span>{d.date.slice(5)}</span>
            </button>
          ))}
        </div>
        <div className="max-h-48 space-y-1 overflow-auto">
          <strong>执行器占比</strong>
          {agents.map(([name, bucket], index) => (
            <button
              key={name}
              aria-pressed={agent === name}
              className="block w-full rounded px-2 py-2 text-left hover:bg-muted aria-pressed:bg-primary/10"
              onClick={() => change({ agent: agent === name ? "" : name, day: "" })}
            >
              <span className="flex items-center gap-2">
                <span className={"size-2 rounded-full " + colors[index % colors.length]} />
                <span className="mr-auto truncate">{name}</span>
                {label(bucket)}
                <b>{bucket.known && total ? ((100 * bucket.value) / total).toFixed(1) + "%" : "—"}</b>
              </span>
              <span className="mt-1 block text-muted-foreground">
                {bucket.count} 次有记录 · 均值 {bucket.count ? format(bucket.value / bucket.count) : "—"}
              </span>
            </button>
          ))}
        </div>
      </div>
      <p className="text-muted-foreground">
        按本地开始日期汇总。点击日期或执行器筛选下方明细。— 表示暂无记录，* 表示数据不完整。
      </p>
    </section>
  )
}
