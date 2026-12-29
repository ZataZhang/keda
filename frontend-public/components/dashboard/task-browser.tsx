"use client"

import { useState } from "react"
import { Bookmark, ChevronRight, X, CheckCircle2, CircleAlert, CircleDashed, Circle } from "lucide-react"
import { formatTaskDuration } from "@/lib/runtime-task"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Popover } from "radix-ui"
import type { RuntimeTaskEntry } from "@/lib/api/types"
import { deferredRetryHint } from "./runtime-task-observation"
import { runtimeTaskOrigin } from "@/lib/runtime-task"
import { displayStatus, runtimeStatusPresentation, type TaskDisplayStatus } from "./runtime-task-presentation"

import type { Field } from "./runtime-column-layout"
type View = {
  presentation?: {
    layout: { field: Field; visible: boolean; stacked: boolean }[]
    widths: Record<string, number>
    adaptive: boolean
    split: boolean
    paneWidth: number
  }

  query: string
  origin: "all" | ReturnType<typeof runtimeTaskOrigin>
  status: "all" | "active" | TaskDisplayStatus
  sort: { field: "status" | "origin" | "time" | "title"; direction: "asc" | "desc" }
}
type NamedView = View & { name: string }
const viewKey = "iar.console.taskViews.v1"

/** 保存当前查询与排序，不保存任务内容。 */
export function TaskViews({ view, restore }: { view: View; restore: (view: View) => void }) {
  const [views, setViews] = useState<NamedView[]>([])
  const [name, setName] = useState("")
  const [open, toggle] = useState(false)
  const [error, warn] = useState("")
  /** 打开时读取，避免跨标签页保存后看到旧列表。 */
  function loadViews(next: boolean) {
    toggle(next)
    if (!next || error) return
    try {
      const parsed = JSON.parse(localStorage.getItem(viewKey) ?? "[]")
      if (Array.isArray(parsed))
        setViews(
          parsed.filter(
            (v) =>
              typeof v?.name === "string" &&
              typeof v.query === "string" &&
              ["status", "time", "title", "origin"].includes(v.sort?.field) &&
              ["asc", "desc"].includes(v.sort.direction) &&
              typeof v.status === "string" &&
              typeof v.origin === "string"
          )
        )
    } catch {
      warn("无法读取已保存视图")
    }
  }
  /** 本地存储不可用时仍保留当前会话的视图。 */
  function change(next: NamedView[]) {
    setViews(next)
    try {
      localStorage.setItem(viewKey, JSON.stringify(next))
      warn("")
    } catch {
      warn("仅在本次会话中保存")
    }
  }
  return (
    <Popover.Root open={open} onOpenChange={loadViews}>
      <Popover.Trigger asChild>
        <Button size="sm" variant="outline">
          <Bookmark />
          视图
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="end"
          sideOffset={6}
          className="z-50 w-80 space-y-3 rounded-lg border bg-popover p-4 text-sm text-popover-foreground shadow-lg"
        >
          <strong>保存搜索、筛选与排序</strong>
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault()
              if (!name.trim()) return
              change([{ ...view, name: name.trim() }, ...views.filter((v) => v.name !== name.trim())])
              setName("")
            }}
          >
            <Input
              maxLength={48}
              aria-label="视图名称"
              placeholder="例如：待处理的 PRD"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
            <Button disabled={!name.trim()}>
              {views.some((v) => v.name === name.trim()) ? "覆盖" : "保存"}
            </Button>
          </form>
          {error && <p role="alert">{error}</p>}
          <div className="max-h-60 overflow-auto">
            {views.map((v) => (
              <div key={v.name} className="flex items-center gap-1">
                <button
                  className="flex-1 truncate p-2 text-left hover:bg-muted"
                  onClick={() => {
                    restore(v)
                    toggle(false)
                  }}
                >
                  {v.name}
                </button>
                <Button
                  size="icon-sm"
                  variant="ghost"
                  aria-label={"删除视图 " + v.name}
                  onClick={() => change(views.filter((other) => other !== v))}
                >
                  <X />
                </Button>
              </div>
            ))}
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

/** 让表格和分栏的匹配词使用相同的可见高亮规则。 */
export function MatchedText({ text, query }: { text: string; query: string }) {
  const terms = query
    .trim()
    .split(/\s+/)
    .filter(Boolean)
    .sort((a, b) => b.length - a.length)
  if (!terms.length) return text
  const parts = text.split(
    new RegExp("(" + terms.map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")", "gi")
  )
  return (
    <>
      {parts.map((part, i) =>
        i % 2 ? (
          <mark key={i} className="rounded-sm bg-amber-200 text-slate-950">
            {part}
          </mark>
        ) : (
          part
        )
      )}
    </>
  )
}

/** 紧凑任务行保留仓库、执行器、状态与耗时。 */
export function TaskPreview({
  showStatus,
  task,
  identity,
  query,
  current,
  onSelect,
}: {
  task: RuntimeTaskEntry
  showStatus: boolean
  identity: string
  query: string
  current: boolean
  onSelect: () => void
}) {
  const status = runtimeStatusPresentation(displayStatus(task), task.waiting_reason)
  const retry = deferredRetryHint(task)
  const failed = ["failed", "blocked"].includes(displayStatus(task))
  const done = task.status === "completed"
  const Icon = failed
    ? CircleAlert
    : done
      ? CheckCircle2
      : displayStatus(task) === "running"
        ? CircleDashed
        : Circle
  const agent = task.unclosed_invocation_executor || task.agent
  return (
    <button
      type="button"
      data-task-key={task.repo_id + "#" + task.issue_number}
      aria-current={current ? "true" : undefined}
      aria-label={[identity, task.issue_title, status.label, retry].filter(Boolean).join(" ")}
      className="grid w-full grid-cols-[1rem_1fr_auto] items-start gap-2 border-l-[3px] border-transparent px-4 py-3.5 text-left hover:bg-muted aria-current:border-primary aria-current:bg-primary/10"
      onClick={onSelect}
    >
      <Icon
        aria-label={status.label}
        className={
          "mt-0.5 size-4 " +
          (failed
            ? "text-destructive"
            : done
              ? "text-emerald-600"
              : displayStatus(task) === "running"
                ? "text-amber-600"
                : "text-primary")
        }
      />
      <span className="grid min-w-0 gap-1.5">
        <strong className="line-clamp-2 text-sm font-medium break-words">
          <MatchedText text={task.issue_title || "未记录标题"} query={query} />
        </strong>
        {retry && <span className="text-xs text-muted-foreground">{retry}</span>}
        <span className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
          <span className="mr-auto">
            <MatchedText text={identity} query={query} />
          </span>
          {showStatus && <span>{status.label}</span>}
          {agent && <MatchedText text={agent} query={query} />}
          <span className="tabular-nums">{formatTaskDuration(task.duration_seconds)}</span>
        </span>
      </span>
      <ChevronRight className="size-4 self-center text-muted-foreground" />
    </button>
  )
}
