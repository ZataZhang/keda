"use client"

import { FormEvent, useEffect, useState } from "react"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { fetchWorkflowRunDetail, fetchWorkflowRuns } from "@/lib/api/workflows"
import type { WorkflowRunDetail, WorkflowRunSummary } from "@/lib/api/types"
import { GoalExecutionSummary, WorkflowRunControls, redactWorkflowValue } from "@/components/workflows/workflow-goal-monitor"

/**
 * 展示 kc run --workflow --json 返回的持久运行、节点调用与精确控制回执。
 *
 * @param props - 当前仓库视角。
 * @returns 可用运行 ID 查询的运行详情卡片。
 */
export function WorkflowRunDetailPanel({ repoId }: { repoId?: string }) {
  const [runId, setRunId] = useState("")
  const [workflowRuns, setWorkflowRuns] = useState<WorkflowRunSummary[]>([])
  const [runDetail, setRunDetail] = useState<WorkflowRunDetail | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)
  const [isLoading, setIsLoading] = useState(false)

  useEffect(() => {
    let isCurrent = true
    fetchWorkflowRuns(repoId)
      .then((runs) => {
        if (isCurrent) {
          setWorkflowRuns(runs)
        }
      })
      .catch(() => {
        if (isCurrent) {
          setWorkflowRuns([])
        }
      })
    return () => {
      isCurrent = false
    }
  }, [repoId])

  /** 查询用户输入的持久工作流运行。 */
  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const normalizedRunId = runId.trim()
    if (!normalizedRunId) {
      return
    }
    setIsLoading(true)
    setErrorMessage(null)
    try {
      setRunDetail(await fetchWorkflowRunDetail(normalizedRunId))
    } catch (error) {
      setRunDetail(null)
      setErrorMessage(error instanceof Error ? error.message : "读取工作流运行失败。")
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <Card data-testid="workflow-run-detail">
      <CardHeader>
        <CardTitle>工作流运行记录</CardTitle>
        <CardDescription>
          粘贴 kc workflow run 返回的 run_id，查看冻结版本、节点结果、产物路径和实际调用配置。
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <form className="flex flex-wrap gap-2" onSubmit={handleSubmit}>
          <Input
            aria-label="工作流运行 ID"
            value={runId}
            onChange={(event) => setRunId(event.target.value)}
            placeholder="run_id"
            className="min-w-64 flex-1"
          />
          <Button type="submit" disabled={isLoading || !runId.trim()}>
            {isLoading ? "读取中…" : "读取运行"}
          </Button>
        </form>
        {workflowRuns.length > 0 ? (
          <section aria-label="最近工作流运行" className="space-y-2">
            <h3 className="text-sm font-semibold">最近工作流运行</h3>
            <ul className="space-y-1">
              {workflowRuns.map((workflowRun) => (
                <li key={workflowRun.run_id}>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-auto w-full justify-start py-2 text-left whitespace-normal"
                    onClick={() => setRunId(workflowRun.run_id)}
                  >
                    <span className="font-mono break-all">{workflowRun.run_id}</span>
                    <span className="ml-2">
                      {workflowRun.workflow_id} · {workflowRun.state}
                    </span>
                    <span className="ml-auto text-muted-foreground">
                      {workflowRun.issue_number ? `Issue #${workflowRun.issue_number}` : "独立运行"}
                    </span>
                  </Button>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {errorMessage ? (
          <p role="alert" className="text-sm text-destructive">
            {errorMessage}
          </p>
        ) : null}
        {runDetail ? (
          <div className="space-y-3" data-testid="workflow-run-result">
            <div className="grid gap-2 rounded-md border bg-muted/30 p-3 text-sm sm:grid-cols-2">
              <p>
                <span className="text-muted-foreground">工作流：</span>
                {runDetail.run.workflow_id}
              </p>
              <p>
                <span className="text-muted-foreground">选择来源：</span>
                {runDetail.run.selection_source === "repository_default"
                  ? "仓库默认"
                  : runDetail.run.selection_source === "issue_label"
                    ? "工单覆盖"
                    : runDetail.run.selection_source === "unknown"
                      ? "历史运行（来源未知）"
                      : runDetail.run.selection_source === "builtin_default"
                        ? "内置默认"
                        : runDetail.run.selection_source === "publication_recovery"
                          ? "发布后监督"
                          : runDetail.run.selection_source === "manual"
                          ? "手动指定"
                          : runDetail.run.selection_source}
              </p>
              <p>
                <span className="text-muted-foreground">状态：</span>
                <strong>{runDetail.run.state}</strong>
              </p>
              <p>
                <span className="text-muted-foreground">修订：</span>
                <code>{runDetail.run.revision}</code>
              </p>
              <p>
                <span className="text-muted-foreground">Issue：</span>
                {runDetail.run.issue_number ? `#${runDetail.run.issue_number}` : "独立运行"}
              </p>
              <p className="break-all">
                <span className="text-muted-foreground">当前提交：</span>
                {runDetail.run.current_commit ?? "—"}
              </p>
            </div>
            <WorkflowExecutions runDetail={runDetail} />
          </div>
        ) : null}
      </CardContent>
    </Card>
  )
}

/** 把机器时间戳格式化为浏览器本地时间。 */
function formatLocalTime(timestamp: string | null): string {
  if (!timestamp) {
    return "—"
  }
  const parsedTimestamp = new Date(timestamp)
  return Number.isNaN(parsedTimestamp.getTime()) ? timestamp : parsedTimestamp.toLocaleString()
}

/** 在生命周期页展示完整轨迹，在回放页按激活 ID 展示输入、产物和重试。 */
export function WorkflowExecutions({
  runDetail,
  selectedId,
  onChanged,
}: {
  runDetail: WorkflowRunDetail
  selectedId?: string
  onChanged?: () => void
}) {
  return (
    <ol className="space-y-2">
      {runDetail.executions
        .filter((execution) => !selectedId || execution.execution_id === selectedId)
        .map((execution) => {
          const attemptRows = runDetail.attempts.filter(
            (attempt) => attempt.execution_id === execution.execution_id
          )
          return (
            <li
              key={execution.execution_id}
              className="rounded-md border p-3"
              data-testid={`workflow-node-execution-${execution.node_id}`}
            >
              <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                <strong>
                  {execution.node_id} · 激活 {execution.activation_index}
                </strong>
                <span className="rounded bg-muted px-2 py-0.5">{execution.state}</span>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">结果：{execution.result ?? "待执行"}</p>
              <GoalExecutionSummary runDetail={runDetail} execution={execution} />
              {selectedId && (
                <details className="mt-2 text-xs">
                  <summary className="cursor-pointer">节点输入</summary>
                  <pre className="overflow-x-auto rounded bg-muted p-2">
                    {JSON.stringify(redactWorkflowValue(execution.inputs), null, 2)}
                  </pre>
                </details>
              )}
              {Object.keys(execution.outputs).length > 0 ? (
                <details className="mt-2 text-xs">
                  <summary className="cursor-pointer">节点输出与产物</summary>
                  <pre className="mt-1 overflow-x-auto rounded bg-muted p-2">
                    {JSON.stringify(redactWorkflowValue(execution.outputs), null, 2)}
                  </pre>
                </details>
              ) : null}
              {execution.checkpoint ? (
                <details className="mt-2 text-xs">
                  <summary className="cursor-pointer">等待或核对位置</summary>
                  <pre className="mt-1 overflow-x-auto rounded bg-muted p-2">
                    {JSON.stringify(redactWorkflowValue(execution.checkpoint), null, 2)}
                  </pre>
                  <p>下次检查：{formatLocalTime(execution.resume_after)}</p>
                  <p>截止时间：{formatLocalTime(execution.deadline)}</p>
                </details>
              ) : null}
              {attemptRows.map((attempt) => (
                <div key={attempt.attempt_id} className="mt-2 border-t pt-2 text-xs">
                  <p>
                    尝试 {attempt.attempt_index} · {attempt.state} · 开始于{" "}
                    {formatLocalTime(attempt.started_at)}
                  </p>
                  {attempt.effective_agent_config ? (
                    <details className="mt-1">
                      <summary className="cursor-pointer">有效 Agent 配置</summary>
                      <pre className="mt-1 overflow-x-auto rounded bg-muted p-2">
                        {JSON.stringify(redactWorkflowValue(attempt.effective_agent_config), null, 2)}
                      </pre>
                    </details>
                  ) : null}
                  {attempt.error_summary ? (
                    <p className="mt-1 text-destructive">{attempt.error_summary}</p>
                  ) : null}
                </div>
              ))}
              <WorkflowRunControls runDetail={runDetail} execution={execution} onChanged={onChanged} />
            </li>
          )
        })}
    </ol>
  )
}
