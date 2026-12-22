import Link from "next/link"
import { fetchLifecycleSettings } from "@/lib/api/lifecycleSettings"
import type { LifecycleSettingsView, WorkflowDefinitionEntry, WorkflowNodeDefinition } from "@/lib/api/types"
import {
  describeFieldSource,
  PRESET_SOURCE_LABELS,
} from "@/components/agent-runner/lifecycle-settings-source-labels"
import { useResource, workflowName } from "./workflow-data"

/** 复用生命周期矩阵的服务端解析结果。 */
export function fetchScope(repo?: string) {
  return fetchLifecycleSettings(repo ? { scope: "repository", repoId: repo } : { scope: "global" })
}

const roles = new Map(
  Object.entries({
    "delivery.implement": "implementation",
    "delivery.verifier": "verifier",
    "delivery.review": "review",
    "delivery.diagnose": "supervisor",
    "runner.repair_pr": "fix",
    "runner.pre_pr_review": "review",
    "runner.delivery_closeout": "closeout",
    "runner.post_pr_supervisor": "supervisor",
    "runner.verifier": "verifier",
    "runner.deliberation": "deliberate",
  })
)

/** 只对生命周期节点应用明确声明的预设与执行器覆盖。专用节点展示对应阶段的默认值。 */
export function describeNode(node: WorkflowNodeDefinition, settings: LifecycleSettingsView) {
  const lifecycle = node.capability === "agent.lifecycle"
  const role = lifecycle ? node.parameters.role : roles.get(node.capability)
  const stage = settings.lifecycles.find((row) => row.key === role)
  const presetName = lifecycle && typeof node.parameters.preset === "string" ? node.parameters.preset : ""
  const explicit = lifecycle && typeof node.parameters.agent === "string" ? node.parameters.agent : ""
  const preset = settings.presets.find((p) => p.name === presetName)
  const base = presetName ? preset?.agent : stage?.effective_agent
  const conflict = !!explicit && base !== explicit
  const source = (value: string | null) => describeFieldSource(value, settings.field_source_vocabulary ?? {})
  const binding = presetName
    ? preset
      ? "工作流预设 · " + (PRESET_SOURCE_LABELS[preset.source] ?? preset.source)
      : "未找到指定预设"
    : stage
      ? source(stage.field_sources.preset || stage.field_sources.agent)
      : "运行时确定"
  const fromPreset = presetName ? "工作流预设" : ""
  const model = presetName ? preset?.model : stage?.model
  const effort = presetName ? preset?.reasoning_effort : stage?.reasoning_effort
  return {
    role: stage?.key,
    agent: explicit || base,
    model: conflict ? null : model,
    effort: conflict ? null : effort,
    binding: [conflict ? "节点指定" : binding, !conflict && (presetName || stage?.preset_name)]
      .filter(Boolean)
      .join(" · "),
    agentSource: explicit ? "节点指定" : fromPreset || (stage && source(stage.field_sources.agent)),
    modelSource: conflict ? "执行器已覆盖" : fromPreset || (stage && source(stage.field_sources.model)),
    effortSource: conflict
      ? "执行器已覆盖"
      : fromPreset || (stage && source(stage.field_sources.reasoning_effort)),
    note:
      node.capability === "runner.deliberation"
        ? "参与者按议事配置决定"
        : !lifecycle
          ? stage
            ? "阶段默认"
            : "依执行上下文决定"
          : stage?.follows_implementation && !presetName && !explicit
            ? "跟随实现者"
            : role === "content_generation" && !presetName
              ? "内容目标可覆盖"
              : stage?.is_inherited && !presetName && !explicit
                ? "继承实现阶段"
                : "",
  }
}

/** 当前仓库的工作流执行阶段与逐字段来源。 */
export function NodeConfiguration({
  repo,
  definitions,
  error,
}: {
  repo: string
  definitions?: WorkflowDefinitionEntry[]
  error?: string
}) {
  const config = useResource(fetchScope, repo)
  if (error || config?.error) return <p role="alert">配置读取失败 · {error || config?.error}</p>
  const settings = config?.value
  if (!settings || !definitions) return <p>正在读取配置…</p>
  const groups = definitions
    .map(({ definition }) => ({
      ...definition,
      nodes: definition.nodes.filter((n) => n.kind === "agent" || roles.has(n.capability)),
    }))
    .filter((group) => group.nodes.length)
  const grid =
    "grid grid-cols-2 gap-3 px-2 py-3 @[42rem]:grid-cols-[1fr_1fr_1fr_0.8fr_1.3fr] text-xs [overflow-wrap:anywhere]"
  return (
    <div className="@container space-y-5">
      <p className="text-xs text-muted-foreground">
        {repo || "全局"} · 当前配置预览。Issue、内容目标和回退可能改变实际调用，历史配置请查运行记录。
      </p>
      {!groups.length && <p className="text-sm">当前范围没有可展示的执行阶段。</p>}
      {groups.map((flow) => (
        <section key={flow.id}>
          <h2 className="mb-2 text-sm font-semibold">{workflowName(flow.id)}</h2>
          <div className="divide-y border-y">
            <div className={grid + " hidden bg-muted/50 text-muted-foreground @[42rem]:grid"}>
              {["执行阶段", "执行器", "模型", "思考强度", "配置来源"].map((name) => (
                <span key={name}>{name}</span>
              ))}
            </div>
            {flow.nodes.map((node) => {
              const row = describeNode(node, settings)
              return (
                <div key={node.id} className={grid}>
                  <Link
                    className="col-span-full font-medium hover:text-primary @[42rem]:col-span-1"
                    href={{
                      pathname: "/app/workflows/",
                      query: { flow: flow.id, node: node.id, repo: repo || undefined },
                    }}
                  >
                    {node.name} ↗
                  </Link>
                  {[
                    ["执行器", row.agent, row.agentSource],
                    ["模型", row.model, row.modelSource],
                    ["思考强度", row.effort, row.effortSource],
                    ["配置来源", row.binding, row.note],
                  ].map(([label, value, source]) => (
                    <div key={label}>
                      <span className="block text-muted-foreground @[42rem]:hidden">{label}</span>
                      {value || "—"}
                      <span className="mt-1 block text-[11px] text-muted-foreground">{source}</span>
                    </div>
                  ))}
                </div>
              )
            })}
          </div>
        </section>
      ))}
    </div>
  )
}
