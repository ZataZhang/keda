import { formatLifecycleDuration } from "@/components/backlog/prd-lifecycle-format"
import type { ReactNode } from "react"
import { CircleAlert, CircleCheck, Play, Workflow } from "lucide-react"
import { stateName } from "@/components/workflows/workflow-data"
import type { WorkflowStep } from "@/lib/api/console"
import { formatTaskDuration } from "@/lib/runtime-task"
import { formatLocalClockTime, formatLocalDateTime } from "@/lib/utils"

/** 工作流和调用共用的相对时间刻度。 */
export function TimelineAxis({ span }: { span: number }) {
  return (
    <div className="relative mr-16 ml-[34%] h-6 text-muted-foreground">
      {[0, 0.25, 0.5, 0.75, 1].map((r) => (
        <span
          key={r}
          style={{ left: r * 100 + "%" }}
          className={
            "absolute -translate-x-1/2 whitespace-nowrap first:translate-x-0 last:-translate-x-full " +
            (r === 0.25 || r === 0.75 ? "hidden @[36rem]:block" : r === 0.5 ? "hidden @[23rem]:block" : "")
          }
        >
          {span >= 3600 ? formatLifecycleDuration(span * r) : formatTaskDuration(span * r)}
        </span>
      ))}
    </div>
  )
}

/** 保持两种时间线的轨道宽度和网格一致。 */
export function TimelineTrack({ children }: { children: ReactNode }) {
  return (
    <div className="relative grid h-full grid-cols-4 items-center overflow-hidden border-r">
      {[1, 2, 3, 4].map((n) => (
        <div key={n} className="h-full border-l border-border/70" />
      ))}
      {children}
    </div>
  )
}

/** 时间线统一展示本地开始时刻，悬停可核对完整日期。 */
export function TimelineStart({ at }: { at: string | null | undefined }) {
  return (
    <time
      dateTime={at || undefined}
      title={formatLocalDateTime(at)}
      className="whitespace-nowrap text-muted-foreground"
    >
      {formatLocalClockTime(at)}
    </time>
  )
}

/** 仅在当前任务和节点均运行中时延伸时间条，待核对及历史事件保留时间点。 */
export function workflowEvents(steps: WorkflowStep[], root: string, now: number | null) {
  const first = steps.find((step) => step.run_id === root)
  const interrupted = new Set(
    steps.filter((step) => step.state === "interrupted").map((step) => step.execution_id)
  )
  const events = steps.flatMap((step) => {
    const check = step.state === "needs_reconciliation"
    const end = check ? NaN : Date.parse(step.finished_at ?? "")
    const id = [step.run_id, step.execution_id, step.attempt_index].join("/")
    const continued = interrupted.has(step.execution_id) && step.state !== "interrupted"
    const label =
      step.name +
      (step.activation_index > 1 ? " · 第 " + step.activation_index + " 次" : "") +
      (step.state === "interrupted" ? " · 已中断" : continued ? " · 接续" : "")
    const marks = []
    if (step.started_at)
      marks.push({
        id,
        step,
        continued,
        execution: step.execution_id,
        at: step.started_at,
        end,
        label,
        run: step.run_id,
        status: check ? "已开始" : step.state === "interrupted" ? "已中断" : step.result === "retry" ? "需返修" : stateName(step.state),
        reason: "",
        retry: step.result === "retry",
        failed: ["failed", "error"].includes(step.state),
      })
    if (check)
      marks.push({
        step,
        id: id + "/check",
        continued: false,
        execution: null,
        at: step.updated_at,
        end: NaN,
        label: "结果待核对",
        run: step.run_id,
        status: "待核对",
        reason: step.reason || "节点执行结果未知，请核对后再继续。",
        retry: false,
        failed: false,
      })
    return marks
  })
  const launch = first
    ? [
        {
          step: null,
          id: root,
          continued: false,
          execution: null,
          at: first.run_started_at,
          end: NaN,
          label: "工作流启动",
          run: root,
          status: "启动",
          reason: "",
          retry: false,
          failed: false,
        },
      ]
    : []
  return [...launch, ...events]
    .filter((event) => Number.isFinite(Date.parse(event.at)))
    .map((event) => {
      const time = Date.parse(event.at)
      const live = now !== null && event.step?.state === "running" && !event.step.finished_at && now >= time
      const end = live ? now : event.end
      const duration = end >= time ? (end - time) / 1000 : null
      return {
        ...event,
        isChild: event.run !== root,
        live,
        workflowId: event.step?.workflow_id ?? first?.workflow_id,
        time,
        duration,
      }
    })
}

