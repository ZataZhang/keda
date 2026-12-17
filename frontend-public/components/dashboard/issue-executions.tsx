import { useEffect, useState, type ComponentProps } from "react"
import { ChevronDown, ChevronRight } from "lucide-react"
import { fetchIssueExecutions, type IssueExecution } from "@/lib/api/console"
import { describeCall } from "@/lib/invocation-summary"
import { formatLocalDateTime } from "@/lib/utils"
import { formatLifecycleDuration } from "@/components/backlog/prd-lifecycle-format"
import { CallSummary, useCallPrices } from "./call-summary"
import { ExecutionTimeline } from "./execution-timeline"

type TimelineProps = ComponentProps<typeof ExecutionTimeline>
const states: Record<string, string> = {
  succeeded: "成功",
  failed: "失败",
  running: "运行中",
  cancelled: "已取消",
  waiting: "等待中",
  pending: "待执行",
  needs_reconciliation: "待核对",
  legacy: "调用记录",
}
const workflows: Record<string, string> = {
  delivery: "交付",
  blocked: "阻塞恢复",
  "pr-supervision": "PR 监督",
}

/** 重叠的执行区间只计一次，不包含轮次之间的等待。 */
function executionSeconds(runs: IssueExecution[]) {
  let end = 0,
    total = 0
  for (const run of [...runs].reverse()) {
    const start = Date.parse(run.started_at)
    const stop = Date.parse(run.updated_at)
    total += Math.max(0, stop - Math.max(start, end))
    end = Math.max(stop, end)
  }
  return total / 1000
}

/** 本机完整历史按主工作流分组；保留原来的单轮入口与实时刷新。 */
export function IssueExecutions(props: TimelineProps) {
  const { task, historical, initialTarget } = props
  const [historyRuns, setRuns] = useState<IssueExecution[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [all, setAll] = useState(true)
  const {
    repo_id: repo,
    issue_number: issue,
    invocation_run_id: current,
  } = task
  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    /** 运行时定时更新跨轮概览，关闭详情后取消。 */
    async function refresh() {
      try {
        const history = await fetchIssueExecutions(
          repo,
          issue,
          controller.signal
        )
        if (!controller.signal.aborted) {
          setRuns(history.runs ?? [])
          setFailed(false)
        }
      } catch {
        if (!controller.signal.aborted) setFailed(true)
      } finally {
        if (!historical && !controller.signal.aborted)
          timer = window.setTimeout(refresh, 15000)
      }
    }
    void refresh()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [repo, issue, historical, current])
  const runs = (historyRuns ?? []).map((run) =>
    !historical && run.run_id === current && run.state === "running"
      ? { ...run, updated_at: new Date().toISOString() }
      : run
  )
  const calls = runs.flatMap((run) => run.invocations)
  const prices = useCallPrices(calls)
  if (!historyRuns && !failed)
    return <p className="text-sm text-muted-foreground">读取执行历史中…</p>
  if (!runs.length)
    return (
      <>
        {failed && <p role="alert">历史读取失败，仅展示本轮执行。</p>}
        <ExecutionTimeline {...props} />
      </>
    )
  const selected = runs.find((run) => run.run_id === current) ?? runs[0]
  const retries = calls.filter((call) => call.retry_of).length
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        {["全部执行", "本轮执行"].map((label, index) => (
          <button
            key={label}
            aria-pressed={all === !index}
            onClick={() => setAll(!index)}
            className="rounded-md px-3 py-2 text-muted-foreground hover:bg-muted aria-pressed:bg-muted aria-pressed:font-semibold aria-pressed:text-foreground"
          >
            {label}
          </button>
        ))}
        {all && (
          <span className="ml-auto text-muted-foreground">
            本机共 {runs.length} 轮 · {calls.length} 次调用 · {retries}{" "}
            次调用重试
          </span>
        )}
      </div>
      {failed && <p role="alert">历史刷新失败，保留上次记录。</p>}
      {all ? (
        <>
          <CallSummary
            rows={calls.map((run) => ({
              run,
              cost: describeCall(run, prices).cost,
            }))}
            metrics={{
              累计执行时长: formatLifecycleDuration(executionSeconds(runs)),
              模型调用: calls.length + " 次",
            }}
          />
          {runs.map((run, index) => (
            <ExecutionGroup
              key={run.run_id}
              run={run}
              number={runs.length - index}
              expanded={
                index === 0 ||
                (!!initialTarget?.invocation &&
                  run.invocations.some(
                    (call) => call.invocation_id === initialTarget.invocation
                  ))
              }
              timeline={props}
            />
          ))}
        </>
      ) : (
        <RoundTimeline run={selected} timeline={props} />
      )}
    </section>
  )
}

/** 历史节点仅在展开时加载，独立使用本轮的工作流标识与时间窗口。 */
function ExecutionGroup({
  run,
  number,
  expanded,
  timeline,
}: {
  run: IssueExecution
  number: number
  expanded: boolean
  timeline: TimelineProps
}) {
  const [open, setOpen] = useState(expanded)
  const models = [
    ...new Set(
      run.invocations.map((call) => describeCall(call).model).filter(Boolean)
    ),
  ]
  const Icon = open ? ChevronDown : ChevronRight
  return (
    <section className="space-y-3 border-t pt-3">
      <button
        className="flex w-full items-start gap-2 rounded-md py-1 text-left text-sm hover:bg-muted"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Icon className="mt-0.5 size-4 shrink-0" />
        <span className="min-w-0 flex-1">
          <span className="font-semibold">
            第 {number} 轮 ·{" "}
            {workflows[run.workflow_id] || run.workflow_id || "独立会话"} ·{" "}
            {states[run.state] || run.state}
          </span>
          <span className="mt-1 block text-xs text-muted-foreground">
            {formatLocalDateTime(run.started_at)} ·{" "}
            {formatLifecycleDuration(executionSeconds([run]))}
          </span>
          {(run.reused_commit || run.failed_node) && (
            <span className="mt-1 block text-xs text-muted-foreground">
              {[
                run.reused_commit && "复用了本地提交",
                run.failed_node && `失败节点「${run.failed_node}」`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          )}
          {models.length > 0 && (
            <span className="mt-1 block text-xs break-words text-muted-foreground">
              {models.join("、")}
            </span>
          )}
        </span>
        <span className="text-xs text-muted-foreground">
          {run.invocations.length} 次调用
        </span>
      </button>
      {open && <RoundTimeline run={run} timeline={timeline} />}
    </section>
  )
}

/** 旧版运行摘要的会话标识和工作流不同，按所选根工作流读取节点。 */
function RoundTimeline({
  run,
  timeline,
}: {
  run: IssueExecution
  timeline: TimelineProps
}) {
  const { task } = timeline
  const current = task.invocation_run_id === run.run_id
  return (
    <ExecutionTimeline
      {...timeline}
      historical={!current || timeline.historical}
      task={
        current
          ? task
          : {
              ...task,
              invocation_run_id: run.run_id,
              started_at: run.started_at,
              finished_at: run.updated_at,
              duration_seconds: executionSeconds([run]),
              head_sha: null,
              executor_host: null,
              waiting_reason:
                run.state === "needs_reconciliation"
                  ? "needs_reconciliation"
                  : null,
            }
      }
    />
  )
}
