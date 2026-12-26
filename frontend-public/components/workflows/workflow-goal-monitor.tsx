"use client"

import { useState } from "react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { controlWorkflowRun } from "@/lib/api/workflows"
import type {
  WorkflowControlReceipt,
  WorkflowControlResponse,
  WorkflowRunDetail,
} from "@/lib/api/types"
import { formatLocalDateTime } from "@/lib/utils"

type Execution = WorkflowRunDetail["executions"][number]
type GoalOutput = {
  requested_strategy?: string
  driver?: string
  selection_reason?: string
  turn_count?: number
  no_progress_count?: number
  gaps?: unknown[]
  stop_reason?: string
  stop_reasons?: string[]
  first_stop_reason?: string
  session_id?: string
  usage?: {
    total_tokens?: number
    lanes?: Record<
      string,
      { source?: string; measurement?: string; high_water?: number; total_tokens?: number }
    >
  }
}

const sensitiveKeys = new Set([
  "session_id",
  "child_thread_id",
  "thread_id",
  "command",
  "argv",
  "prompt",
  "prompt_text",
  "env",
  "environment",
  "credentials",
  "authorization",
  "api_key",
  "token",
])

/** 递归脱敏运行详情，保留状态和计量，但不展示可寻址会话或完整命令。 */
export function redactWorkflowValue(value: unknown, parentKey = ""): unknown {
  if (typeof value === "string" && value.includes("[agent tool] command")) {
    return "[已脱敏：包含命令记录]"
  }
  if (Array.isArray(value)) return value.map((entry) => redactWorkflowValue(entry, parentKey))
  if (value && typeof value === "object") {
    const redactedEntries = Object.entries(value as Record<string, unknown>).map(
      ([key, childValue], index) => {
        if (sensitiveKeys.has(key)) return [key, "[已脱敏]"]
        if (parentKey === "lanes") return [`线程 ${index + 1}`, redactWorkflowValue(childValue, key)]
        return [key, redactWorkflowValue(childValue, key)]
      },
    )
    return Object.fromEntries(redactedEntries)
  }
  return value
}

/** 把未知 JSON 字段限制为可读的 Goal 输出，不从当前定义补造历史驱动。 */
function goalOutput(execution: Execution): GoalOutput | null {
  const output = redactWorkflowValue(execution.outputs.goal)
  return output && typeof output === "object" && !Array.isArray(output)
    ? (output as GoalOutput)
    : null
}

/** 读取 Loop 的持久激活位置，兼容旧运行缺字段。 */
function loopPosition(execution: Execution): { id: string; iteration: number; maximum?: number } | null {
  const checkpoint = execution.checkpoint?.workflow_loop
  const output = execution.outputs.loop
  const source =
    checkpoint && typeof checkpoint === "object"
      ? checkpoint
      : output && typeof output === "object" && !Array.isArray(output)
        ? output
        : null
  if (!source) return null
  const loop = source as { loop_id?: unknown; iteration?: unknown; max_iterations?: unknown }
  return typeof loop.loop_id === "string" && typeof loop.iteration === "number"
    ? {
        id: loop.loop_id,
        iteration: loop.iteration,
        maximum: typeof loop.max_iterations === "number" ? loop.max_iterations : undefined,
      }
    : null
}

