import { useEffect, useState, type ComponentProps } from "react"
import {
  fetchIssueExecutions,
  fetchRunExecutionDetails,
  type IssueExecution,
  type WorkflowStep,
} from "@/lib/api/console"
import { ExecutionTimeline } from "./execution-timeline"

type TimelineProps = ComponentProps<typeof ExecutionTimeline>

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

/** 按工单共享时间轴，独立历史只用于定位原始节点和调用。 */
export function IssueExecutions(props: TimelineProps) {
  const { task, historical } = props
  const {
    repo_id: repo,
    issue_number: issue,
    invocation_run_id: current,
  } = task
  const key = JSON.stringify([repo, issue, current])
  const [result, setResult] = useState<{
    key: string
    runs: IssueExecution[]
    steps: Map<string, WorkflowStep[]>
    warning?: string
  }>()
  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let timer: number | undefined
    const cache = new Map<string, { updated: string; steps: WorkflowStep[] }>()
    /** 运行期间刷新账本，保留上次成功读取的内容。 */
    async function refresh() {
      try {
        const { runs } = await fetchIssueExecutions(repo, issue, signal)
        const ordered = runs
          .slice()
          .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
        const steps = new Map<string, WorkflowStep[]>()
        const pending = ordered.filter((run) =>
          run.run_id.startsWith("workflow:")
        )
        let missing = false
        /** 从共享队列中读取节点，复用未变化的历史记录。 */
        async function loadSteps() {
          while (!signal.aborted && pending.length) {
            const run = pending.shift()!
            const saved = cache.get(run.run_id)
            const live = !historical && current === run.run_id
            if (!live && saved?.updated === run.updated_at) {
              steps.set(run.run_id, saved.steps)
              continue
            }
            try {
              const details = await fetchRunExecutionDetails({
                repoId: repo,
                issueNumber: issue,
                invocationRunId: run.run_id,
                startedAt: run.started_at,
                finishedAt: live ? undefined : run.updated_at,
                signal,
              })
              if (!details.workflow_steps) throw new Error("缺少节点记录")
              cache.set(run.run_id, {
                updated: run.updated_at,
                steps: details.workflow_steps,
              })
              steps.set(run.run_id, details.workflow_steps)
            } catch {
              missing = true
              if (saved) steps.set(run.run_id, saved.steps)
            }
          }
        }
        await Promise.all(
          Array.from({ length: Math.min(4, pending.length) }, loadSteps)
        )
        if (!signal.aborted)
          setResult({
            key,
            runs: ordered,
            steps,
            warning: missing ? "部分节点读取失败，已保留可用记录。" : undefined,
          })
      } catch {
        if (!signal.aborted)
          setResult((previous) =>
            previous?.key === key && previous.runs.length
              ? { ...previous, warning: "历史刷新失败，保留上次记录。" }
              : {
                  key,
                  runs: [],
                  steps: new Map(),
                  warning: "历史读取失败，仅展示当前执行。",
                }
          )
      } finally {
        if (!historical && !signal.aborted)
          timer = window.setTimeout(refresh, 5000)
      }
    }
    void refresh()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [key, repo, issue, current, historical])
  if (result?.key !== key)
    return <p className="text-sm text-muted-foreground">读取执行历史中…</p>
  const runs = result.runs.map((run) =>
    !historical && run.run_id === current && run.state === "running"
      ? { ...run, updated_at: new Date().toISOString() }
      : run
  )
  return (
    <>
      {result.warning && <p role="alert">{result.warning}</p>}
      <ExecutionTimeline
        {...props}
        history={
          runs.length
            ? { runs, steps: result.steps, seconds: executionSeconds(runs) }
            : undefined
        }
      />
    </>
  )
}
