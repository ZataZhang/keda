"use client"

import { useEffect, useState, useRef, type ReactNode } from "react"
import type { IssueExecution, WorkflowStep } from "@/lib/api/console"
import { nodeSource } from "@/lib/node-identity"
import { useRouter } from "next/navigation"
import Link from "next/link"
import { ArrowUpRight, Bot, ChevronRight } from "lucide-react"
import {
  TimelineAxis,
  TimelineStart,
  TimelineTrack,
  WorkflowRow,
  timelineLabelClass,
  workflowEvents,
  type WorkflowEvent,
} from "./workflow-timeline"
import { CallSummary, useCallPrices } from "./call-summary"
import type { RunInvocationDetailEntry, RuntimeTaskEntry } from "@/lib/api/types"
import { formatTaskDuration } from "@/lib/runtime-task"
import { formatLocalDateTime } from "@/lib/utils"
import { describeCall } from "@/lib/invocation-summary"
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip"
import {
  formatLifecycleDuration,
  describeInvocationModel,
  describeInvocationReasoningEffort,
  invocationOutcomeBadge,
} from "@/components/backlog/prd-lifecycle-format"
import { runtimePhaseLabel } from "./runtime-task-phase"
import { InvocationFailure } from "./invocation-failure"
import { InvocationContent, NodeContent } from "./invocation-content"
import { runtimeTaskKey } from "./runtime-task-list"
import { useTaskInvocations } from "./runtime-task-run"

