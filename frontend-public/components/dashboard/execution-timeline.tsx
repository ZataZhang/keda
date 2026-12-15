"use client"

import { useEffect, useState, useRef } from "react"
import { nodeSource } from "@/lib/node-identity"
import Link from "next/link"
import { ArrowUpRight } from "lucide-react"
import { fetchModelPricingSettings } from "@/lib/api/console"
import type { RunInvocationDetailEntry, RuntimeTaskEntry, ModelTokenPricing } from "@/lib/api/types"
import { formatTaskDuration } from "@/lib/runtime-task"
import { formatLocalDateTime } from "@/lib/utils"
import { describeCall } from "@/lib/invocation-summary"
import { formatUsdCost } from "@/lib/model-pricing"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import {
  describeInvocationModel,
  describeInvocationReasoningEffort,
  invocationOutcomeBadge,
} from "@/components/backlog/prd-lifecycle-format"
import { runtimePhaseLabel } from "./runtime-task-phase"
import { useTaskInvocations } from "./runtime-task-run"

/** 用真实调用的起止位置绘制阶段耗时，缺失起点的行仅展示已有耗时。 */
export function ExecutionTimeline({
  task,
  historical,
  openLog,
  initialInvocation,
}: {
  initialInvocation?: string
  openLog: (run: RunInvocationDetailEntry) => void
  task: RuntimeTaskEntry
  historical: boolean
}) {
  const { invocations, invocationError, hasRunWindow } = useTaskInvocations(task, historical, true)
  const [table, setTable] = useState(false)
  const [preview, setPreview] = useState<string>()
  const [selected, setSelected] = useState(initialInvocation)
  const [prices, setPrices] = useState<ModelTokenPricing[] | null>()
  const hasUsage = invocations?.some((run) => !!run.token_usage)
  useEffect(() => {
    if (!hasUsage) return
    let active = true
    fetchModelPricingSettings()
      .then((settings) => {
        if (active) setPrices(settings.models)
      })
      .catch(() => {
        if (active) setPrices(null)
      })
    return () => {
      active = false
    }
  }, [hasUsage])
  const rows = (invocations ?? []).map((run) => {
    const time = Date.parse(run.started_at ?? "")
    const end = Date.parse(run.finished_at ?? "")
    const duration =
      run.duration_seconds ?? (Number.isFinite(end - time) ? Math.max(0, (end - time) / 1000) : null)
    return { run, time, duration, ...describeCall(run, prices) }
  })
  const timed = rows.filter((row) => Number.isFinite(row.time))
  // 用整次运行作刻度，保留首次调用前和最后一次调用后的空白。
  const runStart = Date.parse(task.started_at ?? "")
  const runEnd = Date.parse(task.finished_at ?? "")
  const start = Math.min(Number.isFinite(runStart) ? runStart : Infinity, ...timed.map((row) => row.time))
  const elapsed =
    task.duration_seconds ??
    (Number.isFinite(runEnd - runStart) ? Math.max(0, (runEnd - runStart) / 1000) : null)
  const span = Math.max(
    1,
    (elapsed ?? 0) + (Number.isFinite(runStart) ? (runStart - start) / 1000 : 0),
    ...timed.map((row) => (row.time - start) / 1000 + (row.duration ?? 0))
  )
  const active = rows.find((row) => row.run.invocation_id === selected)
  const select = (id: string) => setSelected(id === selected ? undefined : id)
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <h3 className="mr-auto text-sm font-semibold text-foreground">
          {historical ? "执行时间线 · 历史调用" : "执行时间线 · 阶段耗时"}
        </h3>
        <Link
          className="flex items-center gap-1 text-primary hover:underline"
          href={{
            pathname: "/app/workflows/",
            query: {
              tab: "runs",
              repo: task.repo_id,
              issue: task.issue_number,
            },
          }}
        >
          查看工作流
          <ArrowUpRight className="size-3.5" />
        </Link>
        <span className="tabular-nums">{formatTaskDuration(elapsed)}</span>
      </div>
      {invocationError ? (
        <p role="alert">{invocationError}</p>
      ) : !hasRunWindow || !rows.length ? (
        <p className="rounded-md bg-muted/60 px-3 py-3 text-sm text-muted-foreground">
          {!hasRunWindow
            ? !task.started_at
              ? "未记录开始时间，无法还原执行阶段。可在「状态与操作」查看任务来源和当前状态。"
              : "尚未记录结束时间，无法确定这次运行的范围。可切换到「日志」查看已有输出。"
            : invocations
              ? "本次运行没有阶段记录。可切换到「日志」查看已有输出。"
              : "读取调用记录中…"}
        </p>
      ) : (
        <>
          <Summary rows={rows} start={runStart} elapsed={elapsed} />
          <div className="flex items-center gap-1 text-xs">
            {["时间线", "调用明细"].map((name, index) => (
              <button
                type="button"
                key={name}
                aria-pressed={table === !!index}
                onClick={() => setTable(!!index)}
                className="rounded-md px-2.5 py-1.5 text-muted-foreground hover:bg-muted aria-pressed:bg-muted aria-pressed:font-medium aria-pressed:text-foreground"
              >
                {name}
              </button>
            ))}
            <span className="ml-auto text-muted-foreground">{rows.length} 次调用</span>
          </div>
          {table ? (
            <CallTable rows={rows} selected={selected} select={select} />
          ) : (
            <TooltipProvider delayDuration={180} disableHoverableContent>
              <div className="@container divide-y text-xs tabular-nums" data-testid="execution-timeline">
                {timed.length > 0 && (
                  <div className="relative mr-16 ml-[34%] h-6 text-muted-foreground">
                    {[0, 0.25, 0.5, 0.75, 1].map((r) => (
                      <span
                        key={r}
                        style={{ left: r * 100 + "%" }}
                        className={
                          "absolute -translate-x-1/2 whitespace-nowrap first:translate-x-0 last:-translate-x-full " +
                          (r === 0.25 || r === 0.75
                            ? "hidden @[36rem]:block"
                            : r === 0.5
                              ? "hidden @[23rem]:block"
                              : "")
                        }
                      >
                        {formatTaskDuration(span * r)}
                      </span>
                    ))}
                  </div>
                )}
                {rows.map((row) => {
                  const { run, time, duration, model, effort } = row
                  const chosen = active === row
                  const offset = (time - start) / 10 / span
                  const outcome = invocationOutcomeBadge(run.outcome)
                  return (
                    <Tooltip
                      key={run.invocation_id}
                      open={preview === run.invocation_id}
                      onOpenChange={(open) =>
                        setPreview((current) =>
                          open ? run.invocation_id : current === run.invocation_id ? undefined : current
                        )
                      }
                    >
                      <button
                        type="button"
                        onFocus={(event) => {
                          if (event.currentTarget.matches(":focus-visible")) setPreview(run.invocation_id)
                        }}
                        onBlur={() => setPreview(undefined)}
                        onClick={() => {
                          setPreview(undefined)
                          select(run.invocation_id)
                        }}
                        aria-expanded={chosen}
                        className="grid w-full grid-cols-[34%_1fr_4rem] items-center text-left hover:bg-muted aria-expanded:bg-primary/5"
                      >
                        <div className="min-w-0 py-3 pr-2">
                          <div className="font-medium [overflow-wrap:anywhere]">
                            {runtimePhaseLabel(run.phase)}
                            {isFailed(run) && <span className="ml-1 text-destructive">{outcome.label}</span>}
                          </div>
                          <span className="block [overflow-wrap:anywhere] text-muted-foreground">
                            {row.caption || run.executor + " · " + outcome.label}
                          </span>
                        </div>
                        <div className="relative grid h-full grid-cols-4 items-center overflow-hidden border-r">
                          {[1, 2, 3, 4].map((n) => (
                            <div key={n} className="h-full border-l border-border/70" />
                          ))}
                          {Number.isFinite(time) && duration !== null && (
                            <TooltipTrigger asChild>
                              <span
                                data-testid="invocation-bar"
                                className={
                                  "absolute h-3 min-w-[4px] rounded-sm after:absolute after:-inset-1 " +
                                  barColor(run) +
                                  (chosen
                                    ? " ring-2 ring-foreground/20 ring-inset"
                                    : active
                                      ? " opacity-40"
                                      : "")
                                }
                                style={{
                                  left: offset + "%",
                                  // 靠近末端的短调用向内收，确保最窄也能显示完整色块。
                                  marginLeft: `min(0px, calc(${100 - offset}% - 4px))`,
                                  width: (duration / span) * 100 + "%",
                                }}
                              />
                            </TooltipTrigger>
                          )}
                        </div>
                        <span className="text-right text-muted-foreground">
                          {formatTaskDuration(duration)}
                        </span>
                      </button>
                      <TooltipContent
                        className="z-[80] w-64 max-w-[90vw] p-3 shadow-lg"
                        sideOffset={4}
                        collisionPadding={10}
                      >
                        <div className="mb-2 flex justify-between gap-2 font-semibold">
                          <span>{runtimePhaseLabel(run.phase)}</span>
                          {formatTaskDuration(duration)}
                        </div>
                        <Facts
                          values={{
                            模型: model || "未报告",
                            思考强度: effort || "未记录",
                            执行器: run.executor,
                            状态: outcome.label,
                            ...usageFacts(row),
                          }}
                        />
                        <p className="mt-2 opacity-75">点击{chosen ? "收起" : "展开"}详情</p>
                      </TooltipContent>
                    </Tooltip>
                  )
                })}
              </div>
            </TooltipProvider>
          )}
          {initialInvocation && selected === initialInvocation && invocations && !active && (
            <p className="text-xs text-muted-foreground">当前任务时间范围内未找到指定调用。</p>
          )}
          {active && <CallDetail key={active.run.invocation_id} row={active} task={task} openLog={openLog} />}
        </>
      )}
    </section>
  )
}

