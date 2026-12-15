"use client"

import { CapabilityUsage } from "@/components/workflows/capability-usage"
import Link from "next/link"
import { includesTerms } from "@/lib/console-search"
import { workflowName } from "@/components/workflows/workflow-data"
import { Input } from "@/components/ui/input"
import { useState } from "react"

import type { BadgeVariant } from "@/components/ui/badge"
import { GitBranch, Bot, Wrench, Clock3, Table2, LayoutGrid, ArrowUpRight } from "lucide-react"
import { recoveryLabel } from "@/components/workflows/capability-recovery"
import { consoleTabClassName } from "@/components/layout/console-page"
import { Button } from "@/components/ui/button"
import { ConsoleToolbar } from "@/components/layout/console-page"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import type { WorkflowCapabilityEntry, WorkflowDefinitionEntry } from "@/lib/api/types"
import { WORKFLOW_NODE_KIND_LABELS } from "./workflow-node-kind"

type CapabilityKind = WorkflowCapabilityEntry["kind"]
type KindFilter = CapabilityKind | "all"

const KIND_FILTERS: { value: KindFilter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "agent", label: WORKFLOW_NODE_KIND_LABELS.agent },
  { value: "tool", label: WORKFLOW_NODE_KIND_LABELS.tool },
  { value: "wait", label: WORKFLOW_NODE_KIND_LABELS.wait },
]

/** 节点类别对应的徽章配色；类别名始终以文字展示。 */
export const WORKFLOW_NODE_KIND_BADGE_VARIANT: Record<CapabilityKind, BadgeVariant> = {
  agent: "review",
  tool: "default",
  wait: "supervising",
}

interface WorkflowCapabilityCatalogProps {
  capabilities: WorkflowCapabilityEntry[]
  definitions?: WorkflowDefinitionEntry[]
  repo?: string
  capabilityId?: string | null
  initialUsage?: boolean
  select?: (id: string) => void
}

const kinds = {
  agent: [Bot, "text-primary"],
  tool: [Wrench, "text-sky-700 dark:text-sky-400"],
  wait: [Clock3, "text-amber-700 dark:text-amber-400"],
} as const

/** 同一能力可以在一个工作流中被多个阶段引用。 */
function references(definitions: WorkflowDefinitionEntry[] | undefined, id: string) {
  return (
    definitions?.flatMap(({ definition }) =>
      definition.nodes
        .filter((n) => n.capability === id)
        .map((node) => ({
          node,
          flow: definition.id,
          href: { flow: definition.id, node: node.id },
        }))
    ) ?? []
  )
}