/** 用真实调用的起止位置绘制阶段耗时，缺失起点的行仅展示已有耗时。 */
export function ExecutionTimeline({
  task,
  historical,
  openLog,
  initialTarget,
  history,
}: {
  history?: { runs: IssueExecution[]; steps: Map<string, WorkflowStep[]>; seconds: number }
  initialTarget?: { invocation?: string; event?: string; top?: number }
  openLog: (run: RunInvocationDetailEntry) => void
  task: RuntimeTaskEntry
  historical: boolean
}) {
  const initialInvocation = initialTarget?.invocation
  const container = useRef<HTMLElement>(null)
  const fallback = useTaskInvocations(task, historical, !history)
  const { hasRunWindow } = fallback
  const invocationError = !history && fallback.invocationError
  const invocations = history
    ? history.runs.flatMap(run => run.invocations).sort((a,b) => Date.parse(a.started_at ?? "") - Date.parse(b.started_at ?? ""))
    : fallback.invocations
  const steps = history ? Array.from(history.steps.values()).flat() : fallback.steps
  const workflowId = task.invocation_run_id?.startsWith("workflow:")
    ? task.invocation_run_id.slice("workflow:".length)
    : undefined
  const pending = task.waiting_reason === "needs_reconciliation"
  const [view, setView] = useState("时间线")
  const tracking =
    !historical &&
    !pending &&
    task.status === "running" &&
    !task.finished_at &&
    !!steps?.some((step) => step.state === "running" && !step.finished_at)
  const [clock, setClock] = useState<number | null>(null)
  useEffect(() => {
    if (!tracking) return
    const tick = () => setClock(Date.now())
    tick()
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  }, [tracking, workflowId])
  const now = tracking ? clock : null
  const events = history
    ? history.runs.slice().reverse().flatMap(run => {
        const root = run.run_id.replace(/^workflow:/, "")
        const records = history.steps.get(run.run_id) ?? []
        return workflowEvents(records, root, run.run_id === task.invocation_run_id ? now : null)
          .map(event => event.step ? event : { ...event, label: run.workflow_id === "blocked" ? "阻塞恢复" : event.label })
      })
    : workflowId && steps?.length ? workflowEvents(steps, workflowId, now) : []
  const [preview, setPreview] = useState<string>()
  const [selection, setSelection] = useState<{ kind: "call" | "event"; id: string } | undefined>(
    initialInvocation
      ? { kind: "call", id: initialInvocation }
      : initialTarget?.event
        ? { kind: "event", id: initialTarget.event }
        : undefined
  )
  const selected = selection?.kind === "call" ? selection.id : undefined
  const prices = useCallPrices(invocations)
  const recorded = (invocations ?? []).map((run) => {
    const time = Date.parse(run.started_at ?? "")
    const end = Date.parse(run.finished_at ?? "")
    const duration =
      run.duration_seconds ?? (Number.isFinite(end - time) ? Math.max(0, (end - time) / 1000) : null)
    return { run, time, duration, ...describeCall(run, prices) }
  })
  // 只折叠能唯一关联到同一轮执行的节点，保留多次调用和所有核对事件。
  const matches = new Map<string, typeof events>()
  for (const event of events) {
    if (!event.execution) continue
    const key = event.run + "/" + event.execution
    const group = matches.get(key) ?? []
    group.push(event)
    matches.set(key, group)
  }
  const merged = new Set<string>()
  const rows = recorded.map((row) => {
    const node = row.run.node_identity
    const group = matches.get(node?.workflow_run_id + "/" + node?.execution_id)
    const candidates = node?.attempt_id && group?.some((event) => event.step?.attempt_id)
      ? group.filter((event) => event.step?.attempt_id === node.attempt_id)
      : group
    const step = candidates?.length === 1 && Number.isFinite(row.time) ? candidates[0] : undefined
    if (step) merged.add(step.id)
    // 单独的未闭合记录不能证明调用仍存活，必须核对本次节点执行。
    const live =
      !!step?.live &&
      row.time >= step.time &&
      row.run.outcome === "unclosed" &&
      !row.run.finished_at &&
      row.duration === null &&
      now !== null &&
      now >= row.time
    return {
      ...row,
      step,
      live,
      duration: live ? (now - row.time) / 1000 : row.duration,
    }
  })
  const timeline = [...events.filter((event) => !merged.has(event.id)), ...rows].sort(
    (a, b) => (Number.isFinite(a.time) ? a.time : Infinity) - (Number.isFinite(b.time) ? b.time : Infinity)
  )
  const timed = [...events, ...rows].filter((row) => Number.isFinite(row.time))
  // 用整次运行作刻度，保留首次调用前和最后一次调用后的空白。
  const runStart = Date.parse(history?.runs.at(-1)?.started_at ?? task.started_at ?? "")
  const runEnd = Date.parse(task.finished_at ?? "")
  const start = Math.min(Number.isFinite(runStart) ? runStart : Infinity, ...timed.map((row) => row.time))
  const elapsed = history ? (Math.max(...history.runs.map(run => Date.parse(run.updated_at))) - runStart) / 1000 :
    now !== null && now >= runStart
      ? (now - runStart) / 1000
      : (task.duration_seconds ??
        (Number.isFinite(runEnd - runStart) ? Math.max(0, (runEnd - runStart) / 1000) : null))
  const span = Math.max(
    1,
    (elapsed ?? 0) + (Number.isFinite(runStart) ? (runStart - start) / 1000 : 0),
    ...timed.map((row) => (row.time - start) / 1000 + (row.duration ?? 0))
  )
  const active = rows.find((row) => row.run.invocation_id === selected)
  const activeEvent =
    selection?.kind === "event"
      ? events.find((event) => event.id === selection.id && !merged.has(event.id))
      : undefined
  const restored = useRef(false)
  useEffect(() => {
    // 只为链接带入的目标定位一次，手动切换详情时保留用户正在看的行。
    if (restored.current || !initialTarget || !(active || activeEvent)) return
    const pane = container.current?.closest<HTMLElement>("[data-task-scroll]")
    if (!pane) return
    restored.current = true
    if (initialTarget.top != null) {
      pane.scrollTop = initialTarget.top
    } else if (
      (active && active.run.invocation_id === initialTarget.invocation) ||
      (activeEvent && activeEvent.id === initialTarget.event)
    ) {
      container.current?.querySelector("[data-timeline-detail]")?.scrollIntoView({ block: "nearest" })
    }
  }, [active, activeEvent, initialTarget])
  // 末行之后紧跟详情，仅在主动打开末行时露出详情，保留中途阅读和刷新时的位置。
  const revealLast = useRef(false)
  useEffect(() => {
    if (!revealLast.current) return
    revealLast.current = false
    container.current?.querySelector("[data-timeline-detail]")?.scrollIntoView({ block: "nearest" })
  }, [selection])
  const select = (id: string) => {
    const last = timeline.at(-1)
    revealLast.current = id !== selected && !!last && !("at" in last) && last.run.invocation_id === id
    setSelection(id === selected ? undefined : { kind: "call", id })
  }
  const [opened, setOpened] = useState(new Set<string>())
  type Row = (typeof timeline)[number]
  const eventOf = (row: Row) => ("at" in row ? row : row.step)!
  // 按运行和激活归组，核对事件与独立返工仍留在原位。
  const groupKey = (row: Row) => {
    const event = eventOf(row)
    return event?.execution && (event.continued || event.step?.state === "interrupted")
      ? event.run + "/" + event.execution
      : ""
  }
  const groups = new Map<string, Row[]>()
  for (const row of timeline) {
    const key = groupKey(row)
    if (!key) continue
    const entries = groups.get(key) ?? []
    entries.push(row)
    groups.set(key, entries)
  }
  const renderRow = (row: Row) => {

    if ("at" in row)
      return (
        <WorkflowRow
          key={row.id}
          event={row}
          start={start}
          span={span}
          chosen={activeEvent === row}
          onSelect={() => {
            revealLast.current = activeEvent !== row && timeline.at(-1) === row
            setSelection(activeEvent === row ? undefined : { kind: "event", id: row.id })
          }}
        />
      )
    const { run, time, duration, model, effort } = row
    const owner = row.step?.run ?? run.node_identity?.workflow_run_id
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
          <div className={timelineLabelClass(row.step?.isChild ?? (!!workflowId && !!owner && owner !== workflowId))}>
            {events.length > 0 && (
              <Bot className="hidden size-4 shrink-0 text-primary @[26rem]:block" />
            )}
            <div
              className="min-w-0"
            >
              <div className="font-medium [overflow-wrap:anywhere]">
                {runtimePhaseLabel(run.phase)}
                {row.step?.step?.state === "interrupted" && " · 已中断"}
                {row.step?.continued && " · 接续"}
                {run.phase === "stall_diagnosis" && row.step && " · " + row.step.label}
                {row.step?.step?.workflow_id === "pr-supervision" && !isFailed(run) && (
                  <span className="ml-1 text-primary">
                    {row.step.step.result?.startsWith("repair_") ? "需修复" : row.step.status}
                  </span>
                )}
                {isFailed(run) && (
                  <span className="ml-1 text-destructive">{outcome.label}</span>
                )}
              </div>
              <span className="block [overflow-wrap:anywhere] text-muted-foreground">
                <TimelineStart at={run.started_at} />
                {" · "}
                {row.caption || run.executor + " · " + (row.live ? "运行中" : outcome.label)}
              </span>
            </div>
          </div>
          <TimelineTrack>
            {run.phase !== "stall_diagnosis" && row.step && row.step.duration !== null && (
              <span
                className="absolute h-5 rounded-sm bg-primary/10"
                style={{
                  left: (row.step.time - start) / 10 / span + "%",
                  width: (row.step.duration / span) * 100 + "%",
                }}
              />
            )}
            {Number.isFinite(time) && duration === null && (
              <span
                className={"absolute size-2.5 rounded-full " + barColor(run)}
                style={{
                  left: "clamp(0px, calc(" + offset + "% - 5px), calc(100% - 10px))",
                }}
              />
            )}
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
          </TimelineTrack>
          <span className="text-right text-muted-foreground">
            {formatTaskDuration(duration)}
            {row.live && <span className="block text-primary">运行中</span>}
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
              ...(row.step
                ? {
                    节点: row.step.label,
                    节点耗时: formatTaskDuration(row.step.duration),
                  }
                : {}),
              模型: model || "未报告",
              思考强度: effort || "未记录",
              执行器: run.executor,
              状态: row.live ? "运行中" : outcome.label,
              ...usageFacts(row),
            }}
          />
          <p className="mt-2 opacity-75">点击{chosen ? "收起" : "展开"}详情</p>
        </TooltipContent>
      </Tooltip>
    )
  }
  return (
    <section ref={container} className="space-y-4">
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <h3 className="mr-auto text-sm font-semibold text-foreground">
          {pending ? "执行时间线 · 待核对" : historical ? "执行时间线 · 历史调用" : "执行时间线 · 阶段耗时"}
        </h3>
        <TaskWorkflowLink task={task} run={workflowId} />
        {!pending && <span className="tabular-nums">{history && "时间跨度 "}{history ? formatLifecycleDuration(elapsed) : formatTaskDuration(elapsed)}</span>}
      </div>
      {steps === null && <p role="alert">工作流步骤暂时无法读取。</p>}
      {invocationError && <p role="alert">{invocationError}</p>}
      {!timeline.length ? (
        invocationError ? null : (
          <p className="rounded-md bg-muted/60 px-3 py-3 text-sm text-muted-foreground">
            {steps?.length || pending
              ? "本次运行尚无 AI 调用记录。"
              : !hasRunWindow
                ? !task.started_at
                  ? "未记录开始时间，无法还原执行阶段。可在「状态与操作」查看任务来源和当前状态。"
                  : "尚未记录结束时间，无法确定这次运行的范围。可切换到「日志」查看已有输出。"
                : invocations
                  ? "本次运行没有阶段记录。可切换到「日志」查看已有输出。"
                  : "读取调用记录中…"}
          </p>
        )
      ) : (
        <>
          {rows.length > 0 && (history ? <CallSummary rows={rows} metrics={{ 累计执行时长: formatLifecycleDuration(history.seconds), 模型调用: rows.length + " 次" }} /> : <Summary rows={rows} start={runStart} elapsed={elapsed} />)}
          <div className="flex items-center gap-1 text-xs">
            {["时间线", "调用明细"].map((name) => (
              <button
                type="button"
                key={name}
                disabled={name === "调用明细" && !rows.length}
                aria-pressed={(rows.length ? view : "时间线") === name}
                onClick={() => {
                  setView(name)
                  if (name === "调用明细" && selection?.kind === "event") setSelection(undefined)
                }}
                className="rounded-md px-2.5 py-1.5 text-muted-foreground hover:bg-muted aria-pressed:bg-muted aria-pressed:font-medium aria-pressed:text-foreground"
              >
                {name}
              </button>
            ))}
            <span className="ml-auto text-muted-foreground">
              {events.length > 0 && steps?.length + " 次节点尝试 · "}
              {rows.length} 次调用
            </span>
          </div>
          {view === "调用明细" && rows.length > 0 ? (
            <CallTable rows={rows} selected={selected} select={select} />
          ) : (
            <TooltipProvider delayDuration={180} disableHoverableContent>
              <div className="@container divide-y text-xs tabular-nums" data-testid="execution-timeline">
                {timed.length > 0 && <TimelineAxis span={span} />}
                {timeline.map((row) => {
                  const key = groupKey(row)
                  const group = key && groups.get(key)
                  if (!group || group.length < 2) return renderRow(row)
                  if (group[0] !== row) return null
                  const segments = Array.from(new Set(group.map(eventOf)))
                  const first = segments[0]
                  const last = segments[segments.length - 1]
                  const duration = segments.some(segment => segment.duration === null)
                    ? null
                    : segments.reduce((sum, segment) => sum + (segment.duration ?? 0), 0)
                  const expanded = opened.has(key) || group.some(entry => entry === active || entry === activeEvent)
                  return (
                    <div key={key} data-testid="attempt-group">
                      <button type="button" aria-expanded={expanded}
                        className="grid w-full grid-cols-[34%_1fr_4rem] items-center text-left hover:bg-muted aria-expanded:bg-primary/5"
                        onClick={() => {
                          if (expanded && group.some(entry => entry === active || entry === activeEvent)) setSelection(undefined)
                          const next = new Set(opened)
                          if (expanded) next.delete(key)
                          else next.add(key)
                          setOpened(next)
                        }}>
                        <div className={timelineLabelClass(first.isChild)}>
                          <ChevronRight className={"size-4 shrink-0 " + (expanded ? "rotate-90" : "")} />
                          <div>
                            <div className="font-medium">{first.step?.name}</div>
                            <div className="text-muted-foreground">{segments.length} 次尝试 · 中断后接续</div>
                          </div>
                        </div>
                        <TimelineTrack>
                          {segments.map(segment => (
                            <span key={segment.id} data-testid="attempt-segment"
                              title={segment.label + " · " + formatTaskDuration(segment.duration)}
                              className={"absolute h-3 min-w-px rounded-sm " + (segment.step?.state === "interrupted" ? "bg-amber-500" : "bg-primary")}
                              style={{left: (segment.time - start) / 10 / span + "%", width: (segment.duration ?? 0) * 100 / span + "%"}} />
                          ))}
                        </TimelineTrack>
                        <div className="text-right">
                          {formatTaskDuration(duration)}
                          <div className="text-muted-foreground">{last.status}</div>
                        </div>
                      </button>
                      {expanded && <div className="divide-y bg-muted/30">{group.map(renderRow)}</div>}
                    </div>
                  )
                })}
              </div>
            </TooltipProvider>
          )}
          {initialInvocation && selected === initialInvocation && invocations && !active && (
            <p className="text-xs text-muted-foreground">当前任务时间范围内未找到指定调用。</p>
          )}
          {activeEvent && <WorkflowDetail key={activeEvent.id} event={activeEvent} task={task} />}
          {active && <CallDetail key={active.run.invocation_id} row={active} task={task} openLog={openLog} />}
        </>
      )}
    </section>
  )
}

