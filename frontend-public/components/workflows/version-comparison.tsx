"use client"
import { flowKey, runKey, useResource, revisionLabel } from "./workflow-data"
import { fetchWorkflowRunDetail } from "@/lib/api/workflows"
import { formatLocalDateTime } from "@/lib/utils"
import { NativeSelect } from "@/components/ui/native-select"
import { useDirectoryRoute } from "./workflow-directory"
import type { WorkflowDefinitionView, WorkflowRunSummary } from "@/lib/api/types"

/** 按节点与条件比较冻结快照和当前版本。 */
export function Changes({
  current,
  frozen,
  comparison = false,
}: {
  comparison?: boolean
  current: WorkflowDefinitionView
  frozen: WorkflowDefinitionView
}) {
  const changed = new Set([...current.nodes, ...frozen.nodes].map((n) => n.id))
  const before = new Map(frozen.nodes.map((node) => [node.id, node]))
  const after = new Map(current.nodes.map((node) => [node.id, node]))
  const edgeText = (edge: WorkflowDefinitionView["edges"][number]) =>
    [edge.source, edge.on_result, edge.target].join(" → ")
  const oldEdges = new Set(frozen.edges.map(edgeText)),
    newEdges = new Set(current.edges.map(edgeText))
  const changes = [...changed].filter(
    (id) => JSON.stringify(before.get(id)) !== JSON.stringify(after.get(id))
  )
  const added = [...newEdges].filter((edge) => !oldEdges.has(edge)),
    removed = [...oldEdges].filter((edge) => !newEdges.has(edge))
  return (
    <details open={comparison || undefined} className="rounded-md border p-3 text-sm">
      <summary className="cursor-pointer">
        版本对比 · 冻结 {revisionLabel(frozen.revision)} → {comparison ? "目标" : "当前"}{" "}
        {revisionLabel(current.revision)} · {changes.length} 个节点变化，新增 {added.length} 条条件，移除{" "}
        {removed.length} 条条件
      </summary>
      {frozen.trigger !== current.trigger && (
        <p>
          触发条件 · {frozen.trigger} → {current.trigger}
        </p>
      )}
      {frozen.nodes.map((n) => n.id).join() !== current.nodes.map((n) => n.id).join() && (
        <p className="break-all">
          节点顺序 · {frozen.nodes.map((n) => n.id).join(" → ")} /{" "}
          {current.nodes.map((n) => n.id).join(" → ")}
        </p>
      )}
      {changes.map((id) => (
        <details key={id} className="my-2">
          <summary>
            {!before.has(id) ? "新增" : !after.has(id) ? "移除" : "修改"} · {id}
          </summary>
          <pre className="overflow-auto bg-muted p-3 text-xs">
            {JSON.stringify({ 冻结: before.get(id), 目标: after.get(id) }, null, 2)}
          </pre>
        </details>
      ))}
      {added.map((edge) => (
        <p key={edge}>新增 · {edge}</p>
      ))}
      {removed.map((edge) => (
        <p key={edge}>移除 · {edge}</p>
      ))}
    </details>
  )
}

/** 两端独立读取指定运行的冻结定义，避免把不同仓库的同名流程放在一起。 */
async function snapshot(id?: string) {
  return id ? (await fetchWorkflowRunDetail(id)).run.frozen_definition : null
}

/** 以运行快照作为可审计的历史版本来源。 */
export function VersionComparison({
  flow,
  runs,
}: {
  flow: WorkflowDefinitionView
  runs: WorkflowRunSummary[]
}) {
  const { params, update, repo } = useDirectoryRoute()
  const matching = runs.filter(
    (run) => runKey(run) === flowKey(flow) && (!repo || run.repository_id === repo)
  )
  const base = matching.find((run) => run.run_id === params.get("base")) ?? matching[0]
  const targets = matching.filter((run) => run.repository_id === base?.repository_id && run !== base)
  const target = targets.find((run) => run.run_id === params.get("target"))
  const left = useResource(snapshot, base?.run_id)
  const right = useResource(snapshot, target?.run_id)
  const options = (records: WorkflowRunSummary[]) =>
    records.map((run) => (
      <option key={run.run_id} value={run.run_id}>
        {run.repository_id} · {formatLocalDateTime(run.created_at)} · {run.run_id}
      </option>
    ))
  if (!base) return <p className="text-sm text-muted-foreground">近期没有该工作流的冻结快照。</p>
  return (
    <section className="space-y-3 text-sm">
      <div className="grid gap-3 md:grid-cols-2">
        <NativeSelect
          className="w-full min-w-0"
          aria-label="基准快照"
          value={base.run_id}
          onChange={(event) => update({ base: event.target.value, target: "" })}
        >
          {options(matching)}
        </NativeSelect>
        <NativeSelect
          className="w-full min-w-0"
          aria-label="目标版本"
          value={target?.run_id ?? ""}
          onChange={(event) => update({ target: event.target.value })}
        >
          <option value="">当前定义 · {revisionLabel(flow.revision)}</option>
          {options(targets)}
        </NativeSelect>
      </div>
      {left?.error || right?.error ? (
        <p role="alert">{left?.error || right?.error}</p>
      ) : left?.value && right ? (
        <Changes comparison frozen={left.value} current={right.value ?? flow} />
      ) : (
        <p>读取快照中…</p>
      )}
    </section>
  )
}
