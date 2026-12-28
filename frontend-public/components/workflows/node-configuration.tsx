"use client"

import Link from "next/link"
import { type FormEvent, useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { Textarea } from "@/components/ui/textarea"
import { ApiRequestError } from "@/lib/api/client"
import { fetchLifecycleSettings } from "@/lib/api/lifecycleSettings"
import { fetchWorkflowGoalCapabilities, updateWorkflowNode } from "@/lib/api/workflows"
import type {
  LifecycleSettingsView,
  WorkflowDefinitionEntry,
  WorkflowDefinitionView,
  WorkflowGoalCapabilityPreview,
  WorkflowGoalConfiguration,
  WorkflowNodeDefinition,
} from "@/lib/api/types"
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


type GoalMode = WorkflowGoalConfiguration["strategy"] | "single"

const emptyGoal: WorkflowGoalConfiguration = {
  strategy: "auto",
  objective: "",
  expected_outputs: [],
  checks: [],
  max_turns: 4,
  token_budget: 90000,
  no_progress_turns: 2,
}

/** 从冻结节点建立草稿；单次模式也保留未提交内容以便显式返回。 */
function goalDraftFrom(node: WorkflowNodeDefinition): WorkflowGoalConfiguration {
  const configured = node.parameters.goal
  if (!configured || typeof configured !== "object" || Array.isArray(configured)) return { ...emptyGoal }
  return { ...emptyGoal, ...configured } as WorkflowGoalConfiguration
}

/** 校验硬条件的 JSON 形状，服务端仍会执行完整定义校验。 */
function parseGoalChecks(source: string): Record<string, unknown>[] {
  const parsed: unknown = JSON.parse(source || "[]")
  if (
    !Array.isArray(parsed) ||
    parsed.some((check) => !check || typeof check !== "object" || Array.isArray(check))
  ) {
    throw new Error("硬条件必须是 JSON 对象数组。")
  }
  const identifiers = parsed.map((check) => check.id)
  if (identifiers.some((id) => typeof id !== "string" || !id)) {
    throw new Error("每项硬条件都需要非空 id。")
  }
  if (new Set(identifiers).size !== identifiers.length) throw new Error("硬条件 id 不能重复。")
  return parsed as Record<string, unknown>[]
}

/** useResource 的序列化 key 同时隔离仓库、节点、策略和执行器迟到响应。 */
async function loadGoalPreview(key?: string): Promise<WorkflowGoalCapabilityPreview | null> {
  return key ? fetchWorkflowGoalCapabilities(JSON.parse(key)) : null
}

/**
 * 在现有节点侧栏编辑 Goal，保存冲突时保留草稿并提供最新版本对照。
 */
export function GoalConfiguration({
  repoId,
  definition,
  node,
  onSaved,
}: {
  repoId: string
  definition: WorkflowDefinitionView
  node: WorkflowNodeDefinition
  onSaved: (definition: WorkflowDefinitionView) => void
}) {
  const configuredGoal = node.parameters.goal
  const [mode, setMode] = useState<GoalMode>(
    configuredGoal && typeof configuredGoal === "object"
      ? ((configuredGoal as WorkflowGoalConfiguration).strategy ?? "auto")
      : "single",
  )
  const [goalDraft, setGoalDraft] = useState(() => goalDraftFrom(node))
  const [agent, setAgent] = useState(typeof node.parameters.agent === "string" ? node.parameters.agent : "")
  const [outputsText, setOutputsText] = useState(() => goalDraftFrom(node).expected_outputs.join("\n"))
  const [checksText, setChecksText] = useState(() => JSON.stringify(goalDraftFrom(node).checks, null, 2))
  const [expectedRevision, setExpectedRevision] = useState(definition.revision)
  const [latestNode, setLatestNode] = useState<WorkflowNodeDefinition | null>(null)
  const [latestRevision, setLatestRevision] = useState("")
  const [errorMessage, setErrorMessage] = useState("")
  const [notice, setNotice] = useState("")
  const [saving, setSaving] = useState(false)
  const previewKey =
    mode === "single"
      ? ""
      : JSON.stringify({
          repoId,
          workflowId: definition.id,
          nodeId: node.id,
          strategy: mode,
          agent: agent.trim() || undefined,
        })
  const previewResource = useResource(loadGoalPreview, previewKey)
  const preview = previewResource?.value ?? null
  let checksError = ""
  let parsedChecks: Record<string, unknown>[] = []
  if (mode !== "single") {
    try {
      parsedChecks = parseGoalChecks(checksText)
    } catch (error) {
      checksError = error instanceof Error ? error.message : "硬条件格式无效。"
    }
  }
  const objectiveMissing = mode !== "single" && !goalDraft.objective.trim()
  const completionMissing =
    mode !== "single" && !outputsText.trim() && parsedChecks.length === 0
  const saveDisabled =
    saving ||
    !!checksError ||
    objectiveMissing ||
    completionMissing ||
    (mode !== "single" && (!preview || !preview.can_save))

  /** 只更新草稿，不在点击保存前改变运行或定义。 */
  function updateGoal<Key extends keyof WorkflowGoalConfiguration>(
    key: Key,
    value: WorkflowGoalConfiguration[Key],
  ) {
    setGoalDraft((previous) => ({ ...previous, [key]: value }))
    setNotice("")
  }

  /** 添加一条可删除的文件硬条件，已有 JSON 保持不变。 */
  function addCheck() {
    try {
      const checks = parseGoalChecks(checksText)
      checks.push({
        id: `file-${checks.length + 1}`,
        type: "file",
        path: "reports/weekly.md",
        rule: "changed_nonempty",
      })
      setChecksText(JSON.stringify(checks, null, 2))
    } catch {
      setErrorMessage("请先修正硬条件 JSON，再添加新条件。")
    }
  }

  /** 按稳定数组位置删除条件，并保留其他未知兼容字段。 */
  function removeCheck(index: number) {
    const checks = parseGoalChecks(checksText)
    checks.splice(index, 1)
    setChecksText(JSON.stringify(checks, null, 2))
  }

  /** 通过真实 PATCH 保存；409 只展示差异，不覆盖任何草稿字段。 */
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (saveDisabled) return
    setSaving(true)
    setErrorMessage("")
    setNotice("")
    setLatestNode(null)
    const parameters = { ...node.parameters }
    if (agent.trim()) parameters.agent = agent.trim()
    else delete parameters.agent
    if (mode === "single") delete parameters.goal
    else {
      parameters.goal = {
        ...goalDraft,
        strategy: mode,
        objective: goalDraft.objective.trim(),
        expected_outputs: outputsText.split("\n").map((line) => line.trim()).filter(Boolean),
        checks: parsedChecks,
      }
    }
    try {
      const saved = await updateWorkflowNode({
        repoId,
        workflowId: definition.id,
        nodeId: node.id,
        expectedRevision,
        node: { ...node, parameters },
      })
      setExpectedRevision(saved.definition.revision)
      setNotice(`已保存新版本 ${saved.definition.revision.slice(0, 12)}，只影响新运行。`)
      onSaved(saved.definition)
    } catch (error) {
      if (error instanceof ApiRequestError && error.status === 409) {
        const conflict = error.payload as {
          detail?: string
          current?: { definition?: WorkflowDefinitionView }
        }
        const currentNode = conflict.current?.definition?.nodes.find((candidate) => candidate.id === node.id)
        setLatestNode(currentNode ?? null)
        setLatestRevision(conflict.current?.definition?.revision ?? "")
        setErrorMessage(`${conflict.detail ?? "版本冲突"} 草稿已保留，未覆盖服务端新版本。`)
      } else {
        setErrorMessage(error instanceof Error ? error.message : "保存失败，草稿已保留。")
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <section aria-label="目标配置" className="space-y-3 rounded-md border p-3">
      <div>
        <h4 className="font-medium">目标配置</h4>
        <p className="mt-1 text-xs text-muted-foreground">
          保存只影响新运行。自动策略仅预览，实际驱动与停止原因以运行记录为准。
        </p>
      </div>
      <form className="space-y-3" onSubmit={save}>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span>执行方式</span>
            <NativeSelect
              aria-label="目标策略"
              value={mode}
              onChange={(event) => {
                setMode(event.target.value as GoalMode)
                setErrorMessage("")
                setNotice("")
              }}
            >
              <option value="single">单次</option>
              <option value="auto">自动</option>
              <option value="native">仅原生</option>
              <option value="managed">仅托管</option>
            </NativeSelect>
          </label>
          <label className="space-y-1 text-xs">
            <span>执行器（留空则继承）</span>
            <Input
              aria-label="Goal 执行器"
              value={agent}
              onChange={(event) => setAgent(event.target.value)}
              placeholder="codex / dsh / claude"
            />
          </label>
        </div>
        {mode !== "single" && (
          <>
            <label className="block space-y-1 text-xs">
              <span>目标</span>
              <Textarea
                aria-label="目标说明"
                required
                rows={3}
                value={goalDraft.objective}
                onChange={(event) => updateGoal("objective", event.target.value)}
                placeholder="例如：按本周合并记录写周报，列出来源。"
              />
            </label>
            <label className="block space-y-1 text-xs">
              <span>预期产物（每行一个仓库相对路径）</span>
              <Textarea
                aria-label="预期产物"
                rows={2}
                value={outputsText}
                onChange={(event) => setOutputsText(event.target.value)}
                placeholder="reports/weekly.md"
              />
            </label>
            <div className="grid grid-cols-3 gap-2">
              <label className="space-y-1 text-xs">
                <span>最大轮次</span>
                <Input
                  aria-label="最大轮次"
                  type="number"
                  min={1}
                  max={20}
                  value={goalDraft.max_turns}
                  onChange={(event) => updateGoal("max_turns", Number(event.target.value))}
                />
              </label>
              <label className="space-y-1 text-xs">
                <span>Token 额度</span>
                <Input
                  aria-label="Token 额度"
                  type="number"
                  min={1}
                  value={goalDraft.token_budget}
                  onChange={(event) => updateGoal("token_budget", Number(event.target.value))}
                />
              </label>
              <label className="space-y-1 text-xs">
                <span>空转上限</span>
                <Input
                  aria-label="空转上限"
                  type="number"
                  min={1}
                  value={goalDraft.no_progress_turns}
                  onChange={(event) => updateGoal("no_progress_turns", Number(event.target.value))}
                />
              </label>
            </div>
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium">完成硬条件</span>
                <Button type="button" size="sm" variant="outline" onClick={addCheck}>
                  添加文件条件
                </Button>
              </div>
              <Textarea
                aria-label="硬条件 JSON"
                rows={5}
                className="font-mono text-xs"
                value={checksText}
                onChange={(event) => setChecksText(event.target.value)}
              />
              {checksError ? (
                <p role="alert" className="text-xs text-destructive">{checksError}</p>
              ) : (
                <ul aria-label="硬条件只读摘要" className="space-y-1 text-xs text-muted-foreground">
                  {parsedChecks.map((check, index) => (
                    <li key={`${String(check.id)}-${index}`} className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 break-all">
                        {String(check.id)} · {String(check.type)} · {String(check.path ?? check.check_id ?? check.rule ?? "按类型校验")}
                      </span>
                      <Button type="button" size="sm" variant="ghost" onClick={() => removeCheck(index)}>
                        删除
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div aria-live="polite" className="space-y-2 rounded-md bg-muted/50 p-3 text-xs">
              {!previewResource && <p>正在按真实执行器、profile、入口和版本读取能力…</p>}
              {previewResource?.error && <p role="alert">能力读取失败 · {previewResource.error}</p>}
              {preview && (
                <>
                  <p>
                    实际配置：{String(preview.effective_agent_config.agent ?? "—")} ·
                    模型 {String(preview.effective_agent_config.model ?? "—")}
                  </p>
                  <p className={preview.can_save ? "text-emerald-700 dark:text-emerald-300" : "text-destructive"}>
                    {preview.selection_reason}
                  </p>
                  {Object.entries(preview.capabilities).map(([driver, capability]) => (
                    <p key={driver} className="break-words text-muted-foreground">
                      {driver} · {capability.status} · 版本 {capability.actual_version ?? "未确认"} · {capability.reason}
                    </p>
                  ))}
                </>
              )}
            </div>
          </>
        )}
        {objectiveMissing && <p className="text-xs text-destructive">请填写目标说明。</p>}
        {completionMissing && <p className="text-xs text-destructive">至少添加一个预期产物或硬条件。</p>}
        {errorMessage && <p role="alert" className="text-xs text-destructive">{errorMessage}</p>}
        {latestNode && (
          <div className="space-y-2 rounded-md border border-amber-300 p-3 text-xs dark:border-amber-800">
            <p>服务端最新 revision：{latestRevision}</p>
            <details>
              <summary className="cursor-pointer">对照最新节点与当前草稿</summary>
              <pre className="mt-2 overflow-x-auto rounded bg-muted p-2">{JSON.stringify(latestNode, null, 2)}</pre>
            </details>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setExpectedRevision(latestRevision)
                setNotice("已采用最新 revision；所有草稿字段保持不变，可继续对照后保存。")
              }}
            >
              保留草稿并采用最新版本
            </Button>
          </div>
        )}
        {notice && <p role="status" className="text-xs text-emerald-700 dark:text-emerald-300">{notice}</p>}
        <Button type="submit" disabled={saveDisabled}>
          {saving ? "保存中…" : "保存新版本"}
        </Button>
      </form>
    </section>
  )
}
