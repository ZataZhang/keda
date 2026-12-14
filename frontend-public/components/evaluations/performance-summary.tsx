"use client"
import { sumCosts, usd } from "./evaluation-cost"
import { useConsoleFilters } from "@/lib/console-filters"
import { formatLocalDateTime } from "@/lib/utils"
import { NativeSelect } from "@/components/ui/native-select"
import { Button } from "@/components/ui/button"
import type { EvaluationRun } from "@/lib/api/types"

interface Group {
  run: EvaluationRun
  name: string
  id: string
  key: string
  tree: string
  model?: string | null
  effort?: string | null
  timeout?: number
  checked: number
  passed: number
  complete: boolean
  cost: number | null
  seconds: number[]
  tokens: number[]
}

/** 平均值只统计实报项。每次全通过包含失败开销，缺少任一轮耗时或发生中断时不推算。 */
function totals(groups: Group[]) {
  const seconds = groups.flatMap((g) => g.seconds)
  const tokens = groups.flatMap((g) => g.tokens)
  const all = groups.filter((g) => g.complete && g.passed === g.run.repeats).length
  const time = seconds.reduce((a, b) => a + b, 0)
  const known = groups.every((g) => g.complete && g.seconds.length === g.run.repeats)
  const cost = sumCosts(groups.map((g) => g.cost))
  const passed = groups.reduce((sum, g) => sum + g.passed, 0)
  const checked = groups.reduce((sum, g) => sum + g.checked, 0)
  return {
    cost,
    perPass: cost !== null && passed ? cost / passed : null,
    passRate: checked ? passed / checked : null,
    all,
    seconds: seconds.length ? time / seconds.length : null,
    tokens: tokens.length ? tokens.reduce((a, b) => a + b, 0) / tokens.length : null,
    perFull: known && all ? time / all : null,
  }
}

