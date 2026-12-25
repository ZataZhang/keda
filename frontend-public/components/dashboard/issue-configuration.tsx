"use client"

import { useEffect, useState } from "react"
import { fetchLaunchOptions } from "@/lib/api/console"
import { fetchPrdAgentOverrides } from "@/lib/api/lifecycleAgents"
import {
  fetchWorkflowDefinitions,
  fetchWorkflowRunDetail,
} from "@/lib/api/workflows"
import type {
  LifecycleSettingsView,
  PrdAgentOverrideView,
  RunInvocationDetailEntry,
  RuntimeTaskEntry,
  WorkflowDefinitionView,
  WorkflowNodeDefinition,
  WorkflowRunDetail,
} from "@/lib/api/types"
import { describeCall } from "@/lib/invocation-summary"
import { isQueuedRuntimeTask } from "@/lib/runtime-task"
import { describeNode, fetchScope } from "../workflows/node-configuration"
import { phases, readBranches } from "../workflows/replay-steps"
import {
  flowKey,
  stateName,
  useResource,
  workflowName,
} from "../workflows/workflow-data"
import { useTaskInvocations } from "./runtime-task-run"

type Group = { flow: WorkflowDefinitionView; detail?: WorkflowRunDetail }
type Context = {
  settings: LifecycleSettingsView
  prd?: PrdAgentOverrideView
  implementation?: Record<string, unknown> | null
  once?: WorkflowRunDetail["run"]["explicit_invocation_overrides"]
}

/** 从子运行返回所属主图，按冻结定义展开，未启动的交付子图才使用目录版本。 */
async function loadPlan(key?: string) {
  const [repo, issue, id]: [string, number, string] = JSON.parse(key!)
  const selected = id ? await fetchWorkflowRunDetail(id) : undefined
  const parent = selected?.run.trigger_inputs?.parent_run_id
  const root = parent ? await fetchWorkflowRunDetail(parent) : selected
  if (
    root &&
    (root.run.repository_id !== repo ||
      (root.run.issue_number ?? root.run.display_issue_number) !== issue)
  )
    throw new Error("工作流与工单不匹配")
  const ids = root?.children?.map((child) => child.run_id) ?? []
  const [branches, directory, defaults] = await Promise.all([
    readBranches(JSON.stringify(ids)),
    fetchWorkflowDefinitions(repo, true).catch(() => undefined),
    root ? undefined : fetchLaunchOptions(repo),
  ])
  const definitions = directory?.map((entry) => entry.definition) ?? []
  const flow =
    root?.run.frozen_definition ??
    definitions.find(
      (definition) =>
        flowKey(definition) ===
        (defaults?.default_workflow_id || "system:delivery")
    )
  if (!flow) throw new Error("没有可用的工作流定义")
  const groups: Group[] = [{ flow, detail: root }]
  const missing = new Set<string>()
  for (const node of flow.nodes) {
    if (!node.capability.startsWith("delivery.") || !phases[node.id]) continue
    const childId = phases[node.id]
    if (flow.id === childId) continue
    if (branches.some((child) => child.run.workflow_id === childId)) continue
    const preview = definitions.find(
      (definition) => flowKey(definition) === "system:" + childId
    )
    if (preview) groups.push({ flow: preview })
    else missing.add(childId)
  }
  for (const detail of branches)
    groups.push({ flow: detail.run.frozen_definition, detail })
  const order = flow.nodes.map((node) => phases[node.id])
  groups.sort((a, b) => order.indexOf(a.flow.id) - order.indexOf(b.flow.id))
  return {
    groups,
    root,
    incomplete: missing.size > 0 || branches.length !== ids.length,
  }
}

/** 仅为关联的 PRD 载入覆盖，仓库和路径共同隔离请求。 */
function readPrd(key?: string) {
  if (!key) return Promise.resolve(undefined)
  const [repoId, prdPath] = JSON.parse(key)
  return fetchPrdAgentOverrides({ repoId, prdPath })
}