type Row = ReturnType<typeof describeCall> & {
  live: boolean
  step?: WorkflowEvent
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
  if (/review|supervis|verification|stall_diagnosis/.test(run.phase)) return "bg-sky-500"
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
  return <CallSummary rows={rows} metrics={{
    调用耗时: formatTaskDuration(covered),
    调用间隙: formatTaskDuration(covered != null && elapsed != null ? elapsed - covered : null),
  }} />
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
    其中推理:
      row.run.session_usage_count && row.run.reasoning_tokens == null
        ? "未单独上报"
        : number(row.run.reasoning_tokens),
    缓存读取: number(usage?.cache_read_input_tokens),
    缓存写入: number(usage?.cache_creation_input_tokens),
    "总 Token": number(usage?.total_tokens),
    估算费用: row.fee,
  }
}

/** 节点和调用详情共用同一位置和滚动行为。 */
function TimelineDetail({ testId, children }: { testId: string; children: ReactNode }) {
  return (
    <section data-timeline-detail data-testid={testId} className="space-y-3 rounded-lg border p-4 text-sm">
      {children}
    </section>
  )
}

/** 同一次运行的节点回放与全图共用返回目标，浏览器后退也能恢复原选择。 */
function TaskWorkflowLink({
  task,
  run,
  origin,
  node,
  execution,
}: {
  task: RuntimeTaskEntry
  run?: string
  origin?: { event?: string; call?: string }
  node?: string
  execution?: string
}) {
  const router = useRouter()
  const anchor = useRef<HTMLAnchorElement>(null)
  const returnTask = runtimeTaskKey(task)
  const query = new URLSearchParams({
    tab: "runs",
    repo: task.repo_id,
    issue: String(task.issue_number),
    returnTask,
  })
  if (run) query.set("run", run)
  if (run && !origin && !execution) query.set("focus", "current")
  if (node && execution) {
    query.set("node", node)
    query.set("execution", execution)
  }
  if (origin?.event) query.set("returnEvent", origin.event)
  if (origin?.call) query.set("returnCall", origin.call)
  const path = "/app/workflows/?"
  return (
    <Link
      ref={anchor}
      prefetch={false}
      href={path + query}
      onNavigate={(navigation) => {
        const url = new URL(window.location.href)
        const pane = anchor.current?.closest<HTMLElement>("[data-task-scroll]")
        const panel = pane?.dataset.taskScroll ?? "timeline"
        url.searchParams.set("task", returnTask)
        url.searchParams.set("panel", panel)
        if (origin?.event) url.searchParams.set("timelineEvent", origin.event)
        if (origin?.call) url.searchParams.set("invocation", origin.call)
        const destination = new URLSearchParams(query)
        destination.set("returnPanel", panel)
        if (origin && pane) {
          const top = String(Math.round(pane.scrollTop))
          url.searchParams.set("timelineTop", top)
          destination.set("returnTop", top)
        }
        navigation.preventDefault()
        window.history.replaceState(window.history.state, "", url)
        router.push(path + destination)
      }}
      className="flex items-center gap-1 text-xs text-primary hover:underline"
    >
      {execution ? "查看节点" : origin ? "查看本次工作流" : "查看工作流"}
      <ArrowUpRight className="size-3.5" />
    </Link>
  )
}

