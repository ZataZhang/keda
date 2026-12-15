"use client"

import { linkedInvocations, LinkedInvocations, legacyInvocation } from "./linked-invocations"
import { type CSSProperties, useState, useRef, useEffect } from "react"
import Link from "next/link"
import { Minus, Plus, Scan, Maximize, Minimize } from "lucide-react"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"
import { ConsoleToolbar } from "@/components/layout/console-page"
import { WorkflowNodeDetail } from "@/components/agent-runner/workflow-node-detail"
import { WorkflowExecutions } from "@/components/agent-runner/workflow-run-detail"
import type { WorkflowDefinitionView, WorkflowCapabilityEntry, WorkflowRunDetail } from "@/lib/api/types"
import { WorkflowDiagram, transitionKey, type Playback } from "./workflow-diagram"
import { revisionLabel, stateName, workflowName } from "./workflow-data"
import "./workflow-view.css"

type ViewProps = {
  flow: WorkflowDefinitionView
  capabilities: WorkflowCapabilityEntry[]
  selected: string
  select: (node: string) => void
  initialExecution?: string | null
  detail?: WorkflowRunDetail
  repo: string
}

/** 只在实际结果与下一次激活均匹配定义时标记连线，重复激活按执行 ID 区分。 */
export function playbackAt(
  detail: WorkflowRunDetail,
  index: number,
  jump: (position: number) => void
): Playback | undefined {
  const { executions, run } = detail
  if (!executions[index]) return
  const steps = executions.map((execution, i) => ({
    node: execution.node_id,
    index: i,
    status:
      execution.state === "succeeded"
        ? 3
        : execution.state === "failed"
          ? 0
          : execution.state === "running"
            ? 1
            : 2,
    caption: stateName(execution.state) + " · 第 " + execution.activation_index + " 次",
  }))
  const path = new Set<string>()
  const nodes: Playback["nodes"] = new Map()
  for (const step of steps.slice(0, index + 1)) {
    const previous = executions[step.index - 1]
    if (
      previous &&
      run.frozen_definition.edges.some(
        (edge) =>
          edge.source === previous.node_id && edge.on_result === previous.result && edge.target === step.node
      )
    )
      path.add(transitionKey(previous.node_id, step.node))
    nodes.set(step.node, step)
  }
  return { steps, current: steps[index], nodes, path, jump }
}

