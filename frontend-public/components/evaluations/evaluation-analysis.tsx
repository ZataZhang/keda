"use client"
import { useContext } from "react"
import { EvaluationPrices, evaluationCost, sumCosts } from "./evaluation-cost"
import { PerformanceSummary } from "./performance-summary"
import { useConsoleFilters } from "@/lib/console-filters"
import { runWithLimit } from "@/lib/run-with-limit"
import { useEffect, useState } from "react"
import { fetchEvaluationRunDetail } from "@/lib/api/console"
import type { EvaluationRun, EvaluationRunDetail, EvaluationSuiteEntry } from "@/lib/api/types"
import { Button } from "@/components/ui/button"

interface AnalysisProps {
  runs: EvaluationRun[]
  suites: EvaluationSuiteEntry[]
  sample: string
  preset: string
  onSelect: (id: string) => void
}

/** 只在打开分析后读取已经结束的运行。三个并发请求共享队列，筛选变化时丢弃旧响应。 */
export function EvaluationAnalysis(props: AnalysisProps) {
  const ids = props.runs
    .filter((run) => ["completed", "cancelled", "interrupted"].includes(run.status))
    .map((run) => run.run_id)
  const key = JSON.stringify(ids)
  return ids.length ? (
    <AnalysisRows key={key} {...props} selection={key} />
  ) : (
    <p className="text-sm text-muted-foreground">当前范围暂无已结束的运行</p>
  )
}