type Row = ReturnType<typeof describeCall> & {
  run: RunInvocationDetailEntry
  time: number
  duration: number | null
}

/** 失败优先于阶段配色。 */
function isFailed(run: RunInvocationDetailEntry) {
  return !!run.failure_category || ["failed", "error", "timeout"].includes(run.outcome)
}

/** 按调用阶段区分颜色。 */
function barColor(run: RunInvocationDetailEntry) {
  if (isFailed(run)) return "bg-destructive"
  if (/repair|fix|recovery/.test(run.phase)) return "bg-amber-500"
  if (/review|supervis|verification/.test(run.phase)) return "bg-sky-500"
  return "bg-primary/75"
}

/** 计算运行窗口内调用区间的并集，并发部分只算一次。 */
function coveredSeconds(rows: Row[], start: number, elapsed: number | null) {
  if (
    !Number.isFinite(start) ||
    elapsed == null ||
    rows.some((r) => !Number.isFinite(r.time) || r.duration == null)
  )
    return null
  let until = 0,
    covered = 0
  for (const row of [...rows].sort((a, b) => a.time - b.time)) {
    const from = (row.time - start) / 1000
    const end = Math.min(elapsed, from + (row.duration ?? 0))
    covered += Math.max(0, end - Math.max(from, until))
    until = Math.max(until, end)
  }
  return Math.min(elapsed, covered)
}

