"use client"
import { useEffect, useState, useRef } from "react"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { matchesRuntimeTask, runtimeTaskOrigin } from "@/lib/runtime-task"
import type { RuntimeTaskEntry } from "@/lib/api/types"
import type { Field } from "./runtime-column-layout"
import { usePersistedBoolean } from "@/lib/console-ui-prefs"

const recentKey = "kc.recentTasks"
/** 只保存最近的任务键。任务不再可见时不会展示历史内容。 */
export function recentTasks(): string[] {
  try {
    const stored = JSON.parse(localStorage.getItem(recentKey) || "[]")
    return Array.isArray(stored) ? stored.filter((key) => typeof key === "string").slice(0, 5) : []
  } catch {
    return []
  }
}
/** 更新最近访问顺序。 */
export function rememberTask(key: string) {
  try {
    localStorage.setItem(
      recentKey,
      JSON.stringify([key, ...recentTasks().filter((previous) => previous !== key)].slice(0, 5))
    )
  } catch {}
}

/** 保留用户手动合列与列宽，仅在表格放不下时将相邻小列成对排列。 */
export function useTaskFit(
  original: Field[][],
  sizes: Record<Field, number>,
  widths: Record<string, number>
) {
  const container = useRef<HTMLDivElement>(null)
  const [width, resize] = useState(0)
  const [adaptive, toggle] = usePersistedBoolean("kc.table.fit", true)
  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => resize(entry.contentRect.width))
    if (container.current) observer.observe(container.current)
    return () => observer.disconnect()
  }, [])
  const groups = original.slice()
  const size = (group: Field[]) =>
    widths[group.join("+")] ?? Math.max(...group.map((field) => sizes[field]))
  if (adaptive && width >= 830 && original.every((group) => group.length === 1)) {
    for (const first of [
      "started",
      "phase",
      "agent",
      "machine",
      "duration",
      "labels",
      "links",
    ] as Field[]) {
      if (groups.reduce((total, group) => total + size(group) + 8, 16) <= width) break
      const i = groups.findIndex((group) => group[0] === first)
      const left = groups[i],
        right = groups[i + 1]
      if (
        !left ||
        !right ||
        left.length > 1 ||
        right.length > 1 ||
        right.includes("title") ||
        widths[left[0]] ||
        widths[right[0]]
      )
        continue
      groups.splice(i, 2, [...left, ...right])
    }
  }
  return { groups, container, adaptive, toggle }
}

/** 只推荐撤掉一个条件后能实际找回的任务。 */
export function FilterRecovery({
  terms,
  tasks,
  matched,
  origin,
  status,
  change,
}: {
  terms: string[]
  tasks: RuntimeTaskEntry[]
  matched: RuntimeTaskEntry[]
  origin: string
  status: string
  change: (patch: { query?: string; allStatuses?: boolean; allOrigins?: boolean }) => void
}) {
  const fromSource = (task: RuntimeTaskEntry) => origin === "all" || runtimeTaskOrigin(task) === origin
  const fits = (task: RuntimeTaskEntry) => matchesRuntimeTask(task, terms.join(" "))
  const options = terms.map((term) => {
    const query = terms.filter((word) => word !== term).join(" ")
    return {
      label: term,
      count: matched.filter((task) => fromSource(task) && matchesRuntimeTask(task, query)).length,
      apply: () => change({ query }),
    }
  })
  if (status !== "all")
    options.push({
      label: "状态限制",
      count: tasks.filter((task) => fromSource(task) && fits(task)).length,
      apply: () => change({ allStatuses: true }),
    })
  if (origin !== "all")
    options.push({
      label: origin,
      count: matched.filter(fits).length,
      apply: () => change({ allOrigins: true }),
    })
  return (
    <div className="flex flex-wrap justify-center gap-1">
      {options
        .filter((option) => option.count)
        .map(({ label, count, apply }, i) => (
          <Button key={i} variant="link" size="sm" onClick={apply}>
            移除 {label} · {count} 项
          </Button>
        ))}
    </div>
  )
}

/** 工作台快捷键提示。编辑与其他弹窗优先消费键盘事件。 */
export function TaskShortcuts() {
  const [open, toggle] = useState(false)
  useEffect(() => {
    const keydown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        document.querySelector('[role="dialog"]') ||
        (event.target as Element)?.closest?.("input,textarea,select,[contenteditable]")
      )
        return
      if (event.key === "?") {
        event.preventDefault()
        toggle(true)
      }
      if (event.key === "/") {
        event.preventDefault()
        document.querySelector<HTMLInputElement>('[data-testid="runtime-task-search"]')?.focus()
      }
    }
    window.addEventListener("keydown", keydown)
    return () => window.removeEventListener("keydown", keydown)
  }, [])
  return (
    <>
      <Button size="icon-sm" variant="ghost" aria-label="快捷键" onClick={() => toggle(true)}>
        ?
      </Button>
      <Dialog open={open} onOpenChange={toggle}>
        <DialogContent>
          <DialogTitle>工作台快捷键</DialogTitle>
          <DialogDescription>编辑文字时保留输入框的按键行为。</DialogDescription>
          {[
            ["⌘ / Ctrl + K", "全局搜索"],
            ["/", "搜索任务"],
            ["Enter", "查看首个匹配"],
            ["J / K 或 ↓ / ↑", "桌面切换任务"],
            ["Esc", "清空搜索或关闭详情"],
            ["?", "快捷键"],
          ].map(([key, label]) => (
            <div className="flex justify-between text-sm" key={key}>
              {label}
              <kbd>{key}</kbd>
            </div>
          ))}
        </DialogContent>
      </Dialog>
    </>
  )
}