/** 以每次运行的每道题为一个重复检查组，保留缺测和中断状态。 */
function AnalysisRows({
  selection,
  suites,
  preset,
  sample,
  onSelect,
}: AnalysisProps & { selection: string }) {
  const [loaded, finish] = useState<{ details: EvaluationRunDetail[]; errors: number } | null>(null)
  const { read, update } = useConsoleFilters()
  const prices = useContext(EvaluationPrices)
  const paired = read("paired") === "1"
  useEffect(() => {
    let active = true,
      errors = 0
    const queue: string[] = JSON.parse(selection)
    const details: EvaluationRunDetail[] = []
    void runWithLimit(queue, 3, async (id) => {
      if (!active) return
      try {
        details.push(await fetchEvaluationRunDetail(id))
      } catch {
        errors++
      }
    }).then(() => {
      if (active) finish({ details, errors })
    })
    return () => {
      active = false
    }
  }, [selection])
  if (!loaded) return <p role="status">正在读取候选结果…</p>
  const rows = loaded.details
    .flatMap((detail) => {
      const { run, results } = detail
      const suite = suites.find((s) => s.suite_id === run.suite_id)
      return run.case_ids.flatMap((id) => {
        if (
          (sample && id !== sample) ||
          !suite?.cases?.some((question) => question.case_id === id && question.split !== "holdout")
        )
          return []
        return run.execution_preset_snapshots.flatMap((snapshot) => {
          const name = snapshot.preset_name
          if (preset && preset !== name) return []
          const identity = JSON.stringify([name, snapshot.model, snapshot.reasoning_effort])
          const timeout = snapshot.agent_timeout_seconds
          const attempts = results.filter((row) => row.case_id === id && row.execution_preset_id === name)
          const trees = new Set(
            attempts.map((row) => row.base_tree_hash || run.case_bases?.[id]?.tree || run.base_tree_hash)
          )
          const tree = trees.size === 1 ? [...trees][0] : ""
          const key = JSON.stringify([
            run.suite_id,
            run.suite_version,
            run.suite_hash,
            id,
            tree,
            run.check_timeout_seconds,
            timeout,
            !tree || !run.suite_hash || !timeout ? run.run_id : null,
          ])
          const checked = attempts.filter((row) => row.check_status !== "not_run")
          const passed = checked.filter((row) => row.check_status === "passed").length
          const seconds = attempts
            .map((row) => row.duration_seconds)
            .filter((v): v is number => typeof v === "number")
          const tokens = attempts
            .map((row) => row.usage_summary?.output_tokens)
            .filter((v): v is number => typeof v === "number")
          const total = seconds.reduce((a, b) => a + b, 0)
          const complete = run.status === "completed" && checked.length === run.repeats
          return [
            {
              key,
              cohort: JSON.stringify([
                run.suite_id,
                run.suite_version,
                run.suite_hash,
                run.check_timeout_seconds,
                timeout,
                timeout ? null : run.run_id,
              ]),
              identity,
              timeout,
              effort: snapshot.reasoning_effort,
              id,
              run,
              name,
              tree,
              model: snapshot.model,
              passed,
              cost:
                complete && attempts.length === run.repeats && snapshot.kind !== "calibration"
                  ? sumCosts(attempts.map((entry) => evaluationCost(detail, entry, prices)))
                  : null,
              seconds,
              tokens,
              checked: checked.length,
              complete,
              mean: seconds.length ? (total / seconds.length).toFixed(1) : "—",
              perPass:
                complete && passed && seconds.length === run.repeats ? (total / passed).toFixed(1) : "—",
              output: tokens.length ? Math.round(tokens.reduce((a, b) => a + b, 0) / tokens.length) : "—",
            },
          ]
        })
      })
    })
    .sort((a, b) => a.key.localeCompare(b.key) || b.run.created_at.localeCompare(a.run.created_at))
  const presets = new Map<string, Set<string>>()
  const coverage = new Map<string, Set<string>>()
  for (const row of rows) {
    presets.set(row.cohort, (presets.get(row.cohort) ?? new Set<string>()).add(row.identity))
    if (row.checked) coverage.set(row.key, (coverage.get(row.key) ?? new Set<string>()).add(row.identity))
  }
  const visible = rows.filter((row) => {
    const count = presets.get(row.cohort)?.size ?? 0
    return !paired || (count > 1 && coverage.get(row.key)?.size === count)
  })
  return (
    <section aria-label="表现分析" className="space-y-3 rounded-lg border p-4 text-sm">
      <div className="flex flex-wrap justify-between gap-2">
        <strong>表现分析 · {visible.length} 组</strong>
        <label>
          <input
            type="checkbox"
            checked={paired}
            onChange={() => update({ paired: paired ? "" : "1" }, true)}
          />{" "}
          仅看所有预设共同检查的题
        </label>
      </div>
      <p className="text-xs text-muted-foreground">
        按题库快照、题号、基线、执行与检查时限分组。旧记录缺少执行时限时只在同次运行内配对。均值仅含已记录值，每次通过耗时含失败耗时，未完整检查或无通过时留空。
      </p>
      {loaded.errors > 0 && <p role="alert">{loaded.errors} 条运行读取失败，以下仅展示已读取结果。</p>}
      <PerformanceSummary groups={visible} />
      {!visible.length ? (
        <p>当前范围没有符合条件的公开题结果</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs whitespace-nowrap tabular-nums">
            <thead>
              <tr>
                {[
                  "预设 / 模型",
                  "通过 / 已检查",
                  "全部通过",
                  "平均秒数",
                  "秒 / 通过",
                  "平均输出 Token",
                  "运行",
                ].map((label) => (
                  <th className="p-2" key={label}>
                    {label}
                  </th>
                ))}
              </tr>
            </thead>
            {visible.map((row, index) => (
              <tbody key={JSON.stringify([row.run.run_id, row.id, row.name])}>
                {visible[index - 1]?.key !== row.key && (
                  <tr className="bg-muted">
                    <th colSpan={7} className="p-2 text-left">
                      {row.run.suite_id} v{row.run.suite_version} · {row.id} ·{" "}
                      {row.tree.slice(0, 8) || "基线未知"} · {row.run.check_timeout_seconds}s ·{" "}
                      {row.run.suite_hash.slice(0, 8)}
                    </th>
                  </tr>
                )}
                <tr className="border-b">
                  <td className="p-2">
                    {row.name} {row.model}
                  </td>
                  <td className="p-2">{row.checked ? row.passed + " / " + row.checked : "—"}</td>
                  <td className="p-2">
                    {row.complete ? (row.passed === row.run.repeats ? "是" : "否") : "未完成"}
                  </td>
                  <td className="p-2">{row.mean}</td>
                  <td className="p-2">{row.perPass}</td>
                  <td className="p-2">{row.output}</td>
                  <td>
                    <Button variant="link" size="sm" onClick={() => onSelect(row.run.run_id)}>
                      {row.run.run_id}
                    </Button>
                  </td>
                </tr>
              </tbody>
            ))}
          </table>
        </div>
      )}
    </section>
  )
}