/** 无尝试快照时按节点预设、PRD 与本次启动信息补充仓库预览。 */
function previewNode(node: WorkflowNodeDefinition, context: Context) {
  const { settings, prd, once } = context
  const base = describeNode(node, settings)
  const role = base.role
  if (!role || node.parameters.preset || node.parameters.agent) return base
  const stage = settings.lifecycles.find((stage) => stage.key === role)
  const follows =
    stage?.follows_implementation &&
    !prd?.preset_overrides?.[role] &&
    !prd?.overrides[role]
  const inherited = context.implementation
  if (follows && inherited && typeof inherited.agent === "string") {
    return {
      role,
      agent: inherited.agent,
      model: inherited.model,
      effort: inherited.reasoning_effort,
      binding: "继承本次实现配置",
    }
  }
  const sourceRole = follows ? "implementation" : role
  const launch = sourceRole === "implementation" ? once : undefined
  const name = prd?.preset_overrides?.[sourceRole] || launch?.preset
  const preset = name && settings.presets.find((entry) => entry.name === name)
  const single = !prd?.preset_overrides?.[sourceRole] && launch
  const frozen = single && single.resolved_preset
  const explicit =
    launch?.agent ||
    (!name && !frozen && !stage?.preset_name && prd?.overrides[sourceRole])
  if (!name && !explicit && !frozen) return base
  const configured =
    frozen ||
    preset ||
    (name ? undefined : { ...base, reasoning_effort: base.effort })
  const changed = explicit && explicit !== configured?.agent
  return {
    role,
    agent: explicit || configured?.agent,
    model: changed ? null : (single && single.model) || configured?.model,
    effort: changed
      ? null
      : (single && single.reasoning_effort) || configured?.reasoning_effort,
    binding: [
      single && (single.agent || single.preset || frozen) ? "单次指定" : "PRD",
      name,
      name && !configured && "预设缺失",
    ]
      .filter(Boolean)
      .join(" · "),
  }
}

/** 保留下发与上报的差异，重试与回退只认账本事实。 */
function CallRecord({ call }: { call: RunInvocationDetailEntry }) {
  const fallback = call.retry_reason === "executor_fallback"
  return (
    <div className="space-y-1">
      <span className="font-medium">{call.executor}</span>
      {fallback ? (
        <span className="ml-2 text-amber-700 dark:text-amber-400">
          执行器回退
        </span>
      ) : call.retry_of ? (
        " · 重试"
      ) : null}
      <p>
        {call.reported_model ? "上报 " : ""}
        {describeCall(call).caption || "模型未记录"}
      </p>
      {call.reported_model &&
        call.requested_model &&
        call.requested_model !== call.reported_model && (
          <p className="text-muted-foreground">下发 {call.requested_model}</p>
        )}
    </div>
  )
}

/** 同一运行内按节点归集多次调用，不跨子图合并同名节点。 */
function NodeGroup({
  group,
  context,
  extra,
}: {
  group: Group
  context?: Context
  extra: RunInvocationDetailEntry[]
}) {
  const { flow, detail } = group
  const calls = [
    ...new Map(
      [...(detail?.invocations ?? []), ...extra].map((call) => [
        call.invocation_id,
        call,
      ])
    ).values(),
  ]
  const nodes = flow.nodes.flatMap((node) => {
    if (
      flow.id === "delivery" &&
      node.capability.startsWith("delivery.") &&
      phases[node.id]
    )
      return []
    const executions =
      detail?.executions.filter((step) => step.node_id === node.id) ?? []
    const attempts =
      detail?.attempts.filter((attempt) =>
        executions.some((step) => step.execution_id === attempt.execution_id)
      ) ?? []
    const linked = calls.filter(
      (call) => call.node_identity?.node_id === node.id
    )
    const snapshot = attempts
      .filter((attempt) => attempt.effective_agent_config)
      .at(-1)?.effective_agent_config
    const preview = context && previewNode(node, context)
    if (node.kind !== "agent" && !linked.length && !snapshot && !preview?.role)
      return []
    const preset = snapshot?.preset_name || snapshot?.preset
    const origin = new Map([
      ["lifecycle_resolution", "生命周期配置"],
      ["node_parameter", "节点指定"],
      ["previous_implementation", "继承实现"],
      ["generated_content.target", "内容目标"],
    ]).get(String(snapshot?.source))
    const config = snapshot
      ? {
          agent: snapshot.agent,
          model: snapshot.model,
          effort: snapshot.reasoning_effort,
          binding:
            preset === "__cli_preset__"
              ? "单次指定"
              : [origin, preset]
                  .filter((value) => typeof value === "string")
                  .join(" · ") || snapshot.source,
        }
      : preview
    const state = executions.at(-1)?.state
    return [
      <div
        key={node.id}
        className="grid grid-cols-2 gap-3 py-3 @[32rem]:grid-cols-[1fr_1.3fr_1.3fr]"
      >
        <div className="col-span-full @[32rem]:col-span-1">
          <p className="font-medium">{node.name}</p>
          <p className="mt-1 text-muted-foreground">
            {state
              ? stateName(state)
              : linked.length
                ? "有调用记录"
                : "尚无执行记录"}
          </p>
        </div>
        <div className="space-y-1">
          <p className="text-muted-foreground">
            {snapshot ? "尝试快照" : "配置预览"}
          </p>
          <p>
            {[config?.agent, config?.model, config?.effort]
              .filter((value) => typeof value === "string" && value)
              .join(" · ") || "未记录"}
          </p>
          <p className="text-muted-foreground">
            {typeof config?.binding === "string"
              ? config.binding
              : "来源未记录"}
          </p>
        </div>
        <div className="space-y-2">
          <p className="text-muted-foreground">
            实际调用{linked.length > 1 && " × " + linked.length}
          </p>
          {linked.length
            ? linked.map((call) => (
                <CallRecord key={call.invocation_id} call={call} />
              ))
            : "暂无记录"}
        </div>
      </div>,
    ]
  })
  if (!nodes.length) return null
  return (
    <section>
      <h3 className="rounded-md bg-muted px-3 py-2 text-sm font-medium">
        {workflowName(flowKey(flow))}
      </h3>
      <div className="divide-y px-2">{nodes}</div>
    </section>
  )
}

