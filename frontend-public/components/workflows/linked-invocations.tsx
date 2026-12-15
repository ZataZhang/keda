import type { RunInvocationDetailEntry, WorkflowRunDetail } from "@/lib/api/types"
import { describeCall } from "@/lib/invocation-summary"
import { formatLocalDateTime } from "@/lib/utils"
import { invocationOutcomeBadge } from "@/components/backlog/prd-lifecycle-format"

/** 计划 ID 不是实际进程 ID。历史版本只有确实记录了调用标识时才允许直达。 */
export function legacyInvocation(id?: string | null) {
  return id && !id.startsWith("workflow:") ? id : undefined
}

/** 以冻结定义、激活和尝试联合校验归属，保留每次重试。 */
export function linkedInvocations(detail: WorkflowRunDetail, attempt: WorkflowRunDetail["attempts"][number]) {
  const execution = detail.executions.find((e) => e.execution_id === attempt.execution_id)
  const node = detail.run.frozen_definition.nodes.find((n) => n.id === execution?.node_id)
  return (detail.invocations ?? []).filter((call) => {
    const id = call.node_identity
    return (
      node &&
      id?.source === "workflow" &&
      id.workflow_run_id === detail.run.run_id &&
      id.workflow_id === detail.run.workflow_id &&
      id.execution_id === attempt.execution_id &&
      id.attempt_id === attempt.attempt_id &&
      id.node_id === node.id &&
      id.capability_id === node.capability
    )
  })
}

/** 工作流可以脱离 Issue 运行，直接展示账本调用明细。 */
export function LinkedInvocations({ calls }: { calls: RunInvocationDetailEntry[] }) {
  if (!calls.length) return null
  return (
    <details className="text-xs [overflow-wrap:anywhere]">
      <summary className="cursor-pointer text-primary">实际调用 · {calls.length}</summary>
      {calls.map((call) => (
        <div key={call.invocation_id} className="space-y-1 border-b py-2">
          <p>
            {call.executor} · {invocationOutcomeBadge(call.outcome).label} ·{" "}
            {call.started_at && formatLocalDateTime(call.started_at)}
          </p>
          <p>
            {describeCall(call).caption || "模型未记录"} ·{" "}
            {call.token_usage?.total_tokens?.toLocaleString("en-US") ?? "—"} Token
          </p>
          <p className="font-mono text-muted-foreground">
            {call.invocation_id}
            {call.retry_of && " ← " + call.retry_of}
          </p>
        </div>
      ))}
    </details>
  )
}
