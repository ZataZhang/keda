"use client"

import { useEffect, useState } from "react"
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
  const [layout, setLayout] = useState(DEFAULT)
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      try {
        const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null")
        if (
          Array.isArray(saved) &&
          saved.length === FIELDS.length &&
          FIELDS.every((field) =>
            saved.some(
              (entry) =>
                entry?.field === field &&
                typeof entry.stacked === "boolean" &&
                typeof entry.visible === "boolean" &&
                (!REQUIRED.has(field) || entry.visible)
            )
          )
        )
          setLayout(saved)
      } catch {
        /* 浏览器可禁用存储。 */
      }
    })
    return () => cancelAnimationFrame(frame)
  }, [])
  /** 立即应用新的布局并写入本机偏好。 */
  function save(next: Layout) {
    setLayout(next)
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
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
}: Pick<ReturnType<typeof useRuntimeColumnLayout>, "layout" | "save">) {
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
          onClick={() => save(DEFAULT)}
          className="self-start text-xs underline"
        >
          恢复默认布局
        </button>
      </DialogContent>
    </Dialog>
  )
}