/** 按工单与运行隔离详情，队列中的新轮次不借用旧调用。 */
export function IssueConfiguration({
  task,
  historical,
}: {
  task: RuntimeTaskEntry
  historical: boolean
}) {
  const repo = task.repo_id
  const queued = isQueuedRuntimeTask(task)
  const id =
    !queued && task.invocation_run_id?.startsWith("workflow:")
      ? task.invocation_run_id.slice(9)
      : ""
  const [tick, refresh] = useState(0)
  useEffect(() => {
    if (historical || !id) return
    const timer = window.setInterval(() => refresh((value) => value + 1), 15000)
    return () => window.clearInterval(timer)
  }, [historical, id])
  const plan = useResource(
    loadPlan,
    JSON.stringify([repo, task.issue_number, id]),
    tick,
    true
  )
  const settings = useResource(fetchScope, repo)
  const prd = useResource(
    readPrd,
    task.prd_path ? JSON.stringify([repo, task.prd_path]) : undefined
  )
  const legacy = useTaskInvocations(task, historical, !queued && !id)
  const calls = legacy.invocations ?? []
  const groups = plan?.value?.groups ?? []
  const context = settings?.value && {
    settings: settings.value,
    implementation: groups
      .flatMap((group) => group.detail?.attempts ?? [])
      .map((attempt) => attempt.effective_agent_config)
      .filter((config) => config?.role === "implementation")
      .at(-1),
    prd: prd?.value,
    once: plan?.value?.root?.run.explicit_invocation_overrides,
  }
  const unmatched = [
    ...calls,
    ...groups.flatMap((group) => group.detail?.invocations ?? []),
  ].filter(
    (call) =>
      !groups.some(
        ({ flow, detail }) =>
          (detail
            ? call.node_identity?.workflow_run_id === detail.run.run_id
            : call.node_identity?.workflow_id === flow.id) &&
          flow.nodes.some((node) => node.id === call.node_identity?.node_id)
      )
  )
  return (
    <div className="@container space-y-4 text-xs [overflow-wrap:anywhere]">
      <p className="text-muted-foreground">
        {id
          ? "已启动节点优先显示最近一次尝试的快照。"
          : "未关联工作流运行，按仓库默认流程预览。"}
        配置预览按当前设置计算，实际调用以执行记录为准。
      </p>
      {!plan && <p>正在读取工作流…</p>}
      {plan?.error && <p role="alert">工作流不可用 · {plan.error}</p>}
      {plan?.value?.incomplete && (
        <p role="alert">部分子流程无法读取，调用记录可能不完整。</p>
      )}
      {settings?.error && <p role="alert">无法读取仓库配置。</p>}
      {(prd?.error || (prd?.value && !prd.value.preset_overrides)) && (
        <p role="alert">PRD 预设不可用，预览可能不完整。</p>
      )}
      {legacy.invocationError && <p role="alert">调用记录读取失败。</p>}
      {plan?.value && (!settings || !prd) && <p>正在读取配置…</p>}
      {settings &&
        prd &&
        groups.map((group) => (
          <NodeGroup
            key={group.detail?.run.run_id ?? flowKey(group.flow)}
            group={group}
            context={context}
            extra={calls.filter(
              (call) => call.node_identity?.workflow_id === group.flow.id
            )}
          />
        ))}
      {unmatched.length > 0 && (
        <section className="space-y-3">
          <h3>未关联节点的调用</h3>
          {unmatched.map((call) => (
            <CallRecord key={call.invocation_id} call={call} />
          ))}
        </section>
      )}
    </div>
  )
}