/** 在列表与卡片中复用同一份搜索、引用和类别信息。 */
export function WorkflowCapabilityCatalog({
  capabilities,
  definitions,
  repo,
  capabilityId,
  initialUsage,
  select,
}: WorkflowCapabilityCatalogProps) {
  const [kind, setKind] = useState<KindFilter>("all")
  const [query, search] = useState("")
  const [table, showTable] = useState(true)
  const [localId, choose] = useState("")
  const selected = capabilities.find((c) => c.id === (select ? capabilityId : localId))
  const matches = capabilities
    .map((c) => ({ c, refs: references(definitions, c.id) }))
    .filter(({ c, refs }) =>
      includesTerms(query, [
        c.name,
        c.description,
        c.id,
        c.recovery,
        recoveryLabel(c.recovery),
        ...refs.flatMap(({ flow, node }) => [workflowName(flow), flow, node.id, node.name]),
      ])
    )
  const visible = matches.filter(({ c }) => kind === "all" || kind === c.kind)
  const grid =
    "grid items-center gap-x-3 gap-y-2 px-3 grid-cols-[minmax(0,1fr)_auto] @[40rem]:grid-cols-[minmax(0,1.2fr)_5rem_minmax(0,1fr)_minmax(0,1.25fr)]"
  return (
    <div className="@container min-w-0 space-y-3">
      <ConsoleToolbar role="group" aria-label="按节点类别筛选" data-testid="nodes-kind-filter">
        <div className="flex grow flex-wrap gap-1">
          {KIND_FILTERS.map(({ value, label }) => (
            <Button
              key={value}
              size="sm"
              variant={kind === value ? "secondary" : "ghost"}
              aria-pressed={kind === value}
              data-testid={"nodes-filter-" + value}
              onClick={() => setKind(value)}
              className="gap-1 px-2"
            >
              {label}{" "}
              <span className="text-xs text-muted-foreground">
                ({value === "all" ? matches.length : matches.filter(({ c }) => c.kind === value).length})
              </span>
            </Button>
          ))}
        </div>
        <div className="flex min-w-0 flex-[1_1_19rem] items-center gap-2">
          <Input
            className="h-8 min-w-0 flex-1"
            type="search"
            aria-label="搜索节点"
            placeholder="搜索节点、能力 ID 或工作流"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
          <div className="flex rounded-md border p-0.5">
            {[true, false].map((isTable) => {
              const Icon = isTable ? Table2 : LayoutGrid
              const label = isTable ? "表格视图" : "卡片视图"
              return (
                <Button
                  key={label}
                  size="icon-sm"
                  className="size-7"
                  title={label}
                  aria-label={label}
                  variant={table === isTable ? "secondary" : "ghost"}
                  aria-pressed={table === isTable}
                  onClick={() => showTable(isTable)}
                >
                  <Icon />
                </Button>
              )
            })}
          </div>
        </div>
      </ConsoleToolbar>
      {!visible.length ? (
        <p className="py-10 text-center text-sm text-muted-foreground" data-testid="nodes-empty">
          没有符合条件的节点能力。
        </p>
      ) : (
        <div
          data-testid="nodes-list"
          role={table ? "table" : "list"}
          aria-label="节点能力"
          className={table ? "divide-y border-y" : "grid gap-3 @[38rem]:grid-cols-2 @[64rem]:grid-cols-3"}
        >
          {table && (
            <div
              role="row"
              className={grid + " hidden bg-muted/50 py-2 text-xs text-muted-foreground @[40rem]:grid"}
            >
              {["节点能力", "类别", "引用工作流", "恢复策略"].map((label) => (
                <span key={label} role="columnheader">
                  {label}
                </span>
              ))}
            </div>
          )}
          {visible.map(({ c, refs }) => {
            const [Icon, color] = kinds[c.kind]
            const role = table ? "cell" : undefined
            return (
              <div
                role={table ? "row" : "listitem"}
                key={c.id}
                className={
                  (table
                    ? grid + " py-2.5 hover:bg-muted/30"
                    : "grid grid-cols-[minmax(0,1fr)_auto] content-start gap-3 rounded-lg border p-4") +
                  " text-xs [overflow-wrap:anywhere]"
                }
              >
                <div role={role}>
                  <button
                    className="max-w-full text-left hover:text-primary"
                    title={c.description}
                    data-testid={"nodes-detail-" + c.id}
                    onClick={() => (select ?? choose)(c.id)}
                  >
                    <span className="block text-sm font-semibold">{c.name}</span>
                    <span className="block font-mono text-[11px] leading-4 text-muted-foreground">
                      {c.id} · v{c.version}
                    </span>
                  </button>
                </div>
                <span role={role} className={"flex items-center gap-1.5 whitespace-nowrap " + color}>
                  <Icon size={14} />
                  {WORKFLOW_NODE_KIND_LABELS[c.kind]}
                </span>
                {!table && <p className="col-span-full text-sm">{c.description}</p>}
                <div
                  role={role}
                  className={
                    "col-span-full flex flex-wrap gap-x-3 gap-y-1 text-muted-foreground " +
                    (table ? "@[40rem]:col-span-1" : "")
                  }
                >
                  {refs.length
                    ? [...new Set(refs.map((ref) => ref.flow))].map((flow) => {
                        const stages = refs.filter((ref) => ref.flow === flow)
                        const links = stages.map(({ node, href }) => (
                          <Link
                            key={node.id}
                            className="block hover:text-primary hover:underline"
                            href={{
                              pathname: "/app/workflows/",
                              query: { ...href, repo: repo || undefined },
                            }}
                          >
                            {stages.length === 1 ? workflowName(flow) : node.name}
                            <ArrowUpRight className="ml-0.5 inline size-3" />
                          </Link>
                        ))
                        return stages.length === 1 ? (
                          <div key={flow}>{links}</div>
                        ) : (
                          <details key={flow + "-" + repo}>
                            <summary className="cursor-pointer hover:text-primary">
                              {workflowName(flow)} · {stages.length} 阶段
                            </summary>
                            <div className="mt-1 space-y-1 border-l pl-3">{links}</div>
                          </details>
                        )
                      })
                    : definitions
                      ? "暂未引用"
                      : "引用暂不可用"}
                </div>
                <div
                  role={role}
                  className={
                    "col-span-full text-muted-foreground " + (table ? "@[40rem]:col-span-1" : "border-t pt-2")
                  }
                  title={c.recovery}
                >
                  <span className={table ? "@[40rem]:hidden" : ""}>恢复 · </span>
                  {recoveryLabel(c.recovery)}
                </div>
              </div>
            )
          })}
        </div>
      )}
      <Sheet
        open={!!selected}
        onOpenChange={(open) => {
          if (!open) (select ?? choose)("")
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          {selected && (
            <CapabilityDetail
              key={JSON.stringify([repo, selected.id])}
              capability={selected}
              initialUsage={initialUsage}
              repo={repo}
              definitions={definitions}
            />
          )}
        </SheetContent>
      </Sheet>
    </div>
  )
}

const branch =
  "relative pl-6 pt-4 before:absolute before:inset-y-0 before:left-0 before:border-l before:border-border last:before:bottom-auto last:before:h-[35px] after:absolute after:left-0 after:top-[35px] after:w-6 after:border-t after:border-border"

/** 按工作流区分节点配置和能力契约，避免把参数声明当作实际执行值。 */
function CapabilityDetail({
  capability: c,
  initialUsage = false,
  definitions,
  repo,
}: {
  capability: WorkflowCapabilityEntry
  initialUsage?: boolean
  definitions?: WorkflowDefinitionEntry[]
  repo?: string
}) {
  const refs = references(definitions, c.id)
  const [loaded, load] = useState(initialUsage)
  const [section, choose] = useState(initialUsage ? "使用详情" : "概览")
  return (
    <>
      <SheetHeader className="pr-10 pb-0">
        <SheetTitle>{c.name}</SheetTitle>
        <SheetDescription className="[overflow-wrap:anywhere]">
          {WORKFLOW_NODE_KIND_LABELS[c.kind]} · {c.id} · v{c.version}
        </SheetDescription>
      </SheetHeader>
      <div className="mx-4 flex shrink-0 overflow-x-auto border-b whitespace-nowrap">
        {["概览", "使用详情", "关系图", "输入与输出"].map((name) => (
          <button
            key={name}
            aria-pressed={name === section}
            className={consoleTabClassName(name === section)}
            onClick={() => {
              choose(name)
              if (name === "使用详情") load(true)
            }}
          >
            {name}
          </button>
        ))}
      </div>
      {section === "关系图" && (
        <section className="mx-4 pb-6 text-sm [overflow-wrap:anywhere]">
          <p className="mb-4 text-xs text-muted-foreground">
            {repo || "全局"} ·{" "}
            {definitions
              ? new Set(refs.map((ref) => ref.flow)).size + " 个工作流 · " + refs.length + " 个引用阶段"
              : "引用暂不可用"}
          </p>
          <div className="inline-flex items-center gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 py-2 font-semibold text-primary">
            <GitBranch size={16} />
            {c.name}
          </div>
          {definitions && !refs.length && <p className="mt-4">当前范围暂无引用</p>}
          <ul className="ml-4">
            {[...new Set(refs.map((ref) => ref.flow))].map((flow) => {
              const stages = refs.filter((ref) => ref.flow === flow)
              return (
                <li key={flow} className={branch}>
                  <details open>
                    <summary className="w-fit cursor-pointer rounded-md border bg-muted/40 px-3 py-2 font-medium">
                      {workflowName(flow)} · {stages.length}
                    </summary>
                    <ul className="ml-4">
                      {stages.map(({ node, href }) => (
                        <li key={node.id} className={branch}>
                          <Link
                            className="flex items-center justify-between gap-2 rounded-md border px-3 py-2 hover:border-primary/50 hover:text-primary"
                            href={{
                              pathname: "/app/workflows/",
                              query: { ...href, repo: repo || undefined },
                            }}
                          >
                            <span>
                              {node.name}
                              <small className="ml-2 text-muted-foreground">{node.id}</small>
                            </span>
                            <ArrowUpRight className="size-4 shrink-0" />
                          </Link>
                        </li>
                      ))}
                    </ul>
                  </details>
                </li>
              )
            })}
          </ul>
        </section>
      )}
      <div className="space-y-5 px-4 pb-6 text-sm [overflow-wrap:anywhere]" hidden={section !== "概览"}>
        <p>{c.description}</p>
        <section className="space-y-1">
          <h3 className="font-semibold">恢复策略</h3>
          <p>{recoveryLabel(c.recovery)}</p>
          {recoveryLabel(c.recovery) !== c.recovery && (
            <code className="text-xs text-muted-foreground">{c.recovery}</code>
          )}
        </section>
        <section>
          <h3 className="mb-2 font-semibold">工作流引用与执行配置</h3>
          {!refs.length && (definitions ? "当前范围暂无引用" : "引用暂不可用")}
          {refs.map(({ node, flow, href }) => (
            <div key={flow + "/" + node.id} className="space-y-1.5 border-t py-3">
              <Link
                className="font-medium text-primary hover:underline"
                href={{ pathname: "/app/workflows/", query: { ...href, repo: repo || undefined } }}
              >
                {workflowName(flow)} · {node.name} <ArrowUpRight className="inline size-3.5" />
              </Link>
              <p className="text-xs text-muted-foreground">
                重试预算 {node.retry_budget} 次 ·{" "}
                {node.budget_seconds == null ? "未指定超时" : "超时 " + node.budget_seconds + " 秒"}
                {node.max_activations != null && " · 最多激活 " + node.max_activations + " 次"}
              </p>
              {Object.entries({
                role: "角色",
                agent: "执行器",
                preset: "预设",
                model: "模型",
                reasoning_effort: "思考强度",
              }).map(([key, label]) => {
                const value = node.parameters?.[key]
                return typeof value === "string" && value ? (
                  <p key={key} className="text-xs">
                    {label} · {value}
                  </p>
                ) : null
              })}
            </div>
          ))}
          {c.kind === "agent" && (
            <p className="text-xs text-muted-foreground">实际使用的模型和思考强度以使用详情为准。</p>
          )}
        </section>
      </div>
      {section === "输入与输出" && (
        <div className="space-y-5 px-4 pb-5 text-sm [overflow-wrap:anywhere]">
          {Object.entries({ 输入契约: c.inputs, 参数定义: c.parameters, 结果与输出: c.outputs }).map(
            ([title, fields]) => (
              <section key={title}>
                <h3 className="mb-2 font-semibold">{title}</h3>
                {Object.keys(fields).length === 0 && <p className="text-xs text-muted-foreground">未声明</p>}
                <dl className="divide-y border-y">
                  {Object.entries(fields).map(([name, value]) => (
                    <div key={name} className="grid gap-1 py-2 text-xs sm:grid-cols-[9rem_1fr]">
                      <dt className="font-mono">{name}</dt>
                      <dd className="text-muted-foreground">
                        {typeof value === "string" ? (
                          value
                        ) : (
                          <pre className="whitespace-pre-wrap">{JSON.stringify(value, null, 2)}</pre>
                        )}
                      </dd>
                    </div>
                  ))}
                </dl>
              </section>
            )
          )}
        </div>
      )}
      <div hidden={section !== "使用详情"} className="pb-6">
        {loaded && <CapabilityUsage capability={c.id} repo={repo} />}
      </div>
    </>
  )
}