/** 并列呈现三种计数、目标用量、缺口、来源、停止原因和剩余额度。 */
export function GoalExecutionSummary({
  runDetail,
  execution,
}: {
  runDetail: WorkflowRunDetail
  execution: Execution
}) {
  const goal = goalOutput(execution)
  const loop = loopPosition(execution)
  const activationCount = runDetail.executions.filter(
    (candidate) => candidate.node_id === execution.node_id,
  ).length
  const frozenNode = runDetail.run.frozen_definition.nodes.find((node) => node.id === execution.node_id)
  const frozenGoal = frozenNode?.parameters.goal as { max_turns?: number; token_budget?: number } | undefined
  const turns = goal?.turn_count
  const tokenUsed = goal?.usage?.total_tokens
  const remainingTurns =
    typeof turns === "number" && typeof frozenGoal?.max_turns === "number"
      ? Math.max(0, frozenGoal.max_turns - turns)
      : null
  const remainingTokens =
    typeof tokenUsed === "number" && typeof frozenGoal?.token_budget === "number"
      ? Math.max(0, frozenGoal.token_budget - tokenUsed)
      : null
  const stopReasons = goal?.stop_reasons?.length
    ? goal.stop_reasons
    : [goal?.first_stop_reason ?? goal?.stop_reason].filter(Boolean)
  const lanes = Object.entries(goal?.usage?.lanes ?? {})
  return (
    <section aria-label="目标执行监控" className="mt-3 space-y-2 rounded-md bg-muted/30 p-3 text-xs">
      <div className="grid gap-2 sm:grid-cols-3" data-testid="workflow-three-counters">
        <p>
          <span className="block text-muted-foreground">分组轮数</span>
          <strong>
            {loop
              ? `${loop.id} · 第 ${loop.iteration}${loop.maximum ? `/${loop.maximum}` : ""} 轮`
              : "不属于 Loop"}
          </strong>
        </p>
        <p>
          <span className="block text-muted-foreground">节点激活</span>
          <strong>
            第 {execution.activation_index} 次 · 共 {activationCount} 次记录
          </strong>
        </p>
        <p>
          <span className="block text-muted-foreground">节点内轮次</span>
          <strong>{typeof turns === "number" ? `${turns} 轮` : goal ? "未记录" : "单次执行"}</strong>
        </p>
      </div>
      {goal && (
        <div className="space-y-2 border-t pt-2" data-testid="workflow-goal-usage">
          <p>
            请求策略 {goal.requested_strategy ?? "历史未记录"} · 实际驱动 {goal.driver ?? "历史未记录"}
          </p>
          <p className="break-words text-muted-foreground">来源：{goal.selection_reason ?? "旧记录未保存选择依据"}</p>
          <p>
            Goal 用量：{tokenUsed ?? "未知"} tokens · 空转 {goal.no_progress_count ?? "未知"} 轮 · 剩余{" "}
            {remainingTurns ?? "未知"} 轮 / {remainingTokens ?? "未知"} tokens
          </p>
          {lanes.length > 0 && (
            <div>
              <span className="text-muted-foreground">线程用量（不与 Goal 累计混加）</span>
              <ul className="mt-1 space-y-1">
                {lanes.map(([laneId, lane], index) => (
                  <li key={laneId} className="break-all">
                    线程 {index + 1} · {lane.source ?? "未知来源"} · {lane.measurement ?? "未知计量"} ·
                    {lane.total_tokens ?? "未知"} tokens · 高水位 {lane.high_water ?? "未知"}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <span className="text-muted-foreground">缺口</span>
            {goal.gaps?.length ? (
              <ul className="mt-1 space-y-1">
                {goal.gaps.map((gap, index) => (
                  <li key={index} className="break-words">
                    {typeof gap === "string" ? gap : JSON.stringify(gap)}
                  </li>
                ))}
              </ul>
            ) : (
              <p>没有记录未满足缺口。</p>
            )}
          </div>
          <p>
            停止原因：{stopReasons.length ? stopReasons.join("、") : "未记录"}
            {execution.state === "needs_reconciliation" && " · 结果待核对，不提供盲目重跑入口"}
          </p>
        </div>
      )}
    </section>
  )
}

const receiptLabels: Record<WorkflowControlReceipt["status"], string> = {
  requested: "请求中",
  applied: "已生效",
  rejected: "已拒绝",
  unknown: "结果未知",
}

/** 当前激活的控制状态版本取最新回执，否则取执行记录更新时间。 */
function controlVersion(execution: Execution, controls: WorkflowControlReceipt[]): string {
  return controls.at(-1)?.receipt_id ?? execution.updated_at
}

/**
 * 在精确执行尝试上请求暂停、恢复或取消；只有真实回执才改变展示状态。
 */
export function WorkflowRunControls({
  runDetail,
  execution,
  onChanged,
}: {
  runDetail: WorkflowRunDetail
  execution: Execution
  onChanged?: () => void
}) {
  const [pendingAction, setPendingAction] = useState("")
  const [cancelOpen, setCancelOpen] = useState(false)
  const [localReceipt, setLocalReceipt] = useState<WorkflowControlReceipt | null>(null)
  const [errorMessage, setErrorMessage] = useState("")
  const serverControls = (runDetail.controls ?? []).filter(
    (receipt) => receipt.execution_id === execution.execution_id,
  )
  const controls = (
    localReceipt
      ? [...serverControls.filter((receipt) => receipt.receipt_id !== localReceipt.receipt_id), localReceipt]
      : serverControls
  ).sort((left, right) => left.requested_at.localeCompare(right.requested_at))
  const latest = controls.at(-1)
  const attempts = runDetail.attempts
    .filter((attempt) => attempt.execution_id === execution.execution_id)
    .sort((left, right) => right.attempt_index - left.attempt_index)
  const attempt = attempts[0]
  const activeRun = !["succeeded", "failed", "cancelled"].includes(runDetail.run.state)
  const liveSession = execution.checkpoint?.live_session as { session_id?: string } | undefined
  const hasAddressableSession = Boolean(liveSession?.session_id ?? goalOutput(execution)?.session_id)
  const pauseOwnsActivation =
    latest &&
    ["pause", "interrupt"].includes(latest.action) &&
    latest.status !== "rejected"
  const canPause =
    activeRun &&
    execution.state === "running" &&
    attempt?.state === "running" &&
    !pauseOwnsActivation
  const canResume =
    activeRun && execution.state === "waiting" && latest?.action === "pause" && latest.status === "applied"
  const pauseUnavailable = canPause && !hasAddressableSession

  /** 发送精确版本请求，响应只更新回执；父级随后独立重读运行状态。 */
  async function request(action: "pause" | "resume" | "cancel") {
    if (!attempt || pendingAction) return
    setPendingAction(action)
    setErrorMessage("")
    try {
      const response: WorkflowControlResponse = await controlWorkflowRun(runDetail.run.run_id, {
        action,
        execution_id: execution.execution_id,
        attempt_id: attempt.attempt_id,
        expected_state_version: controlVersion(execution, controls),
        request_id: crypto.randomUUID(),
        operator: "local-console",
      })
      setLocalReceipt(response.receipt)
      setCancelOpen(false)
      onChanged?.()
    } catch (error) {
      setErrorMessage(error instanceof Error ? error.message : "控制请求失败，请重新读取状态。")
      setCancelOpen(false)
      onChanged?.()
    } finally {
      setPendingAction("")
    }
  }

  return (
    <section aria-label="会话控制" className="mt-3 space-y-2 border-t pt-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <strong>会话控制</strong>
        {canPause && (
          <Button
            size="sm"
            variant="outline"
            disabled={!!pendingAction || pauseUnavailable}
            onClick={() => void request("pause")}
          >
            {pendingAction === "pause" ? "暂停请求中…" : "请求暂停"}
          </Button>
        )}
        {canResume && (
          <Button size="sm" variant="outline" disabled={!!pendingAction} onClick={() => void request("resume")}>
            {pendingAction === "resume" ? "继续请求中…" : "确认后继续"}
          </Button>
        )}
        {activeRun && attempt && (
          <Button size="sm" variant="destructive" disabled={!!pendingAction} onClick={() => setCancelOpen(true)}>
            取消运行
          </Button>
        )}
        {pendingAction && <span role="status">请求中，尚未显示为已生效。</span>}
      </div>
      {pauseUnavailable && <p>当前尝试没有可寻址的实时会话，暂停不可用；仍可请求取消。</p>}
      {!activeRun && <p>运行已停止，不继续刷新或提供重跑入口；重新进入页面会从服务端恢复记录。</p>}
      {runDetail.run.state === "needs_reconciliation" && (
        <p>当前结果待核对，不提供盲目重跑入口。</p>
      )}
      {errorMessage && <p role="alert" className="text-destructive">{errorMessage}</p>}
      {controls.length > 0 && (
        <ol aria-label="控制回执" className="space-y-2">
          {controls.map((receipt) => (
            <li key={receipt.receipt_id} className="rounded-md border p-2" data-testid={`control-${receipt.action}`}>
              <div className="flex flex-wrap gap-2">
                <strong>{receipt.action}</strong>
                <span>{receiptLabels[receipt.status]}</span>
                <span>投递 {receipt.delivery_count} 次</span>
                <time>{formatLocalDateTime(receipt.updated_at)}</time>
              </div>
              <p className="mt-1 break-words text-muted-foreground">{receipt.detail}</p>
              <p className="mt-1 break-all font-mono text-[11px] leading-4 text-muted-foreground">
                {receipt.request_id} · {receipt.receipt_id}
              </p>
            </li>
          ))}
        </ol>
      )}
      <Dialog open={cancelOpen} onOpenChange={setCancelOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>确认取消这次运行？</DialogTitle>
            <DialogDescription>
              取消后自动与手动续做都会关闭。返回不会发送任何请求；确认后以服务端回执为准。
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" disabled={!!pendingAction} onClick={() => setCancelOpen(false)}>
              返回
            </Button>
            <Button variant="destructive" disabled={!!pendingAction} onClick={() => void request("cancel")}>
              {pendingAction === "cancel" ? "取消请求中…" : "确认取消"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </section>
  )
}