/** 以同题快照组织对比，按日回看实际样本，不把不同样本集的结果连成趋势。 */
export function PerformanceSummary({ groups }: { groups: Group[] }) {
  const { read, update } = useConsoleFilters()
  const metric = read("metric") === "cost" ? "cost" : read("metric") === "tokens" ? "tokens" : "seconds"
  const daily = read("period") === "day"
  const buckets = new Map<string, Group[]>(),
    cohorts = new Map<string, Group[]>()
  for (const group of groups) {
    const day = formatLocalDateTime(group.run.created_at).slice(0, 10)
    const title = [
      daily ? day : "",
      group.name,
      group.model,
      group.effort,
      group.timeout ? group.timeout + "s" : "时限未记录",
      group.run.judge_preset_snapshots.length ? "已配评审" : "无评审",
    ]
      .filter(Boolean)
      .join(" · ")
    const bucket = buckets.get(title) ?? []
    bucket.push(group)
    buckets.set(title, bucket)
    const cohort = cohorts.get(group.key) ?? []
    cohort.push(group)
    cohorts.set(group.key, cohort)
  }
  const choices = [...cohorts.values()].filter((rows) => rows.length > 1)
  const value = (row: Group) => JSON.stringify([row.run.run_id, row.id, row.name])
  const selected = choices.find((rows) => value(rows[0]) === read("compare")) ?? choices[0]
  const max = Math.max(
    Number.EPSILON,
    ...(selected ?? []).map((row) => (row.complete ? (totals([row])[metric] ?? 0) : 0))
  )
  if (!groups.length) return null
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <strong className="mr-auto">预设汇总</strong>
        <NativeSelect
          aria-label="预设排名"
          value={read("rank") || "cost"}
          onChange={(event) => update({ rank: event.target.value })}
        >
          <option value="cost">每次通过成本最低</option>
          <option value="rate">通过率最高</option>
          <option value="time">平均耗时最短</option>
        </NativeSelect>
        {["全部日期", "按日回看"].map((label, index) => (
          <Button
            key={label}
            size="sm"
            variant={daily === !!index ? "secondary" : "ghost"}
            aria-pressed={daily === !!index}
            onClick={() => update({ period: index ? "day" : "" }, true)}
          >
            {label}
          </Button>
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs whitespace-nowrap tabular-nums">
          <thead>
            <tr>
              {[
                "预设 / 模型",
                "全通过 / 尝试组",
                "平均秒数",
                "平均输出 Token",
                "秒 / 全通过",
                "检查通过率",
                "候选总费用",
                "每次通过成本",
              ].map((label) => (
                <th className="p-2" key={label}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...buckets]
              .sort(([a, left], [b, right]) => {
                if (daily && a.slice(0, 10) !== b.slice(0, 10)) return b.localeCompare(a)
                const rank = (rows: Group[]) => {
                  const summary = totals(rows)
                  if (read("rank") === "rate") return -(summary.passRate ?? -1)
                  return (read("rank") === "time" ? summary.seconds : summary.perPass) ?? Infinity
                }
                return rank(left) - rank(right) || a.localeCompare(b)
              })
              .map(([title, rows]) => {
                const summary = totals(rows)
                return (
                  <tr className="border-t" key={title}>
                    <td className="p-2">
                      <button
                        className="text-primary hover:underline"
                        onClick={() =>
                          update(
                            {
                              preset: rows[0].name,
                              date: daily
                                ? formatLocalDateTime(rows[0].run.created_at).slice(0, 10)
                                : read("date"),
                              analysis: "",
                              run: rows[0].run.run_id,
                            },
                            true
                          )
                        }
                      >
                        {title}
                      </button>
                    </td>
                    <td className="p-2">
                      {summary.all} / {rows.length}
                    </td>
                    <td className="p-2">{summary.seconds?.toFixed(1) ?? "—"}</td>
                    <td className="p-2">{summary.tokens?.toFixed(0) ?? "—"}</td>
                    <td className="p-2">{summary.perFull?.toFixed(1) ?? "—"}</td>
                    <td className="p-2">
                      {summary.passRate === null ? "—" : (100 * summary.passRate).toFixed(1) + "%"}
                    </td>
                    <td className="p-2">{usd(summary.cost)}</td>
                    <td className="p-2 font-medium">{usd(summary.perPass)}</td>
                  </tr>
                )
              })}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">
        每组对应一次运行中的一道题和一个预设。中止计入尝试，缺失值不参与均值。各日样本可能不同。费用仅含候选，优先使用创建时单价，缺失时用当前价。通过率以已检查次数为分母，建议开启共同检查后比较。
      </p>
      {selected && (
        <section aria-label="同题图形对比" className="space-y-2 border-y py-3">
          <div className="flex flex-wrap items-center gap-2">
            <strong>同题对比</strong>
            <NativeSelect
              aria-label="同题快照"
              className="max-w-full min-w-0 flex-1"
              value={value(selected[0])}
              onChange={(e) => update({ compare: e.target.value }, true)}
            >
              {choices.map(([row]) => (
                <option key={row.key} value={value(row)}>
                  {row.run.suite_id} v{row.run.suite_version} · {row.id} · {row.tree.slice(0, 8)}
                </option>
              ))}
            </NativeSelect>
            {["平均耗时", "输出 Token", "候选费用"].map((label, index) => (
              <Button
                key={label}
                size="sm"
                variant={metric === ["seconds", "tokens", "cost"][index] ? "secondary" : "ghost"}
                onClick={() => update({ metric: ["seconds", "tokens", "cost"][index] })}
              >
                {label}
              </Button>
            ))}
          </div>
          {selected.map((row) => {
            const amount = row.complete ? totals([row])[metric] : null
            return (
              <div
                className="grid grid-cols-[minmax(0,2fr)_3fr_5rem] items-center gap-3 text-xs"
                key={value(row)}
              >
                <div className="truncate" title={row.run.run_id}>
                  {row.name} · {row.run.run_id}
                </div>
                <div className="h-2 rounded bg-muted">
                  {amount !== null && (
                    <div className="h-2 rounded bg-primary" style={{ width: (amount / max) * 100 + "%" }} />
                  )}
                </div>
                <div className="text-right tabular-nums">
                  {amount === null
                    ? "—"
                    : metric === "cost"
                      ? usd(amount)
                      : metric === "tokens"
                        ? amount.toFixed(0)
                        : amount.toFixed(1) + " s"}
                </div>
              </div>
            )
          })}
        </section>
      )}
    </div>
  )
}
