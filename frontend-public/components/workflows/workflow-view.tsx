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
import type { WorkflowDefinitionEntry, WorkflowDefinitionView, WorkflowCapabilityEntry, WorkflowRunDetail } from "@/lib/api/types"
import { WorkflowDiagram, transitionKey, type DiagramBranch, type Playback } from "./workflow-diagram"
import { phases, readBranches, replaySteps } from "./replay-steps"
import { useResource, flowKey, revisionLabel, stateName, workflowName } from "./workflow-data"
import { ReplayControls } from "./replay-controls"
import "./workflow-view.css"

type ViewProps = {
  flow: WorkflowDefinitionView
  capabilities: WorkflowCapabilityEntry[]
  selected: string
  select: (node: string) => void
  focusCurrent?: boolean
  initialExecution?: string | null
  openRun?: (id: string) => void
  directory?: WorkflowDefinitionView[]
  openFlow?: (key: string) => void
  detail?: WorkflowRunDetail
  repo: string
  source?: WorkflowDefinitionEntry["source"]
  onSaved?: (definition: WorkflowDefinitionView) => void
  onChanged?: () => void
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
  focusCurrent,
  repo,
  source,
  onSaved,
  onChanged,
}: ViewProps) {
  const [position, setPosition] = useState<number | null>(null)
  const [contract, setContract] = useState("")
  const issue = detail?.run.display_issue_number ?? detail?.run.issue_number
  const parent =
    detail?.run.selection_source === "builtin_default" && detail.run.trigger_inputs?.parent_run_id
  const isDelivery = flowKey(flow) === "system:delivery" || (!!detail && flowKey(flow) === "system:blocked")
  const idsToRead = isDelivery
    ? (detail?.children
        ?.filter((child) => Object.values(phases).includes(child.workflow_id))
        .map((child) => child.run_id) ?? [])
    : []
  const resource = useResource(readBranches, JSON.stringify(idsToRead))
  const children = resource?.value ?? []
  const loading = idsToRead.length > 0 && !resource
  const directParent =
    initialExecution &&
    detail?.executions.some((step) => step.execution_id === initialExecution && phases[step.node_id])
  const entries = detail ? replaySteps(detail, children, directParent ? initialExecution : null) : []
  const target = entries.findIndex(({ step }) => step.execution_id === initialExecution)
  const running = entries.findIndex(({ step }) => step.state === "running")
  const index = Math.min(
    position ?? (target >= 0 ? target : running >= 0 ? running : entries.length - 1),
    entries.length - 1
  )
  const entry = entries[index]
  const current = entry?.step
  const owner = entry?.owner
  // 仅替换画布文案，版本对比和节点契约保留原始冻结定义。
  const displayFlow = isDelivery
    ? {
        ...flow,
        nodes: flow.nodes.map((node) =>
          phases[node.id] ? { ...node, name: workflowName("system:" + phases[node.id]) } : node
        ),
      }
    : flow
  const [expanded, setExpanded] = useState<string[]>(() =>
    detail && !initialExecution && isDelivery
      ? Object.keys(phases).filter((id) =>
          detail?.children?.some((child) => child.workflow_id === phases[id])
        )
      : []
  )
  /** 跳转到本次激活并展开对应的子图。 */
  function jump(next: number) {
    const destination = entries[next]
    if (!destination) return
    setPosition(next)
    setContract("")
    if (destination.branch)
      setExpanded((previous) =>
        previous.includes(destination.branch) ? previous : [...previous, destination.branch]
      )
  }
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
            snapshots={children}
            cursor={entries
              .slice(0, index + 1)
              .reverse()
              .find((step) => step.branch === id)}
            navigate={(runId, local) =>
              jump(entries.findIndex((step) => step.owner.run.run_id === runId && step.localIndex === local))
            }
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
  const contractFlow = contract && owner ? owner.run.frozen_definition : flow
  const node = contractFlow.nodes.find((n) => n.id === (contract || selected))
  const located = useRef("")
  useEffect(() => {
    const board = viewport.current
    if (
      !board ||
      loading ||
      !current ||
      (!focusCurrent && !entry.branch && position === null) ||
      located.current === current.execution_id
    )
      return
    const target = entry.branch
      ? board.querySelector(
          '.inline-flow[data-branch="' + CSS.escape(entry.branch) + '"] [aria-current="step"]'
        )
      : board.querySelector('[aria-current="step"]:not(.inline-flow *)')
    if (!target) return
    located.current = current.execution_id
    const bounds = board.getBoundingClientRect()
    const rect = target.getBoundingClientRect()
    board.scrollBy({
      left: rect.left + rect.width / 2 - bounds.left - bounds.width / 2,
      top: rect.top + rect.height / 2 - bounds.top - bounds.height / 2,
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
    })
  }, [focusCurrent, current, entry?.branch, expanded, position, loading])
  const calls = owner?.attempts.filter((call) => call.execution_id === current?.execution_id) ?? []
  const activations = owner?.executions.slice(0, entry.localIndex + 1)
    .filter((step) => step.node_id === current?.node_id) ?? []
  const observed = new Set(activations.map((step) => step.execution_id))
  const durations = owner?.attempts.filter((call) => observed.has(call.execution_id)).flatMap((call) => {
    const duration = call.finished_at ? Date.parse(call.finished_at) - Date.parse(call.started_at) : NaN
    return duration >= 0 ? [{ id: call.execution_id, seconds: duration / 1000 }] : []
  }) ?? []
  const seconds = durations.filter((attempt) => attempt.id === current?.execution_id).map((attempt) => attempt.seconds)
  const invocation = legacyInvocation(
    calls
      .filter((call) => call.execution_id === current?.execution_id && call.invocation_id)
      .sort((a, b) => b.attempt_index - a.attempt_index)[0]?.invocation_id
  )
  const replay =
    detail && entry
      ? playbackAt(detail, entry.rootIndex, (rootIndex) =>
          jump(entries.findIndex((step) => step.rootIndex === rootIndex))
        )
      : undefined
  useEffect(() => {
    const escape = (event: KeyboardEvent) => {
      if (
        event.key === "Escape" &&
        !selected &&
        !contract &&
        !document.querySelector('[role="dialog"], select:focus')
      )
        expand(false)
    }
    window.addEventListener("keydown", escape)
    return () => window.removeEventListener("keydown", escape)
  }, [selected, contract])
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
        {loading && <p role="status">正在读取子流程步骤…</p>}
        {!loading && children.length < idsToRead.length && (
          <p role="alert">部分子流程读取失败，回放可能不完整，请刷新重试。</p>
        )}
        {current && !loading && (
          <ReplayControls
            entries={entries}
            index={index}
            full={full}
            jump={jump}
            contract={() => (entry.branch ? setContract(current.node_id) : select(current.node_id))}
            duration={
              seconds.length
                ? seconds.reduce((total, value) => total + value, 0).toFixed(1) + "s"
                : "耗时未记录"
            }
          />
        )}
        {owner && current && !loading && (
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            {activations.length > 1 && (
              <span>已回放 {activations.length} 次激活 · 累计耗时 {durations.length ? durations.reduce((sum, attempt) => sum + attempt.seconds, 0).toFixed(1) + "s" : "—"}</span>
            )}
            <span>
              {seconds.length}/{calls.length} 次尝试已记录耗时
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
                      task: owner.run.repository_id + "#" + issue,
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
        {!full && owner && current && !loading && (
          <LinkedInvocations
            calls={calls
              .filter((c) => c.execution_id === current.execution_id)
              .flatMap((c) => linkedInvocations(owner, c))}
          />
        )}
        {!full && owner && current && !loading && (
          <WorkflowExecutions runDetail={owner} selectedId={current.execution_id} onChanged={onChanged} />
        )}
      </section>
      <WorkflowNodeDetail
        open={!!node}
        node={node ?? null}
        definition={contractFlow}
        capability={capabilities.find((c) => c.id === node?.capability) ?? null}
        onOpenChange={(open) => {
          if (!open) {
            setContract("")
            select("")
          }
        }}
        onSelect={contract ? setContract : select}
        repoId={repo}
        definitionSource={detail ? undefined : source}
        onSaved={detail ? undefined : onSaved}
      />
    </>
  )
}

/** 子图在主画布内独立选中节点，不覆盖主图路由、缩放或回放位置。 */
function InlineFlow({
  snapshots,
  cursor,
  navigate,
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
  snapshots: WorkflowRunDetail[]
  cursor?: ReturnType<typeof replaySteps>[number]
  navigate: (runId: string, local: number) => void
  runs: NonNullable<WorkflowRunDetail["children"]>
  close: () => void
  childId: string
}) {
  const runId = cursor?.owner.run.run_id ?? runs[0]?.run_id
  const detail = snapshots.find((snapshot) => snapshot.run.run_id === runId)
  const flow = runId ? detail?.run.frozen_definition : definition
  const [selected, select] = useState("")
  const node = flow?.nodes.find((n) => n.id === selected)
  const replay =
    detail && cursor
      ? playbackAt(detail, cursor.localIndex, (i) => navigate(detail.run.run_id, i))
      : undefined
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
                navigate(event.target.value, 0)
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
          {!flow && <span role="status">{"正在读取子流程…"}</span>}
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
                replay.jump(index)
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
