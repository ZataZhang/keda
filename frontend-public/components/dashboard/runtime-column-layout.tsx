"use client"

import { useState } from "react"
import { ArrowDown, ArrowUp, ListFilter } from "lucide-react"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"

export const FIELD_LABELS = {
  status: "状态",
  origin: "来源",
  title: "任务与标题",
  phase: "最近阶段",
  outcome: "上次结果",
  machine: "执行机器",
  agent: "Agent 执行器",
  duration: "执行耗时",
  started: "开始时间",
  labels: "标签",
  links: "关联",
  time: "最近时间",
}
export type Field = keyof typeof FIELD_LABELS
const FIELDS = Object.keys(FIELD_LABELS) as Field[]
const DEFAULT = FIELDS.map((field) => ({
  field,
  stacked: false,
  visible: true,
}))
type Layout = typeof DEFAULT
const STORAGE_KEY = "keda.runtime.column-layout.v1"
const REQUIRED = new Set<Field>(["status", "origin", "title", "links", "time"])

/** 保存字段的排列、显示状态和与上一项同列的选择。 */
export function useRuntimeColumnLayout() {
  const [layout, setLayout] = useState(() => {
    try {
      const parsedLayout: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null")
      if (!Array.isArray(parsedLayout)) return DEFAULT
        const savedByField = new Map<Field, { field: Field; stacked: boolean; visible: boolean }>(
        parsedLayout
          .filter((entry): entry is { field: Field; stacked: boolean; visible: boolean } =>
            entry && FIELDS.includes(entry.field) && typeof entry.stacked === "boolean" && typeof entry.visible === "boolean",
          )
          .map((entry) => [entry.field, entry]),
      )
      const orderedFields = parsedLayout
        .filter((entry): entry is { field: Field; stacked: boolean; visible: boolean } =>
          entry && FIELDS.includes(entry.field) && typeof entry.stacked === "boolean" && typeof entry.visible === "boolean",
        )
        .map((entry) => entry.field)
      const uniqueOrderedFields = [...new Set(orderedFields)]
      for (const field of FIELDS) {
        if (!uniqueOrderedFields.includes(field)) uniqueOrderedFields.push(field)
      }
      return uniqueOrderedFields.map((field) => {
        const savedEntry = savedByField.get(field)
        return savedEntry && (!REQUIRED.has(field) || savedEntry.visible)
          ? { field, stacked: savedEntry.stacked, visible: savedEntry.visible }
          : DEFAULT.find((entry) => entry.field === field)!
      })
    } catch {
      return DEFAULT
    }
  })
  /** 立即应用新的布局并写入本机偏好。 */
  function save(next: Layout) {
    const entriesByField = new Map(next.map((entry) => [entry.field, entry]))
    const sanitizedLayout = next
      .filter((entry, index) => FIELDS.includes(entry.field) && next.findIndex((candidate) => candidate.field === entry.field) === index)
      .map((entry) => REQUIRED.has(entry.field) && !entry.visible
        ? { ...entry, visible: true }
        : entry)
    for (const field of FIELDS) {
      if (!entriesByField.has(field)) sanitizedLayout.push(DEFAULT.find((entry) => entry.field === field)!)
    }
    setLayout(sanitizedLayout)
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(sanitizedLayout))
    } catch {
      /* 保留会话内设置。 */
    }
  }
  const groups: Field[][] = []
  for (const entry of layout) {
    if (!entry.stacked || !groups.length) groups.push([])
    if (entry.visible) groups[groups.length - 1].push(entry.field)
  }
  return { layout, save, groups: groups.filter((group) => group.length) }
}

/** 编辑任务字段顺序与每列的堆叠方式。 */
export function RuntimeColumnSettings({
  layout,
  save,
  onResetLayout,
}: Pick<ReturnType<typeof useRuntimeColumnLayout>, "layout" | "save"> & {
  onResetLayout?: () => void
}) {
  /** 将字段与相邻位置交换。 */
  function move(index: number, offset: number) {
    const next = layout.slice()
    const target = index + offset
    // 交换字段，保留两个位置的分列方式。
    next[index] = { ...layout[target], stacked: layout[index].stacked }
    next[target] = { ...layout[index], stacked: layout[target].stacked }
    save(next)
  }
  return (
    <Dialog>
      <DialogTrigger asChild>
        <button
          type="button"
          className="inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs"
          data-testid="runtime-row-fields-trigger"
        >
          <ListFilter size={14} />
          显示内容
        </button>
      </DialogTrigger>
      <DialogContent
        className="max-h-[90dvh] max-w-[min(30rem,96vw)]"
        data-testid="runtime-row-fields-menu"
      >
        <DialogTitle>任务列表布局</DialogTitle>
        <DialogDescription>
          用箭头调整字段顺序。勾选「同列」可将字段叠放在上一项下方。
        </DialogDescription>
        <div className="divide-y overflow-y-auto">
          {layout.map((entry, index) => {
            const name = FIELD_LABELS[entry.field]
            return (
              <div
                key={entry.field}
                className="flex items-center gap-2 py-1.5 text-sm"
              >
                <label className="flex flex-1 items-center gap-2">
                  <input
                    type="checkbox"
                    checked={entry.visible}
                    disabled={REQUIRED.has(entry.field)}
                    data-testid={`runtime-row-field-${entry.field}`}
                    onChange={() =>
                      save(
                        layout.map((row) =>
                          row === entry
                            ? { ...row, visible: !row.visible }
                            : row
                        )
                      )
                    }
                  />
                  {name}
                </label>
                <label className="flex items-center gap-1 text-xs">
                  <input
                    type="checkbox"
                    aria-label={`${name}与上一项同列`}
                    checked={entry.stacked}
                    disabled={!index}
                    onChange={() =>
                      save(
                        layout.map((row) =>
                          row === entry
                            ? { ...row, stacked: !row.stacked }
                            : row
                        )
                      )
                    }
                  />
                  同列
                </label>
                {([-1, 1] as const).map((offset) => (
                  <button
                    key={offset}
                    type="button"
                    aria-label={`${offset < 0 ? "前移" : "后移"}${name}`}
                    disabled={!layout[index + offset]}
                    className="rounded border p-1 disabled:opacity-30"
                    onClick={() => move(index, offset)}
                  >
                    {offset < 0 ? (
                      <ArrowUp size={15} />
                    ) : (
                      <ArrowDown size={15} />
                    )}
                  </button>
                ))}
              </div>
            )
          })}
        </div>
        <button
          type="button"
          onClick={() => {
            save(DEFAULT)
            try { localStorage.removeItem(STORAGE_KEY) } catch { /* 存储不可用时保留会话内默认值。 */ }
            onResetLayout?.()
          }}
          className="self-start text-xs underline"
        >
          恢复默认布局
        </button>
      </DialogContent>
    </Dialog>
  )
}
