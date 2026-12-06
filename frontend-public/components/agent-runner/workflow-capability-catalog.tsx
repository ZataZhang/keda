"use client";

import { useState } from "react";

import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ConsoleToolbar } from "@/components/layout/console-page";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import type { WorkflowCapabilityEntry } from "@/lib/api/types";
import {
  WORKFLOW_NODE_KIND_LABELS,
} from "./workflow-node-kind";

type CapabilityKind = WorkflowCapabilityEntry["kind"];
type KindFilter = CapabilityKind | "all";

const KIND_FILTERS: { value: KindFilter; label: string }[] = [
  { value: "all", label: "全部" },
  { value: "agent", label: WORKFLOW_NODE_KIND_LABELS.agent },
  { value: "tool", label: WORKFLOW_NODE_KIND_LABELS.tool },
  { value: "wait", label: WORKFLOW_NODE_KIND_LABELS.wait },
];

/** 节点类别对应的徽章配色；类别名始终以文字展示。 */
export const WORKFLOW_NODE_KIND_BADGE_VARIANT: Record<CapabilityKind, BadgeVariant> = {
  agent: "review",
  tool: "default",
  wait: "supervising",
};

interface WorkflowCapabilityCatalogProps {
  capabilities: WorkflowCapabilityEntry[];
}

/**
 * 只读展示已注册的工作流节点能力，可按类别筛选并查看输入输出契约。
 *
 * @param props - 能力目录条目。
 * @returns 带筛选栏的能力卡片列表与详情侧栏。
 */
export function WorkflowCapabilityCatalog({ capabilities }: WorkflowCapabilityCatalogProps) {
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [selectedCapability, setSelectedCapability] = useState<WorkflowCapabilityEntry | null>(null);

  const visibleCapabilities =
    kindFilter === "all"
      ? capabilities
      : capabilities.filter((capability) => capability.kind === kindFilter);

  return (
    <>
      <ConsoleToolbar role="group" aria-label="按节点类别筛选" data-testid="nodes-kind-filter">
        {KIND_FILTERS.map((filterOption) => {
          const matchedCount =
            filterOption.value === "all"
              ? capabilities.length
              : capabilities.filter((capability) => capability.kind === filterOption.value).length;
          return (
            <Button
              key={filterOption.value}
              size="sm"
              variant={kindFilter === filterOption.value ? "default" : "outline"}
              aria-pressed={kindFilter === filterOption.value}
              data-testid={`nodes-filter-${filterOption.value}`}
              onClick={() => setKindFilter(filterOption.value)}
            >
              {filterOption.label} ({matchedCount})
            </Button>
          );
        })}
      </ConsoleToolbar>

      {visibleCapabilities.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="nodes-empty">
          没有符合条件的节点能力。
        </p>
      ) : (
        <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="nodes-list">
          {visibleCapabilities.map((capability) => (
            <li key={capability.id}>
              <Card className="h-full gap-3 py-4">
                <CardHeader className="gap-2 px-4">
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="min-w-0 truncate">{capability.name}</CardTitle>
                    <Badge variant={WORKFLOW_NODE_KIND_BADGE_VARIANT[capability.kind]}>
                      {WORKFLOW_NODE_KIND_LABELS[capability.kind]}
                    </Badge>
                  </div>
                  <p className="font-mono text-[11px] leading-4 text-muted-foreground">
                    {capability.id} · v{capability.version}
                  </p>
                </CardHeader>
                <CardContent className="flex flex-1 flex-col justify-between gap-3 px-4">
                  <p className="text-sm text-foreground">{capability.description}</p>
                  <Button
                    size="sm"
                    variant="outline"
                    className="self-start"
                    data-testid={`nodes-detail-${capability.id}`}
                    onClick={() => setSelectedCapability(capability)}
                  >
                    查看契约
                  </Button>
                </CardContent>
              </Card>
            </li>
          ))}
        </ul>
      )}

      <Sheet
        open={selectedCapability !== null}
        onOpenChange={(isOpen) => {
          if (!isOpen) {
            setSelectedCapability(null);
          }
        }}
      >
        <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
          {selectedCapability ? <CapabilityContract capability={selectedCapability} /> : null}
        </SheetContent>
      </Sheet>
    </>
  );
}

/** 以 JSON 块展示单个能力的输入、参数与输出契约。 */
function CapabilityContract({ capability }: { capability: WorkflowCapabilityEntry }) {
  const contractSections: { title: string; value: Record<string, unknown> }[] = [
    { title: "输入契约", value: capability.inputs },
    { title: "默认参数", value: capability.parameters },
    { title: "结果与输出", value: capability.outputs },
  ];
  return (
    <>
      <SheetHeader>
        <SheetTitle>{capability.name}</SheetTitle>
        <SheetDescription>
          {capability.id} · {capability.kind} · v{capability.version}
        </SheetDescription>
      </SheetHeader>
      <div className="space-y-4 px-4 pb-5 text-sm">
        <p>{capability.description}</p>
        <p className="text-xs text-muted-foreground">恢复：{capability.recovery}</p>
        {contractSections.map((section) => (
          <section key={section.title}>
            <h4 className="font-medium">{section.title}</h4>
            <pre className="mt-1 overflow-x-auto rounded-md bg-muted p-3 text-xs">
              {JSON.stringify(section.value, null, 2)}
            </pre>
          </section>
        ))}
      </div>
    </>
  );
}
