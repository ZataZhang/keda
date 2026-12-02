"use client";

import { useEffect, useState } from "react";

import { ResourceErrorAlert } from "@/components/agent-runner/resource-error-alert";
import { WorkflowCapabilityCatalog } from "@/components/agent-runner/workflow-capability-catalog";
import { ConsolePage, ConsolePageHeader } from "@/components/layout/console-page";
import { Skeleton } from "@/components/ui/skeleton";
import type { WorkflowCapabilityEntry } from "@/lib/api/types";
import { fetchWorkflowCapabilities } from "@/lib/api/workflows";

/** 渲染已注册 Agent / Tool / Wait 节点能力的只读目录页。 */
export default function NodesPage() {
  const [capabilities, setCapabilities] = useState<WorkflowCapabilityEntry[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let isCancelled = false;
    fetchWorkflowCapabilities()
      .then((loadedCapabilities) => {
        if (!isCancelled) {
          setCapabilities(loadedCapabilities);
        }
      })
      .catch((error: unknown) => {
        if (!isCancelled) {
          setLoadError(error instanceof Error ? error.message : "节点能力加载失败");
        }
      });
    return () => {
      isCancelled = true;
    };
  }, []);

  return (
    <ConsolePage>
      <ConsolePageHeader
        title="Nodes"
        description="工作流可用的 Agent、Tool 与 Wait 节点能力。节点在工作流中引用这些能力，可用 kc workflow capabilities 查看同一份目录。"
      />
      {loadError ? (
        <ResourceErrorAlert message={loadError} testId="nodes-load-error" />
      ) : capabilities === null ? (
        <Skeleton className="h-32 w-full" data-testid="nodes-loading" />
      ) : (
        <WorkflowCapabilityCatalog capabilities={capabilities} />
      )}
    </ConsolePage>
  );
}