export type WorkflowEvent = ReturnType<typeof workflowEvents>[number]

/** 只缩进子图的名称列，保持所有耗时条与刻度对齐。 */
export function timelineLabelClass(child: boolean) {
  const base = "flex min-w-0 items-center gap-2 py-3 pr-2"
  return child
    ? base + " relative ml-1.5 border-l border-primary/30 pl-3 before:absolute before:left-0 before:w-2 before:border-t before:border-primary/30"
    : base
}

/** 工作流事件与调用使用同一个起点和跨度。 */
export function WorkflowRow({
  event,
  start,
  span,
  chosen,
  onSelect,
}: {
  event: WorkflowEvent
  start: number
  span: number
  chosen: boolean
  onSelect: () => void
}) {
  const { time, duration } = event
  const offset = (time - start) / 10 / span
  const Icon =
    event.reason || event.retry || event.failed
      ? CircleAlert
      : !event.execution
        ? Play
        : duration === null || event.live
          ? Workflow
          : CircleCheck
  const tone =
    event.reason || event.retry
      ? "text-amber-700 dark:text-amber-300"
      : event.failed
        ? "text-destructive"
        : duration === null || event.live
          ? "text-primary"
          : "text-emerald-700 dark:text-emerald-400"
  return (
    <div data-testid="workflow-event">
      <button
        type="button"
        aria-expanded={chosen}
        onClick={onSelect}
        className="grid w-full grid-cols-[34%_1fr_4rem] items-center text-left hover:bg-muted aria-expanded:bg-primary/5"
      >
        <div className={timelineLabelClass(event.isChild)}>
          <Icon className={"hidden size-4 shrink-0 @[26rem]:block " + tone} />
          <div className="min-w-0">
            <div className="font-medium [overflow-wrap:anywhere]">{event.label}</div>
            <TimelineStart at={event.at} />
          </div>
        </div>
        <TimelineTrack>
          {duration === null ? (
            <span
              data-testid="workflow-marker"
              className={"absolute size-2.5 rounded-full bg-current ring-4 ring-current/10 " + tone}
              style={{
                left: "clamp(4px, calc(" + offset + "% - 5px), calc(100% - 14px))",
              }}
            />
          ) : (
            <span
              data-testid="workflow-bar"
              className={
                "absolute h-3 min-w-1 rounded-sm " +
                (event.failed
                  ? "bg-destructive"
                  : event.retry
                    ? "bg-amber-500"
                    : event.live
                      ? "bg-primary/75"
                      : "bg-emerald-600/75 dark:bg-emerald-400/75")
              }
              style={{
                left: offset + "%",
                marginLeft: "min(0px, calc(" + (100 - offset) + "% - 4px))",
                width: (duration / span) * 100 + "%",
              }}
            />
          )}
        </TimelineTrack>
        <span className={"text-right " + tone}>
          {duration === null ? event.status : formatTaskDuration(duration)}
          {duration !== null && <span className="block text-muted-foreground">{event.status}</span>}
        </span>
      </button>
      {event.reason && (
        <p className="mb-2 rounded-md bg-amber-500/10 px-3 py-2 leading-5 text-amber-800 dark:text-amber-300">
          {event.reason}
        </p>
      )}
    </div>
  )
}
