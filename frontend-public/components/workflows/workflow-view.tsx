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
import { WorkflowDiagram, transitionKey, type DiagramBranch, type Playback } from "./workflow-diagram"
import { readRun, useResource, flowKey, revisionLabel, stateName, workflowName } from "./workflow-data"
import "./workflow-view.css"

type ViewProps = {
  flow: WorkflowDefinitionView
  capabilities: WorkflowCapabilityEntry[]
  selected: string
  select: (node: string) => void
  initialExecution?: string | null
  openRun?: (id: string) => void
  directory?: WorkflowDefinitionView[]
  openFlow?: (key: string) => void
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
  openRun,
  openFlow,
  directory,
  initialExecution,
  repo,
}: ViewProps) {
  const [position, jump] = useState<number | null>(() => {
    const index = detail?.executions.findIndex((execution) => execution.execution_id === initialExecution)
    return index !== undefined && index >= 0 ? index : null
  })
  const issue = detail?.run.display_issue_number ?? detail?.run.issue_number
  const parent =
    detail?.run.selection_source === "builtin_default" && detail.run.trigger_inputs?.parent_run_id
  const isDelivery = flowKey(flow) === "system:delivery"
  const phases: Record<string, string> = {
    implement: "commit-stages",
    publish: "publication",
    supervise: "pr-supervision",
  }
  // 仅替换画布文案，版本对比和节点契约保留原始冻结定义。
  const displayFlow = isDelivery
    ? {
        ...flow,
        nodes: flow.nodes.map((node) =>
          phases[node.id] ? { ...node, name: workflowName("system:" + phases[node.id]) } : node
        ),
      }
    : flow
  const [expanded, setExpanded] = useState<string[]>([])
  const branchControls = new Map<string, DiagramBranch>()
  if (isDelivery) {
    for (const [id, childId] of Object.entries(phases)) {
      if (!flow.nodes.some((node) => node.id === id)) continue
      const definition = directory?.find((def) => flowKey(def) === "system:" + childId)
      const runs = detail?.children?.filter((child) => child.workflow_id === childId) ?? []
      if (!definition && !runs.length) continue
      const toggle = () =>
        setExpanded((previous) =>
          previous.includes(id) ? previous.filter((key) => key !== id) : [...previous, id]
        )
      branchControls.set(id, {
        expanded: expanded.includes(id),
        toggle,
        content: (
          <InlineFlow
            definition={definition}
            runs={runs}
            childId={childId}
            close={toggle}
            capabilities={capabilities}
            repo={repo}
            openFlow={openFlow}
            openRun={openRun}
          />
        ),
      })
    }
  }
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
          <strong className="text-sm break-all">{workflowName(flowKey(flow))}</strong>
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
        {parent && openRun && (
          <Button variant="link" size="sm" onClick={() => openRun(parent)}>
            ← 返回主流程
          </Button>
        )}
        {openRun &&
          detail?.children?.map((child) => (
            <div
              key={child.run_id}
              className="flex flex-wrap items-center gap-3 rounded-md border px-3 py-2 text-sm"
            >
              <strong>{workflowName("system:" + child.workflow_id)}</strong>
              <span>{stateName(child.state)}</span>
              {child.node_id && (
                <span>
                  最近阶段 · {child.node_name ?? child.node_id} · 第 {child.activation} 次
                </span>
              )}
              <span className="text-muted-foreground">已完成 {child.completed} 个步骤</span>
              <Button className="ml-auto" size="sm" variant="link" onClick={() => openRun(child.run_id)}>
                打开独立回放 →
              </Button>
            </div>
          ))}
        {current && (
          <ConsoleToolbar>
            <Button size="sm" variant="outline" disabled={!index} onClick={() => jump(index - 1)}>
              上一步
            </Button>
            <NativeSelect aria-label="回放阶段" value={index} onChange={(e) => jump(Number(e.target.value))}>
              {executions.map((execution, i) => (
                <option key={execution.execution_id} value={i}>
                  {i + 1}/{executions.length} ·{" "}
                  {displayFlow.nodes.find((n) => n.id === execution.node_id)?.name ?? execution.node_id} ·
                  激活 {execution.activation_index} · {stateName(execution.state)}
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
            {issue &&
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
                      task: detail.run.repository_id + "#" + issue,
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
            if (!(event.target as Element).closest(".graph-block, button, select"))
              resize(zoom === 1 ? 1.5 : 1)
          }}
          className={
            "workflow-board min-w-0 overflow-auto rounded-lg border bg-muted/40 " +
            (full ? "flex-1" : "max-h-[70dvh]")
          }
          onPointerDown={(e) => {
            if (
              e.button !== 0 ||
              e.pointerType === "touch" ||
              (e.target as Element).closest(".graph-block, button, select")
            )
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
            style={
              {
                width: zoom * 100 + "%",
                "--board-scale": zoom,
              } as CSSProperties
            }
            className={isDelivery ? "delivery-canvas mx-auto" : "mx-auto"}
          >
            <WorkflowDiagram flow={displayFlow} open={select} replay={replay} branches={branchControls} />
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

/** 子图在主画布内独立选中节点，不覆盖主图路由、缩放或回放位置。 */
function InlineFlow({
  definition,
  runs,
  close,
  childId,
  capabilities,
  repo,
  openFlow,
  openRun,
}: Pick<ViewProps, "capabilities" | "repo" | "openFlow" | "openRun"> & {
  definition?: WorkflowDefinitionView
  runs: NonNullable<WorkflowRunDetail["children"]>
  close: () => void
  childId: string
}) {
  const [picked, pick] = useState("")
  const runId = (runs.find((run) => run.run_id === picked) ?? runs.at(-1))?.run_id
  const resource = useResource(readRun, runId)
  const detail = resource?.value
  const flow = runId ? detail?.run.frozen_definition : definition
  const [selected, select] = useState("")
  const [position, jump] = useState<number>()
  const node = flow?.nodes.find((n) => n.id === selected)
  const replay = detail ? playbackAt(detail, position ?? detail.executions.length - 1, jump) : undefined
  return (
    <>
      <foreignObject width={childId === "publication" ? 798 : 1076} height={48}>
        <div className="flex h-full items-center gap-3 px-4 text-base">
          <button
            type="button"
            className="inline-flex cursor-pointer items-center gap-2 font-semibold"
            aria-expanded="true"
            onClick={close}
          >
            <Minus size={16} />
            {workflowName("system:" + childId)}
          </button>
          {flow && (
            <span className="text-sm text-muted-foreground">
              {flow.id} · {flow.nodes.length} 个节点
            </span>
          )}
          {detail && <span>{stateName(detail.run.state)}</span>}
          {runs.length > 1 && (
            <NativeSelect
              aria-label="子运行"
              value={runId}
              onChange={(event) => {
                pick(event.target.value)
                jump(undefined)
                select("")
              }}
            >
              {runs.map((run) => (
                <option key={run.run_id} value={run.run_id}>
                  {run.run_id.slice(0, 8)}
                </option>
              ))}
            </NativeSelect>
          )}
          {!flow && <span role="status">{resource?.error ?? "正在读取子流程…"}</span>}
          {openFlow && flow && (
            <Button size="sm" variant="link" onClick={() => openFlow(flowKey(flow))}>
              单独查看 ↗
            </Button>
          )}
          {openRun && runId && (
            <Button size="sm" variant="link" onClick={() => openRun(runId)}>
              独立回放 ↗
            </Button>
          )}
          <Button size="sm" className="ml-auto" variant="ghost" onClick={close}>
            收起子流程 ↑
          </Button>
        </div>
      </foreignObject>
      {flow && (
        <WorkflowDiagram
          embedded
          flow={flow}
          open={select}
          replay={
            replay && {
              ...replay,
              jump: (index) => {
                jump(index)
                select(replay.steps[index].node)
              },
            }
          }
        />
      )}
      {flow && (
        <WorkflowNodeDetail
          open={!!node}
          node={node ?? null}
          definition={flow}
          capability={capabilities.find((c) => c.id === node?.capability) ?? null}
          repoId={repo}
          onSelect={select}
          onOpenChange={(open) => {
            if (!open) select("")
          }}
        />
      )}
    </>
  )
}