/** 部分计价只汇总已知金额，明确标出覆盖范围。 */
function Summary({ rows, start, elapsed }: { rows: Row[]; start: number; elapsed: number | null }) {
  const covered = coveredSeconds(rows, start, elapsed)
  const used = rows.filter((row) => row.run.token_usage)
  const priced = rows.filter((row) => row.cost != null)
  const count = (n: number) => (n && n !== rows.length ? " (" + n + "/" + rows.length + ")" : "")
  const facts = {
    调用耗时: formatTaskDuration(covered),
    调用间隙: formatTaskDuration(covered != null && elapsed != null ? elapsed - covered : null),
    ["Token" + count(used.length)]: used.length
      ? used.reduce((sum, row) => sum + (row.run.token_usage?.total_tokens ?? 0), 0).toLocaleString("en-US")
      : "—",
    ["估算费用" + count(priced.length)]: priced.length
      ? formatUsdCost(priced.reduce((sum, row) => sum + (row.cost ?? 0), 0))
      : "—",
  }
  return (
    <div className="@container space-y-2">
      <dl className="grid grid-cols-2 gap-3 rounded-lg bg-muted/50 p-3 tabular-nums @[27rem]:grid-cols-4">
        {Object.entries(facts).map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="mt-1 text-sm font-semibold">{value}</dd>
          </div>
        ))}
      </dl>
      {(used.length !== rows.length || priced.length !== rows.length) && (
        <p className="text-xs text-muted-foreground">
          用量已记录 {used.length}/{rows.length} 次 · 已计价 {priced.length}/{rows.length} 次，仅汇总已知值。
        </p>
      )}
    </div>
  )
}