/** 定义和持久运行使用同一个只读画布。 */
export function WorkflowView({
  flow,
  capabilities,
  selected,
  select,
  detail,
  initialExecution,
  repo,
}: ViewProps) {
  const [position, jump] = useState<number | null>(() => {
    const index = detail?.executions.findIndex((execution) => execution.execution_id === initialExecution)
    return index !== undefined && index >= 0 ? index : null
  })
  const [zoom, setZoom] = useState(1)
  const [full, expand] = useState(false)
  const viewport = useRef<HTMLDivElement>(null),
    drag = useRef<number[] | null>(null)
  const node = flow.nodes.find((n) => n.id === selected)
  const executions = detail?.executions ?? []
  const index = Math.min(position ?? executions.length - 1, executions.length - 1)
  const current = executions[index]
  const activations = executions.slice(0, index + 1).filter((step) => step.node_id === current?.node_id)
  const ids = new Set(activations.map((step) => step.execution_id))
  const calls = detail?.attempts.filter((call) => ids.has(call.execution_id)) ?? []
  const seconds = calls.flatMap((call) => {
    const duration = call.finished_at ? Date.parse(call.finished_at) - Date.parse(call.started_at) : NaN
    return duration >= 0 ? [duration / 1000] : []
  })
  const invocation = legacyInvocation(
    calls
      .filter((call) => call.execution_id === current?.execution_id && call.invocation_id)
      .sort((a, b) => b.attempt_index - a.attempt_index)[0]?.invocation_id
  )
  const replay = detail ? playbackAt(detail, index, jump) : undefined
  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !selected) expand(false)
    }
    window.addEventListener("keydown", escape)
    return () => window.removeEventListener("keydown", escape)
  }, [selected])
  /** 缩放时保持可视区域中心。 */
  function resize(next: number) {
    const box = viewport.current
    if (!box) return
    const x = (box.scrollLeft + box.clientWidth / 2) / box.scrollWidth
    const y = (box.scrollTop + box.clientHeight / 2) / box.scrollHeight
    setZoom(next)
    requestAnimationFrame(() =>
      box.scrollTo(box.scrollWidth * x - box.clientWidth / 2, box.scrollHeight * y - box.clientHeight / 2)
    )
  }
  return (
    <>
      <section
        className={full ? "fixed inset-0 z-40 flex flex-col gap-3 bg-background p-4" : "min-w-0 space-y-3"}
      >
        <ConsoleToolbar>
          <strong className="text-sm break-all">{workflowName(flow.id)}</strong>
          <span title={flow.revision} className="text-xs break-all text-muted-foreground">
            {revisionLabel(flow.revision)} · {flow.nodes.length} 个节点 · {flow.edges.length} 条条件
          </span>
          <div className="ml-auto flex items-center gap-2">
            <Button
              variant="outline"
              size="icon-sm"
              aria-label="缩小"
              disabled={zoom <= 0.5}
              onClick={() => resize(zoom - 0.25)}
            >
              <Minus />
            </Button>
            <span className="text-xs tabular-nums">{Math.round(zoom * 100)}%</span>
            <Button
              variant="outline"
              size="icon-sm"
              aria-label="放大"
              disabled={zoom >= 4}
              onClick={() => resize(zoom + 0.25)}
            >
              <Plus />
            </Button>
            <Button variant="outline" size="icon-sm" aria-label="重置缩放" onClick={() => resize(1)}>
              <Scan />
            </Button>
            <Button
              variant="outline"
              size="icon-sm"
              aria-label={full ? "退出全屏" : "全屏"}
              onClick={() => expand(!full)}
            >
              {full ? <Minimize /> : <Maximize />}
            </Button>
          </div>
        </ConsoleToolbar>
        {current && (
          <ConsoleToolbar>
            <Button size="sm" variant="outline" disabled={!index} onClick={() => jump(index - 1)}>
              上一步
            </Button>
            <NativeSelect aria-label="回放阶段" value={index} onChange={(e) => jump(Number(e.target.value))}>
              {executions.map((execution, i) => (
                <option key={execution.execution_id} value={i}>
                  {i + 1}/{executions.length} ·{" "}
                  {flow.nodes.find((n) => n.id === execution.node_id)?.name ?? execution.node_id} · 激活{" "}
                  {execution.activation_index} · {stateName(execution.state)}
                </option>
              ))}
            </NativeSelect>
            <Button
              size="sm"
              variant="outline"
              disabled={index === executions.length - 1}
              onClick={() => jump(index + 1)}
            >
              下一步
            </Button>
            <Button size="sm" variant="link" onClick={() => select(current.node_id)}>
              节点契约
            </Button>
          </ConsoleToolbar>
        )}
        {detail && current && (
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            <span>
              当前节点 · 已回放 {activations.length} 次激活 · 已记录耗时{" "}
              {seconds.length ? seconds.reduce((total, value) => total + value, 0).toFixed(1) + "s" : "—"}（
              {seconds.length}/{calls.length} 次尝试）
            </span>
            {detail.run.issue_number &&
              [
                ["logs", invocation ? "本次调用日志" : "任务日志"],
                ["evidence", "交付证据"],
                ["cost", "任务成本"],
              ].map(([panel, label]) => (
                <Link
                  key={panel}
                  className="text-primary hover:underline"
                  href={{
                    pathname: "/app/dashboard/",
                    query: {
                      task: detail.run.repository_id + "#" + detail.run.issue_number,
                      panel,
                      ...(panel === "logs" && invocation ? { invocation } : {}),
                    },
                  }}
                >
                  {label} ↗
                </Link>
              ))}
          </div>
        )}
        <div
          ref={viewport}
          onDoubleClick={(event) => {
            if (!(event.target as Element).closest(".graph-block")) resize(zoom === 1 ? 1.5 : 1)
          }}
          className={
            "workflow-board min-w-0 overflow-auto rounded-lg border bg-muted/40 " +
            (full ? "flex-1" : "max-h-[70dvh]")
          }
          onPointerDown={(e) => {
            if (e.button !== 0 || e.pointerType === "touch" || (e.target as Element).closest(".graph-block"))
              return
            const box = e.currentTarget
            box.setPointerCapture(e.pointerId)
            drag.current = [e.clientX + box.scrollLeft, e.clientY + box.scrollTop]
          }}
          onPointerMove={(e) => {
            if (drag.current)
              e.currentTarget.scrollTo(drag.current[0] - e.clientX, drag.current[1] - e.clientY)
          }}
          onLostPointerCapture={() => (drag.current = null)}
        >
          <div
            style={{ width: zoom * 100 + "%", "--board-scale": zoom } as CSSProperties}
            className="mx-auto"
          >
            <WorkflowDiagram flow={flow} open={select} replay={replay} />
          </div>
        </div>
        {detail && (
          <p className="text-xs text-muted-foreground">
            {current ? "按激活顺序回放，灰色节点尚未回放或没有记录。" : "该运行暂无节点激活记录。"}{" "}
            图中使用启动时冻结的定义。
          </p>
        )}
      </section>
      {detail && current && (
        <LinkedInvocations
          calls={calls
            .filter((c) => c.execution_id === current.execution_id)
            .flatMap((c) => linkedInvocations(detail, c))}
        />
      )}
      {detail && current && <WorkflowExecutions runDetail={detail} selectedId={current.execution_id} />}
      <WorkflowNodeDetail
        open={!!node}
        node={node ?? null}
        definition={flow}
        capability={capabilities.find((c) => c.id === node?.capability) ?? null}
        onOpenChange={(open) => {
          if (!open) select("")
        }}
        onSelect={select}
        repoId={repo}
      />
    </>
  )
}
