"use client"

import { benchmarkCost, type BenchmarkCall } from "./ablation-cost"
import { getExperiment, listExperiments } from "@/lib/api/console"
import { EvaluationPrices } from "./evaluation-cost"
import { useContext, useRef } from "react"
import type { ModelTokenPricing } from "@/lib/api/types"
import { formatUsdCost } from "@/lib/model-pricing"
import { Input } from "@/components/ui/input"
import { useEffect, useState } from "react"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"

import { formatLocalDateTime } from "@/lib/utils"
import baselines from "./ablation-baselines.json"

const arms = ["native", "keda-no-review", "keda-review"]
const labels = ["原生", "关闭审查", "开启审查"]
const metrics = {
  seconds: "执行耗时",
  tokens: "输出 Token",
  total: "总费用",
  perPass: "每次通过成本",
} as const
type Metric = keyof typeof metrics
type Cell = {
  score: string
  seconds: number | null
  tokens: number | null
  calls?: BenchmarkCall[]
  passed?: number
}
type Measurement = {
  date: string
  suite: string
  version: string
  caseId: string
  preset: string
  alternate?: string
  frozen?: ModelTokenPricing[]
  cells: Cell[]
}
const archive: Measurement[] = baselines.map((row) => ({
  ...row,
  cells: row.scores.map((value) => {
    const [score, seconds, tokens] = value.replaceAll(",", "").split(" · ")
    return {
      score,
      seconds: seconds ? parseFloat(seconds) : null,
      tokens: tokens ? Number(tokens) : null,
    }
  }),
}))
type Result = {
  arm: string
  case: string
  repeat: number
  score?: { accepted: boolean; valid: boolean }
  execution?: { seconds?: number; agent_calls?: BenchmarkCall[] }
  harness_error?: string
}

/** 每次调用优先用汇总用量，不重复累计逐轮用量。 */
function outputTokens(calls: BenchmarkCall[] = []) {
  if (!calls.length) return null
  let total = 0
  for (const call of calls) {
    const samples = call.usage ? [call.usage] : call.turn_usages
    if (!samples?.length) return null
    for (const sample of samples) {
      if (
        typeof sample.output_tokens !== "number" ||
        !Number.isSafeInteger(sample.output_tokens) ||
        sample.output_tokens < 0
      )
        return null
      total += sample.output_tokens
    }
  }
  return total
}

/** 对齐同一实验目录的冻结计划和实际结果，只使用三种指定实验组。 */
async function readReport(files: File[]): Promise<Measurement[]> {
  const manifest = files.find((file) => file.name === "manifest.json")
  const summary = files.find((file) => file.name === "summary.json")
  if (!manifest || !summary || files.length !== 2)
    throw Error("请选择同一次实验的 manifest.json 和 summary.json。")
  return measurements(JSON.parse(await manifest.text()), JSON.parse(await summary.text()).records)
}

interface ExperimentPlan {
  schedule: Result[]
  arms: string[]
  suite_id: string
  suite_version: string
  created_at: string
  implementation_model?: { preset_name?: string; model?: string }
  alternate_review_model?: { preset_name?: string; model?: string }
}

/** 文件和本机实验共用计划校验及分组逻辑。 */
function measurements(plan: ExperimentPlan, records: Result[], frozen?: ModelTokenPricing[]): Measurement[] {
  const report = { records }
  if (
    !Array.isArray(plan.schedule) ||
    !Array.isArray(report.records) ||
    !arms.every((arm) => plan.arms?.includes(arm)) ||
    ![plan.suite_id, plan.suite_version, plan.created_at].every((value) => typeof value === "string" && value)
  )
    throw Error("无法识别对照实验计划。")
  const key = (cell: Result) => JSON.stringify([cell.case, cell.arm, cell.repeat])
  const planned = new Set(plan.schedule.map(key))
  const results = new Map<string, Result>()
  for (const record of report.records) {
    if (!planned.has(key(record)) || results.has(key(record))) throw Error("结果与计划不匹配或包含重复记录。")
    results.set(key(record), record)
  }
  const cases = new Set<string>(plan.schedule.map((cell: Result) => cell.case))
  const preset = plan.implementation_model?.preset_name || plan.implementation_model?.model || "未记录预设"
  if (!cases.size || typeof preset !== "string" || planned.size !== plan.schedule.length)
    throw Error("实验计划为空或格式异常。")
  return Array.from(cases, (caseId) => {
    if (typeof caseId !== "string") throw Error("题号无效。")
    const alternate = plan.arms.includes("keda-review-alternate")
      ? plan.alternate_review_model?.preset_name || plan.alternate_review_model?.model || "备用"
      : undefined
    const cells = (alternate ? [...arms, "keda-review-alternate"] : arms).map((arm) => {
      const rows: (Result | undefined)[] = plan.schedule
        .filter((cell: Result) => cell.arm === arm && cell.case === caseId)
        .map((cell: Result) => results.get(key(cell)))
      const valid = rows.filter((row) => row?.score?.valid && !row.harness_error)
      const complete = valid.length === rows.length && !!rows.length
      const mean = (values: (number | null | undefined)[]) =>
        complete && values.every((v) => typeof v === "number" && Number.isFinite(v) && v >= 0)
          ? values.reduce<number>((sum, v) => sum + (v ?? 0), 0) / values.length
          : null
      const passed = valid.filter((row) => row?.score?.accepted).length
      const calls = rows.map((row) => row?.execution?.agent_calls ?? [])
      return {
        calls: complete && calls.every((group) => group.length > 0) ? calls.flat() : undefined,
        passed,
        score: passed + "/" + rows.length + (complete ? "" : " · 未完成"),
        seconds: mean(rows.map((row) => row?.execution?.seconds)),
        tokens: mean(rows.map((row) => outputTokens(row?.execution?.agent_calls))),
      }
    })
    return {
      date: formatLocalDateTime(plan.created_at).slice(0, 10),
      suite: plan.suite_id,
      version: "v" + plan.suite_version,
      caseId,
      preset,
      alternate,
      frozen,
      cells,
    }
  })
}