/** 只有可定位到执行实例的节点才显示精确入口。 */
function DetailLinks({
  task,
  run,
  node,
  execution,
  origin,
}: {
  task: RuntimeTaskEntry
  run: string
  node?: string | null
  execution?: string | null
  origin: { call?: string; event?: string }
}) {
  return (
    <>
      {node && execution && (
        <TaskWorkflowLink task={task} run={run} origin={origin} node={node} execution={execution} />
      )}
      <TaskWorkflowLink task={task} run={run} origin={origin} />
    </>
  )
}

/** 展示选中的节点尝试，核对时间与执行结束时间分开。 */
function WorkflowDetail({ event, task }: { event: WorkflowEvent; task: RuntimeTaskEntry }) {
  const { step } = event
  const pending = step?.state === "needs_reconciliation"
  const reason = event.reason || step?.reason
  return (
    <TimelineDetail testId="workflow-detail">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {step?.name ?? event.label} · {pending ? "待核对" : event.status}
        </strong>
        <div className="flex flex-wrap gap-3">
          <DetailLinks
            task={task}
            run={event.run}
            origin={{ event: event.id }}
            node={step?.node_id}
            execution={step?.execution_id}
          />
        </div>
      </div>
      <Facts
        values={{
          工作流: event.workflowId ?? "—",
          ...(step
            ? {
                节点: step.node_id,
                激活次数: String(step.activation_index),
                尝试序号: step.attempt_index?.toString() ?? "—",
                开始: formatLocalDateTime(step.started_at),
                ...(pending
                  ? { 标记待核对: formatLocalDateTime(step.updated_at) }
                  : {
                      结束: event.live ? "运行中" : formatLocalDateTime(step.finished_at),
                    }),
                耗时: formatTaskDuration(event.duration),
              }
            : { 启动时间: formatLocalDateTime(event.at) }),
        }}
      />
      <NodeContent run={event.run} execution={step?.execution_id} />
      {reason && <p className="text-xs [overflow-wrap:anywhere] text-muted-foreground">{reason}</p>}
      <details className="border-t pt-3">
        <summary className="cursor-pointer text-xs font-medium">运行标识</summary>
        <div className="pt-3">
          <Facts
            values={{
              运行ID: event.run,
              ...(step ? { 执行ID: step.execution_id } : {}),
            }}
          />
        </div>
      </details>
    </TimelineDetail>
  )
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
  const identity = run.node_identity
  const workflowRun = identity?.workflow_run_id ?? row.step?.run
  return (
    <TimelineDetail testId="call-detail">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {runtimePhaseLabel(run.phase)} · {row.live ? "运行中" : invocationOutcomeBadge(run.outcome).label}
        </strong>
        <div className="flex flex-wrap gap-3">
          {workflowRun && (
            <DetailLinks
              task={task}
              run={workflowRun}
              origin={{ call: run.invocation_id }}
              node={identity?.node_id ?? row.step?.step?.node_id}
              execution={identity?.execution_id ?? row.step?.execution}
            />
          )}
          <button className="text-xs text-primary hover:underline" onClick={() => openLog(run)}>
            查看本次日志 ↗
          </button>
        </div>
      </div>
      {isFailed(run) && <InvocationFailure repo={task.repo_id} issue={task.issue_number} run={run} />}
      <div className="text-xs [overflow-wrap:anywhere] text-muted-foreground">
        {nodeSource(run.node_identity)}
        {run.node_identity?.node_id && " · " + run.node_identity.node_id}
        {run.node_identity?.capability_id && (
          <Link
            className="ml-2 text-primary hover:underline"
            href={{
              pathname: "/app/nodes/",
              query: {
                repo: task.repo_id,
                capability: run.node_identity.capability_id,
              },
            }}
          >
            {run.node_identity.capability_id} ↗
          </Link>
        )}
      </div>
      <Facts
        values={{
          ...(row.step
            ? {
                工作流节点: row.step.label,
                节点状态: row.step.status,
                节点耗时: formatTaskDuration(row.step.duration),
              }
            : {}),
          模型: describeInvocationModel(run),
          思考强度: describeInvocationReasoningEffort(run),
          执行器: run.executor,
          开始: formatLocalDateTime(run.started_at),
          结束: row.live ? "运行中" : formatLocalDateTime(run.finished_at),
          耗时: formatTaskDuration(row.duration),
        }}
      />
      <InvocationContent
        repo={task.repo_id}
        issue={task.issue_number}
        invocation={run.invocation_id}
        finished={run.finished_at}
      />
      <NodeContent run={workflowRun} execution={identity?.execution_id ?? row.step?.execution} />
      <div className="border-t pt-3">
        <p className="mb-2 text-xs font-medium">Token 用量与费用</p>
        {run.session_usage_count ? (
          <p className="mb-2 text-xs text-muted-foreground">
            来自 Kimi 本机会话 · {run.session_usage_count} 条用量记录
          </p>
        ) : null}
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
    </TimelineDetail>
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
                <div className="text-muted-foreground">
                  <TimelineStart at={run.started_at} /> · {run.executor}
                </div>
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
