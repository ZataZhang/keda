"use client"

import { Suspense } from "react"

import { ResourceErrorAlert } from "@/components/agent-runner/resource-error-alert"
import { WorkflowCapabilityCatalog } from "@/components/agent-runner/workflow-capability-catalog"
import { ConsolePage, ConsolePageHeader } from "@/components/layout/console-page"
import { Skeleton } from "@/components/ui/skeleton"
import { WorkflowScope, useDirectoryRoute } from "@/components/workflows/workflow-directory"
import { useWorkflowDirectory } from "@/components/workflows/workflow-data"
import "@/components/workflows/workflow-view.css"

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
  const loadError = resource?.error
  return (
    <ConsolePage>
      <ConsolePageHeader
        title="Nodes"
        description="工作流可用的 Agent、Tool 与 Wait 节点能力。节点在工作流中引用这些能力，可用 kc workflow capabilities 查看同一份目录。"
      />
      {loadError ? (
        <ResourceErrorAlert message={loadError} testId="nodes-load-error" />
      ) : !capabilities ? (
        <Skeleton className="h-32 w-full" data-testid="nodes-loading" />
      ) : (
        <>
          <WorkflowScope
            repositories={repositories?.value}
            repo={repo}
            onChange={(repo) => update({ repo })}
          />
          {(repositories?.error || definitions?.error) && (
            <p role="alert">仓库或定义加载失败 · {repositories?.error || definitions?.error}</p>
          )}
          <WorkflowCapabilityCatalog
            capabilities={capabilities}
            definitions={definitions?.value}
            repo={repo}
            capabilityId={params.get("capability")}
            select={(capability) => update({ capability })}
          />
        </>
      )}
    </ConsolePage>
  )
}