/** 隔离展示独立实验和普通模型评测，用户选择的报告仅在当前页面解析。 */
export function AblationReport({ active }: { active: boolean }) {
  const [imported, setImported] = useState<Measurement[]>([])
  const [error, warn] = useState("")
  const [metric, choose] = useState<Metric>("seconds")
  const prices = useContext(EvaluationPrices)
  const [catalog, setCatalog] = useState<Awaited<ReturnType<typeof listExperiments>>["experiments"]>([])
  const [selected, select] = useState("")
  const [local, setLocal] = useState<Measurement[]>([])
  const [catalogError, setCatalogError] = useState(false)
  const request = useRef(0)
  useEffect(() => {
    if (!active) return
    let disposed = false
    const refresh = () =>
      listExperiments()
        .then((response) => {
          if (disposed) return
          setCatalog(response.experiments ?? [])
          setCatalogError(false)
        })
        .catch(() => {
          if (!disposed) setCatalogError(true)
        })
    void refresh()
    const timer = setInterval(refresh, 30000)
    return () => {
      disposed = true
      clearInterval(timer)
    }
  }, [active])
  const [rate, setRate] = useState("")
  const pricing = metric === "total" || metric === "perPass"
  const [filter, setFilter] = useState("")
  const source = selected === "file" ? imported : selected ? local : archive
  const alternate = source[0]?.alternate
  const columns = alternate ? [...labels, "替代审查 · " + alternate] : labels
  const selectReport = async (id: string) => {
    const ticket = ++request.current
    select(id)
    setLocal([])
    setFilter("")
    warn("")
    if (!id || id === "file") return
    try {
      const { plan, records } = await getExperiment(id)
      if (ticket === request.current)
        setLocal(
          measurements(
            plan as unknown as ExperimentPlan,
            records as Result[],
            plan.prices as ModelTokenPricing[]
          )
        )
    } catch {
      if (ticket === request.current) warn("本机实验读取失败，请重新选择。")
    }
  }
  const topic = (row: Measurement) => [row.suite, row.version, row.caseId].join(" · ")
  const visible = source.filter((row) => !filter || topic(row) === filter)
  if (!active) return null
  const rows = visible.map((row) => ({
    ...row,
    cells: row.cells.map((cell) => {
      const cost =
        pricing && cell.calls ? benchmarkCost(cell.calls, [...prices, ...(row.frozen ?? [])]) : null
      const perPass = cost && cell.passed ? cost.total / cell.passed : null
      const value = metric === "total" ? (cost?.total ?? null) : metric === "perPass" ? perPass : cell[metric]
      return { ...cell, cost, value }
    }),
  }))
  const peak = Math.max(0, ...rows.flatMap((row) => row.cells.map((cell) => cell.value ?? 0)))
  const outputRate = rate.trim() && Number.isFinite(Number(rate)) && Number(rate) >= 0 ? Number(rate) : null
  return (
    <section aria-label="对照实验" className="space-y-3 rounded-lg border bg-card p-4 text-sm">
      <header className="flex flex-wrap items-center gap-2">
        <strong className="mr-auto">对照实验 · {columns.length} 组</strong>
        <NativeSelect
          aria-label="实验来源"
          className="max-w-full"
          value={selected}
          onChange={(event) => void selectReport(event.target.value)}
        >
          <option value="">仓库基线</option>
          {!!imported.length && <option value="file">手动导入</option>}
          {catalog.map((entry) => (
            <option key={entry.experiment_id} value={entry.experiment_id}>
              {formatLocalDateTime(entry.created_at)} · {entry.suite_id} · {entry.preset}
            </option>
          ))}
        </NativeSelect>
        {catalogError && <span className="text-xs text-muted-foreground">本机实验目录暂不可用</span>}
        <label className="cursor-pointer text-primary focus-within:ring-2 hover:underline">
          导入本机报告
          <input
            type="file"
            className="sr-only"
            accept=".json"
            multiple
            onChange={async (event) => {
              const files = Array.from(event.target.files ?? [])
              event.target.value = ""
              try {
                setImported(await readReport(files))
                void selectReport("file")
                setFilter("")
                warn("")
              } catch (reason) {
                warn(
                  reason instanceof SyntaxError
                    ? "文件不是有效 JSON。"
                    : reason instanceof Error
                      ? reason.message
                      : "无法读取文件。"
                )
              }
            }}
          />
        </label>
        {selected === "file" && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              void selectReport("")
              setImported([])
              setFilter("")
              warn("")
            }}
          >
            返回基线
          </Button>
        )}
      </header>
      <p className="text-xs text-muted-foreground">
        {selected && selected !== "file"
          ? "本机实验 · 优先使用冻结价格"
          : selected
            ? "本机导入 · 仅在当前页面保留"
            : "仓库实测基线 · docs/dev/evaluation-ablation.md"}{" "}
        · 通过数 / 计划数，耗时和输出 Token 按次取平均。缺测不填零。可同时选择同一目录的 manifest.json 和
        summary.json，不上传文件。
      </p>
      {error && <p role="alert">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <NativeSelect
          className="max-w-full"
          aria-label="对照题目"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        >
          <option value="">全部对照题目</option>
          {[...new Set(source.map(topic))].map((title) => (
            <option key={title}>{title}</option>
          ))}
        </NativeSelect>
        {(Object.keys(metrics) as Metric[]).map((key) => (
          <Button
            key={key}
            variant={metric === key ? "secondary" : "ghost"}
            aria-pressed={metric === key}
            size="sm"
            onClick={() => choose(key)}
          >
            {metrics[key]}
          </Button>
        ))}
      </div>
      {pricing && (
        <div className="rounded-md bg-muted/50 px-3 py-2 text-xs leading-5 text-muted-foreground">
          {metric === "perPass"
            ? "每次通过成本 = 本组总费用 ÷ 通过次数，含失败尝试。零通过时不计算。"
            : "总费用含所有重复尝试、审查与恢复调用。"}
          {selected ? (
            <>
              优先使用报告中的美元金额，缺失时按本机当前单价估算。用量、价格或计划不完整时留空。
              {!prices.length && !source[0]?.frozen?.length && " 尚未设置模型价格。"}{" "}
              <a
                href="/app/evaluations/?section=prices"
                target="_blank"
                rel="noopener noreferrer"
                className="text-primary hover:underline"
              >
                查看模型计价 ↗
              </a>
            </>
          ) : (
            <>
              {" "}
              仓库基线没有完整费用和输入用量。请导入原始报告，或切换到
              <button className="mx-1 text-primary hover:underline" onClick={() => choose("tokens")}>
                输出 Token 试算
              </button>
              。
            </>
          )}
        </div>
      )}
      {metric === "tokens" && (
        <label className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          输出单价（美元 / 百万 Token）
          <Input
            type="number"
            min="0"
            step="any"
            className="h-8 w-28"
            placeholder="选填"
            value={rate}
            onChange={(event) => setRate(event.target.value)}
          />
          按统一单价试算每次输出费用，不含输入和缓存。
        </label>
      )}
      <div className="overflow-x-auto">
        <table
          className={
            alternate
              ? "w-full min-w-[900px] text-left text-xs tabular-nums"
              : "w-full min-w-[680px] text-left text-xs tabular-nums"
          }
        >
          <thead className="text-muted-foreground">
            <tr>
              {["题目 / 实现预设", ...columns].map((label) => (
                <th className="p-2 font-medium" key={label}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={JSON.stringify([topic(row), row.preset, row.date])} className="border-t">
                <td className="p-2">
                  {topic(row)}
                  <div className="mt-1 text-muted-foreground">
                    {row.date} · {row.preset}
                  </div>
                </td>
                {row.cells.map((cell, index) => {
                  const { value } = cell
                  return (
                    <td className={alternate ? "w-[17%] p-2" : "w-[20%] p-2"} key={index}>
                      <div className="flex justify-between">
                        <span>{cell.score}</span>
                        <strong>
                          {value === null
                            ? metric === "perPass" && cell.passed === 0 && cell.calls
                              ? "无通过"
                              : "—"
                            : pricing
                              ? (cell.cost?.estimated ? "约 " : "") + formatUsdCost(value)
                              : metric === "seconds"
                                ? value.toFixed(1) + "s"
                                : Math.round(value).toLocaleString()}
                        </strong>
                      </div>
                      {metric === "tokens" && outputRate !== null && value !== null && (
                        <div className="mt-1 text-right text-muted-foreground">
                          仅输出 {formatUsdCost((value * outputRate) / 1_000_000)}
                        </div>
                      )}
                      {value !== null && (
                        <div className="mt-2 h-1.5 rounded bg-muted">
                          <div
                            className="h-full rounded bg-primary"
                            style={{ width: (peak > 0 ? (100 * value) / peak : 0) + "%" }}
                          />
                        </div>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
