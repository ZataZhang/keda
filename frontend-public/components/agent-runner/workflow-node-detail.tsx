"use client"

import {Suspense} from "react"
import {TimelineReturn} from "@/components/workflows/timeline-return"
import Link from "next/link"
import type {
  WorkflowCapabilityEntry,
  WorkflowDefinitionView,
  WorkflowNodeDefinition,
} from "@/lib/api/types"

import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { GoalConfiguration } from "@/components/workflows/node-configuration"

interface WorkflowNodeDetailProps {
  onSelect?: (id: string) => void
  repoId?: string
  open: boolean
  node: WorkflowNodeDefinition | null
  definition: WorkflowDefinitionView | null
  capability: WorkflowCapabilityEntry | null
  definitionSource?: "builtin" | "repository" | "system"
  onSaved?: (definition: WorkflowDefinitionView) => void
  onOpenChange: (open: boolean) => void
}

/**
 * 呈现节点定义、注册能力和恢复契约，仓库自定义 Agent 节点可编辑目标。
 *
 * @param props - 当前选中的工作流节点及其能力目录说明。
 * @returns 节点详情侧栏。
 */
export function WorkflowNodeDetail({
  open,
  onSelect,
  repoId,
  node,
  definition,
  capability,
  definitionSource,
  onSaved,
  onOpenChange,
}: WorkflowNodeDetailProps) {
  if (!node || !definition) {
    return null
  }
  const relatedEdges = definition.edges.filter((edge) => edge.source === node.id || edge.target === node.id)

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        <SheetHeader>
          <Suspense><div className="empty:hidden"><TimelineReturn/></div></Suspense>
          <SheetTitle>{node.name}</SheetTitle>
          <SheetDescription>
            {definition.id} · {node.kind} · {node.id} · revision {definition.revision}
          </SheetDescription>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-5 text-sm">
          {definitionSource === "repository" && onSaved && node.capability === "agent.lifecycle" && repoId && (
            <GoalConfiguration
              key={`${definition.id}:${node.id}`}
              repoId={repoId}
              definition={definition}
              node={node}
              onSaved={onSaved}
            />
          )}
          {definitionSource && definitionSource !== "repository" && node.capability === "agent.lifecycle" && (
            <p className="rounded-md bg-muted p-3 text-xs text-muted-foreground">内置与系统工作流只读，不能在此修改目标。</p>
          )}
          <section>
            <h4 className="font-medium">注册能力</h4>
            <Link
              className="text-primary"
              href={{ pathname: "/app/nodes/", query: { capability: node.capability, repo: repoId } }}
            >
              {node.capability} ↗
            </Link>
            <p>
              重试预算 {node.retry_budget} 次 · 激活上限 {node.max_activations ?? "未设置"}
            </p>
            <p className="mt-1">{capability?.description ?? node.capability}</p>
            <p className="mt-1 text-xs text-muted-foreground">
              {node.capability} · {capability?.version ?? "未知版本"} · 恢复：
              {capability?.recovery ?? "未知"}
            </p>
          </section>
          <section>
            <h4 className="font-medium">节点参数</h4>
            <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">
              {JSON.stringify(node.parameters, null, 2)}
            </pre>
          </section>
          <section>
            <h4 className="font-medium">输入绑定</h4>
            <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">
              {JSON.stringify(node.inputs, null, 2)}
            </pre>
          </section>
          {capability ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <section>
                <h4 className="font-medium">输入契约</h4>
                <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">
                  {JSON.stringify(capability.inputs, null, 2)}
                </pre>
              </section>
              <section>
                <h4 className="font-medium">结果与输出</h4>
                <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">
                  {JSON.stringify(capability.outputs, null, 2)}
                </pre>
              </section>
            </div>
          ) : null}
          <section>
            <h4 className="font-medium">结果连接</h4>
            {relatedEdges.length ? (
              <ul className="mt-1 space-y-1">
                {relatedEdges.map((edge) => (
                  <li key={`${edge.source}-${edge.on_result}-${edge.target}`}>
                    {onSelect ? (
                      <button
                        className="text-left text-primary hover:underline"
                        onClick={() => onSelect(edge.source === node.id ? edge.target : edge.source)}
                      >
                        {edge.source} —{edge.on_result}→ {edge.target}
                      </button>
                    ) : (
                      <>
                        {edge.source} —{edge.on_result}→ {edge.target}
                      </>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-muted-foreground">没有配置结果连接。</p>
            )}
          </section>
        </div>
      </SheetContent>
    </Sheet>
  )
}
