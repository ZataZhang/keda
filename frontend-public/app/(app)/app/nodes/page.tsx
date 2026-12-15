"use client"

import { Suspense } from "react"

import { ResourceErrorAlert } from "@/components/agent-runner/resource-error-alert"
import { WorkflowCapabilityCatalog } from "@/components/agent-runner/workflow-capability-catalog"
import { NodeInstances } from "@/components/workflows/node-instances"
import { NodeOverview } from "@/components/workflows/node-overview"
import { NodeConfiguration } from "@/components/workflows/node-configuration"
import {
  ConsolePage,
  ConsolePageHeader,
  ConsoleSectionTabs,
  consoleTabClassName,
} from "@/components/layout/console-page"
import { Skeleton } from "@/components/ui/skeleton"
import { WorkflowScope, useDirectoryRoute } from "@/components/workflows/workflow-directory"
import { useWorkflowDirectory } from "@/components/workflows/workflow-data"

/** 节点目录和定义引用使用相同的仓库范围。 */
export default function NodesPage() {
  return (
    <Suspense fallback={<Skeleton className="h-32" />}>
      <Directory />
    </Suspense>
  )
}
/** 展示当前范围的能力列表与引用。 */
function Directory() {
  const { params, repo, update } = useDirectoryRoute()
  const { capabilities: resource, definitions, repositories } = useWorkflowDirectory(repo)
  const capabilities = resource?.value
  const view = params.get("view")
  const loadError = resource?.error
  return (
    <ConsolePage>
      <div className="flex items-center justify-between gap-3">
        <ConsolePageHeader title="节点中心" />
        <div className="w-44 max-w-[55%]">
          <WorkflowScope
            repositories={repositories?.value}
            repo={repo}
            onChange={(repo) => update({ repo })}
          />
        </div>
      </div>
      <ConsoleSectionTabs aria-label="节点中心视图">
        {[
          ["", "节点目录"],
          ["instances", "节点实例"],
          ["usage", "运行分析"],
          ["config", "执行配置"],
        ].map(([id, label]) => {
          const selected = (view || "") === id
          return (
            <button
              key={id}
              className={consoleTabClassName(selected)}
              aria-pressed={selected}
              onClick={() => update({ view: id, capability: "" }, true)}
            >
              {label}
            </button>
          )
        })}
      </ConsoleSectionTabs>
      {view === "usage" ? (
        <NodeOverview key={repo} repo={repo} capabilities={capabilities} />
      ) : view === "config" ? (
        <NodeConfiguration
          key={repo}
          repo={repo}
          definitions={definitions?.value}
          error={definitions?.error}
        />
      ) : loadError ? (
        <ResourceErrorAlert message={loadError} testId="nodes-load-error" />
      ) : !capabilities ? (
        <Skeleton className="h-32 w-full" data-testid="nodes-loading" />
      ) : (
        <>
          {(repositories?.error || definitions?.error) && (
            <p role="alert">仓库或定义加载失败 · {repositories?.error || definitions?.error}</p>
          )}
          {view === "instances" ? (
            definitions?.value ? (
              <NodeInstances
                key={repo}
                definitions={definitions.value}
                capabilities={capabilities}
                repo={repo}
              />
            ) : definitions?.error ? null : (
              <Skeleton className="h-32" />
            )
          ) : (
            <WorkflowCapabilityCatalog
              capabilities={capabilities}
              definitions={definitions?.value}
              repo={repo}
              capabilityId={params.get("capability")}
              initialUsage={params.get("detail") === "usage"}
              select={(capability) => update({ capability, detail: "" })}
            />
          )}
        </>
      )}
    </ConsolePage>
  )
}
