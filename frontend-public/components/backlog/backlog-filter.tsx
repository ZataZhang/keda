"use client"

import { DeliveryEdge, deliveryTitle } from "./delivery-edge"
import { useMemo } from "react"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { Button } from "@/components/ui/button"
import { ConsoleToolbar } from "@/components/layout/console-page"
import { useConsoleFilters } from "@/lib/console-filters"
import { includesTerms } from "@/lib/console-search"
import type { BacklogPrd } from "@/lib/api/types"
import { STATE_LABELS } from "./prd-card"

const buckets = {
  free: "无前置",
  waiting: "等待前置",
  ready: "前置已完成",
  unknown: "需核对",
}
const complete = (prd: BacklogPrd) =>
  prd.state === "merged" ||
  prd.state === "archived" ||
  prd.status === "archived"
const caption = (prd: BacklogPrd) =>
  prd.issue_number ? "#" + prd.issue_number : prd.title

/** 路径无法解析、外部 Issue 或循环依赖都不会被当作已交付。 */
export function useBacklogFilter(prds: BacklogPrd[], archived: boolean) {
  const { read, update } = useConsoleFilters()
  const query = read("q"),
    priority = read("priority"),
    dependency = read("dependency")
  const paths = useMemo(
    () => new Map(prds.map((prd) => [prd.prd_path, prd])),
    [prds]
  )
  const classify = (prd: BacklogPrd): keyof typeof buckets => {
    if (!prd.delivery_dependencies.length) return "free"
    let unknown = false
    for (const link of prd.delivery_dependencies) {
      if (link.kind === "delivery") continue
      if (deliveryTitle(link.to_path)) return "waiting"
      const parent = link.kind === "prd" ? paths.get(link.to_path) : undefined
      if (!parent) unknown = true
      else if (!complete(parent)) return "waiting"
    }
    return unknown ? "unknown" : "ready"
  }
  const found = prds.filter(
    (prd) =>
      (archived || prd.status === "pending") &&
      (!priority || prd.priority === priority) &&
      includesTerms(query, [
        prd.title,
        prd.prd_path,
        caption(prd),
        prd.priority,
        prd.state,
        STATE_LABELS[prd.state],
        prd.block_reason ?? "",
      ])
  )
  const visible = found.filter(
    (prd) => !dependency || classify(prd) === dependency
  )
  const graph = new Map(visible.map((prd) => [prd.prd_path, prd]))
  for (const prd of graph.values())
    for (const edge of prd.delivery_dependencies) {
      const parent = paths.get(edge.to_path)
      if (edge.kind === "prd" && parent) graph.set(parent.prd_path, parent)
    }
  const context = new Set([...graph.keys()].slice(visible.length))
  const clear = () => update({ q: "", priority: "", dependency: "" })
  return {
    visible,
    context,
    graph: [...graph.values()],
    clear,
    toolbar: (
      <ConsoleToolbar className="mb-3 border-b pb-3">
        <Input
          aria-label="搜索 Backlog"
          type="search"
          className="min-w-40 flex-1"
          value={query}
          onChange={(e) => update({ q: e.target.value })}
          placeholder="搜索 PRD、Issue 或阻塞原因"
        />
        <NativeSelect
          aria-label="优先级筛选"
          value={priority}
          onChange={(e) => update({ priority: e.target.value })}
        >
          <option value="">全部优先级</option>
          {[
            ...new Set([
              "P0",
              "P1",
              "P2",
              "P3",
              ...prds.map((p) => p.priority),
            ]),
          ]
            .filter(Boolean)
            .sort()
            .map((value) => (
              <option key={value}>{value}</option>
            ))}
        </NativeSelect>
        <NativeSelect
          aria-label="前置条件"
          value={dependency}
          onChange={(e) => update({ dependency: e.target.value })}
        >
          <option value="">全部前置 · {found.length}</option>
          {Object.entries(buckets).map(([key, label]) => (
            <option key={key} value={key}>
              {label} · {found.filter((prd) => classify(prd) === key).length}
            </option>
          ))}
        </NativeSelect>
        {(dependency || query || priority) && (
          <Button size="sm" variant="ghost" onClick={clear}>
            清空筛选
          </Button>
        )}
      </ConsoleToolbar>
    ),
  }
}

/** 从详情沿直接依赖双向跳转，同时提供最上游未完成项。 */
export function BacklogNeighbors({
  current,
  prds,
  open,
}: {
  current: BacklogPrd
  prds: BacklogPrd[]
  open: (prd: BacklogPrd) => void
}) {
  const paths = new Map(prds.map((p) => [p.prd_path, p]))
  const parents = (p: BacklogPrd) =>
    p.delivery_dependencies.flatMap((edge) =>
      edge.kind === "prd" ? (paths.get(edge.to_path) ?? []) : []
    )
  const direct = parents(current)
  const next = prds.filter((prd) =>
    parents(prd).some((p) => p.prd_path === current.prd_path)
  )
  const seen = new Set([current.prd_path])
  const waiting = direct.filter((p) => !complete(p))
  const roots: BacklogPrd[] = []
  for (const prd of waiting) {
    if (seen.has(prd.prd_path)) continue
    seen.add(prd.prd_path)
    const upstream = parents(prd).filter((p) => !complete(p))
    if (upstream.length) waiting.push(...upstream)
    else if (!direct.includes(prd)) roots.push(prd)
  }
  if (!current.delivery_dependencies.length && !next.length) return null
  return (
    <div className="flex flex-wrap gap-x-5 gap-y-2 border-b px-4 py-2 text-xs">
      {(
        [
          ["最早未完成", roots],
          ["直接前置", direct],
          ["直接后续", next],
        ] as const
      ).map(([label, rows]) =>
        rows.length ? (
          <div key={label} className="flex flex-wrap items-center gap-2">
            <span className="text-muted-foreground">{label}</span>
            {rows.map((prd) => (
              <button
                className="text-primary hover:underline"
                key={prd.prd_path}
                title={prd.title}
                onClick={() => open(prd)}
              >
                {caption(prd)} · {STATE_LABELS[prd.state]}
              </button>
            ))}
          </div>
        ) : null
      )}
      {current.delivery_dependencies.some(
        (edge) => deliveryTitle(edge.to_path) || edge.to_path === "受限前置"
      ) && (
        <span className="text-muted-foreground">
          仅显示当前仓库与本机可见上游，刷新可复核状态
        </span>
      )}
      {current.delivery_dependencies
        .filter((edge) => edge.kind !== "prd" || !paths.has(edge.to_path))
        .map((edge) => (
          <span key={edge.to_path + edge.detail} className="break-all">
            <DeliveryEdge edge={edge} />
          </span>
        ))}
    </div>
  )
}
