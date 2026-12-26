import Link from "next/link"
import { useState } from "react"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { ConsoleToolbar } from "@/components/layout/console-page"
import { includesTerms } from "@/lib/console-search"
import type { WorkflowDefinitionEntry, WorkflowCapabilityEntry } from "@/lib/api/types"
import { workflowName, revisionLabel } from "./workflow-data"

/** 当前定义中的节点实例，同一能力可以出现在多个阶段。 */
export function NodeInstances({
  definitions,
  capabilities,
  repo,
}: {
  definitions: WorkflowDefinitionEntry[]
  capabilities: WorkflowCapabilityEntry[]
  repo: string
}) {
  const [query, search] = useState("")
  const [flow, select] = useState("")
  const groups = definitions
    .filter(({ definition }) => !flow || definition.id === flow)
    .map(({ definition }) => {
      const nodes = definition.nodes.flatMap((node) => {
        const capability = capabilities.find((c) => c.id === node.capability)
        const title = capability?.name ?? node.capability
        return includesTerms(query, [
          node.id,
          node.name,
          title,
          node.capability,
          definition.id,
          workflowName(definition.id),
        ])
          ? [{ node, title, known: !!capability }]
          : []
      })
      return { definition, nodes }
    })
    .filter((group) => group.nodes.length)
  return (
    <div className="@container space-y-5">
      <ConsoleToolbar>
        <div className="w-44 max-w-full">
          <NativeSelect aria-label="筛选工作流" value={flow} onChange={(e) => select(e.target.value)}>
            <option value="">全部工作流</option>
            {definitions.map(({ definition }) => (
              <option key={definition.id} value={definition.id}>
                {workflowName(definition.id)}
              </option>
            ))}
          </NativeSelect>
        </div>
        <Input
          className="h-9 min-w-44 flex-1"
          type="search"
          value={query}
          onChange={(e) => search(e.target.value)}
          aria-label="搜索节点实例"
          placeholder="搜索阶段、节点 ID 或能力"
        />
      </ConsoleToolbar>
      {!groups.length && <p className="text-sm text-muted-foreground">没有匹配的节点实例。</p>}
      {groups.map(({ definition, nodes }) => (
        <section key={definition.id}>
          <h2 className="mb-2 text-sm font-semibold">
            {workflowName(definition.id)} · {nodes.length}{" "}
            <span className="ml-2 text-xs font-normal text-muted-foreground">
              {revisionLabel(definition.revision || "")}
            </span>
          </h2>
          <div className="divide-y border-y">
            {nodes.map(({ node, title, known }) => (
              <div
                className="grid grid-cols-2 items-center gap-2 px-2 py-2.5 text-xs [overflow-wrap:anywhere] hover:bg-muted/30 @[36rem]:grid-cols-[1fr_1fr_10rem]"
                key={node.id}
              >
                <Link
                  href={{
                    pathname: "/app/workflows/",
                    query: { repo: repo || undefined, flow: definition.id, node: node.id },
                  }}
                  className="hover:text-primary"
                >
                  <strong className="text-sm">{node.name} ↗</strong>
                  <span className="block font-mono text-muted-foreground">{node.id}</span>
                </Link>
                <div>
                  {known ? (
                    <Link
                      className="text-primary hover:underline"
                      href={{
                        pathname: "/app/nodes/",
                        query: { repo: repo || undefined, capability: node.capability },
                      }}
                    >
                      {title}
                    </Link>
                  ) : (
                    "未注册能力"
                  )}
                  <span className="block font-mono text-muted-foreground">{node.capability}</span>
                </div>
                <span className="col-span-full text-muted-foreground @[36rem]:col-span-1 @[36rem]:text-right">
                  重试 {node.retry_budget} 次 ·{" "}
                  {node.budget_seconds == null ? "未指定超时" : node.budget_seconds + "s"}
                  {node.capability === "agent.lifecycle" &&
                    ` · ${node.parameters?.goal ? `Goal ${String((node.parameters.goal as { strategy?: string }).strategy ?? "auto")}` : "单次"}`}
                  {definition.loops?.some((loop) => loop.members.includes(node.id)) &&
                    ` · Loop ${definition.loops.find((loop) => loop.members.includes(node.id))?.id}`}
                </span>
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}