/** 兼顾窄侧栏和长标识符。 */
function Facts({ values }: { values: Record<string, string> }) {
  return (
    <dl className="space-y-1.5 text-xs tabular-nums">
      {Object.entries(values).map(([label, value]) => (
        <div key={label} className="flex justify-between gap-3">
          <dt className="shrink-0 opacity-75">{label}</dt>
          <dd className="min-w-0 text-right [overflow-wrap:anywhere]">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

/** 推理量已包含在输出中。 */
function usageFacts(row: Row) {
  const usage = row.run.token_usage
  const number = (value?: number | null) => value?.toLocaleString("en-US") ?? "—"
  return {
    "输入（非缓存）": number(usage?.input_tokens),
    输出: number(usage?.output_tokens),
    其中推理: number(row.run.reasoning_tokens),
    缓存读取: number(usage?.cache_read_input_tokens),
    缓存写入: number(usage?.cache_creation_input_tokens),
    "总 Token": number(usage?.total_tokens),
    估算费用: row.fee,
  }
}

/** 单次调用可直接跳转到对应日志尝试。 */
function CallDetail({
  row,
  task,
  openLog,
}: {
  row: Row
  task: RuntimeTaskEntry
  openLog: (run: RunInvocationDetailEntry) => void
}) {
  const { run } = row
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    panel.current?.scrollIntoView({ block: "nearest" })
  }, [])
  return (
    <section ref={panel} data-testid="call-detail" className="space-y-3 rounded-lg border p-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {runtimePhaseLabel(run.phase)} · {invocationOutcomeBadge(run.outcome).label}
        </strong>
        <button className="text-xs text-primary hover:underline" onClick={() => openLog(run)}>
          查看本次日志 ↗
        </button>
      </div>
      <div className="text-xs [overflow-wrap:anywhere] text-muted-foreground">
        {nodeSource(run.node_identity)}
        {run.node_identity?.node_id && " · " + run.node_identity.node_id}
        {run.node_identity?.capability_id && (
          <Link
            className="ml-2 text-primary hover:underline"
            href={{
              pathname: "/app/nodes/",
              query: { repo: task.repo_id, capability: run.node_identity.capability_id },
            }}
          >
            {run.node_identity.capability_id} ↗
          </Link>
        )}
      </div>
      <Facts
        values={{
          模型: describeInvocationModel(run),
          思考强度: describeInvocationReasoningEffort(run),
          执行器: run.executor,
          耗时: formatTaskDuration(row.duration),
        }}
      />
      <div className="border-t pt-3">
        <Facts values={usageFacts(row)} />
      </div>
      <p className="text-xs text-muted-foreground">
        {row.cost != null
          ? "按本机当前单价估算，非实际账单。"
          : row.fee === "未计价"
            ? "本机没有对应型号的价格。"
            : ""}{" "}
        缺失项显示为「—」。
      </p>
      <details className="border-t pt-3">
        <summary className="cursor-pointer text-xs font-medium">调用上下文</summary>
        <div className="pt-3">
          <Facts
            values={{
              开始: formatLocalDateTime(run.started_at),
              结束: formatLocalDateTime(run.finished_at),
              退出码: String(run.exit_code ?? "—"),
              角色: run.role,
              执行预设: run.profile || "—",
              任务机器: task.executor_host || "—",
              任务提交: task.head_sha || "—",
              调用ID: run.invocation_id,
              会话ID: run.session_id || "—",
              重试来源: run.retry_of || "—",
              失败类型: run.failure_category || "—",
            }}
          />
        </div>
      </details>
    </section>
  )
}

/** 同一组调用以列表形式比较模型、耗时和费用。 */
function CallTable({
  rows,
  selected,
  select,
}: {
  rows: Row[]
  selected?: string
  select: (id: string) => void
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-xs tabular-nums">
        <thead className="bg-muted/50 text-muted-foreground">
          <tr>
            {["阶段 / 执行器", "模型 / 强度", "耗时", "Token", "估算费用"].map((name, i) => (
              <th key={name} className={"p-2 font-medium whitespace-nowrap " + (i > 1 ? "text-right" : "")}>
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(({ run, model, effort, duration, fee }) => (
            <tr
              key={run.invocation_id}
              className={
                "border-b hover:bg-muted/50 " + (selected === run.invocation_id ? "bg-primary/5" : "")
              }
            >
              <td className="p-2">
                <button
                  aria-expanded={selected === run.invocation_id}
                  className="text-left text-primary hover:underline"
                  onClick={() => select(run.invocation_id)}
                >
                  {runtimePhaseLabel(run.phase)}
                </button>
                <div className="text-muted-foreground">{run.executor}</div>
              </td>
              <td className="p-2">
                {model || "—"}
                <div className="text-muted-foreground">{effort || "—"}</div>
              </td>
              <td className="p-2 text-right whitespace-nowrap">{formatTaskDuration(duration)}</td>
              <td className="p-2 text-right">
                {run.token_usage?.total_tokens.toLocaleString("en-US") ?? "—"}
              </td>
              <td className="p-2 text-right whitespace-nowrap">{fee}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
