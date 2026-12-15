"use client"
import { useEffect, useState } from "react"
import Link from "next/link"
import { Search } from "lucide-react"
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Button } from "@/components/ui/button"
import { includesTerms } from "@/lib/console-search"
import { recentTasks } from "@/components/dashboard/task-tools"
import { matchesRuntimeTask } from "@/lib/runtime-task"
import { fetchEvaluationRuns, fetchRuntimeTasks } from "@/lib/api/console"
import type { EvaluationRun, RuntimeTaskEntry } from "@/lib/api/types"

/** 按需查询已有任务快照，不刷新交付证据或触发运行。 */
export function ConsoleSearch({
  pages,
  collapsed,
}: {
  pages: { href: string; label: string }[]
  collapsed: boolean
}) {
  const [open, toggle] = useState(false)
  const [cursor, move] = useState(0)
  const [query, search] = useState("")
  const [runs, setRuns] = useState<EvaluationRun[]>([])
  const [tasks, show] = useState<RuntimeTaskEntry[] | null>([])
  useEffect(() => {
    /** 已有对话框打开时保留其快捷键。 */
    function shortcut(event: KeyboardEvent) {
      if (
        (event.metaKey || event.ctrlKey) &&
        event.key.toLowerCase() === "k" &&
        !document.querySelector('[role="dialog"][data-state="open"]')
      ) {
        event.preventDefault()
        toggle(true)
      }
    }
    window.addEventListener("keydown", shortcut)
    return () => window.removeEventListener("keydown", shortcut)
  }, [])
  useEffect(() => {
    if (!open) return
    let active = true
    fetchEvaluationRuns()
      .then((rows) => {
        if (active) setRuns(rows)
      })
      .catch(() => {
        if (active) setRuns([])
      })
    fetchRuntimeTasks(false)
      .then((rows) => {
        if (active) show(rows.tasks)
      })
      .catch(() => {
        if (active) show(null)
      })
    return () => {
      active = false
    }
  }, [open])
  const recent = !query && open ? recentTasks() : []
  const matchingTasks = (tasks ?? []).filter((task) =>
    matchesRuntimeTask(task, query.replace(/执行日志|查看日志/g, ""))
  )
  const taskLinks = matchingTasks
    .flatMap((task) => {
      const key = task.repo_id + "#" + task.issue_number
      const label = key + " " + (task.issue_title ?? "")
      const link = {
        href: "/app/dashboard/?" + new URLSearchParams({ task: key, panel: "overview" }),
        label,
      }
      const order = recent.indexOf(key)
      if (!query)
        return [{ ...link, label: order >= 0 ? "最近 · " + label : label, order: order < 0 ? 10 : order }]
      const log = {
        href: "/app/dashboard/?" + new URLSearchParams({ task: key, panel: "logs" }),
        label: key + " · 执行日志",
        order: 10,
      }
      return /执行日志|查看日志/.test(query) ? [log] : [{ ...link, order: 10 }, log]
    })
    .sort((a, b) => a.order - b.order)
  const results = [
    ...taskLinks.filter((entry) => entry.order < 10),
    ...[
      ...pages,
      { href: "/app/dashboard/?view=table", label: "切换到表格" },
      { href: "/app/dashboard/?view=split", label: "切换到分栏" },
      { href: "/app/dashboard/?queue=blocked", label: "待我处理 · 阻塞任务" },
      { href: "/app/backlog/?create=issue", label: "一句话建 Issue" },
      { href: "/app/settings/?tab=cost", label: "调整估算单价" },
      { href: "/app/settings/lifecycle/", label: "管理执行预设" },
      { href: "/app/evaluations/#evaluation-history", label: "实测历史" },
    ].filter((entry) => includesTerms(query, [entry.label, entry.href])),
    ...runs
      .filter((run) => query.trim() && includesTerms(query, ["Run", run.run_id, run.suite_id]))
      .map((run) => ({
        href: "/app/evaluations/?" + new URLSearchParams({ run: run.run_id }) + "#evaluation-history",
        label: "Run " + run.run_id + " · " + run.suite_id,
      })),
    ...taskLinks.filter((entry) => entry.order === 10),
  ].slice(0, 35)
  const activeIndex = Math.min(cursor, results.length - 1)
  return (
    <>
      <Button
        variant="outline"
        className="shrink-0 border-border bg-transparent text-muted-foreground shadow-none max-md:size-9 md:mb-3 md:w-full md:px-2"
        aria-label="搜索页面与任务"
        title="⌘ K / Ctrl K"
        onClick={() => toggle(true)}
      >
        <Search />
        {!collapsed && (
          <>
            <span className="hidden md:block">搜索</span>
            <kbd className="ml-auto hidden text-xs text-muted-foreground md:block">⌘ K</kbd>
          </>
        )}
      </Button>
      <Dialog
        open={open}
        onOpenChange={(value) => {
          toggle(value)
          if (!value) {
            search("")
            move(0)
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>搜索页面与任务</DialogTitle>
            <DialogDescription>选择页面，或按仓库和 Issue 打开任务详情。</DialogDescription>
          </DialogHeader>
          <Input
            type="search"
            value={query}
            onChange={(e) => {
              search(e.target.value)
              move(0)
            }}
            placeholder="页面、仓库、Issue、标题或评测 Run"
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing) return
              const links =
                e.currentTarget.parentElement?.querySelectorAll<HTMLAnchorElement>("[data-console-result]")
              if (!links?.length) return
              if (e.key === "Enter") {
                e.preventDefault()
                links[activeIndex]?.click()
              }
              if (["ArrowUp", "ArrowDown"].includes(e.key)) {
                e.preventDefault()
                const next = (activeIndex + (e.key === "ArrowUp" ? -1 : 1) + links.length) % links.length
                move(next)
                links[next]?.scrollIntoView({ block: "nearest" })
              }
            }}
          />
          <div className="max-h-[50dvh] overflow-auto">
            {results.map((entry, index) => (
              <Link
                key={entry.href}
                href={entry.href}
                data-console-result
                aria-current={index === activeIndex ? "true" : undefined}
                className="block rounded-md p-2 text-sm hover:bg-muted focus:bg-muted aria-current:bg-primary/10"
                onClick={(event) => {
                  const target = new URL(event.currentTarget.href)
                  if (target.pathname === location.pathname && !target.searchParams.has("task")) {
                    event.preventDefault()
                    window.history.pushState(null, "", target)
                    window.dispatchEvent(new Event("kc:filters"))
                    if (target.hash) document.getElementById(target.hash.slice(1))?.scrollIntoView()
                  }
                  if (
                    target.searchParams.has("task") &&
                    target.pathname.replace(/\/$/, "") === location.pathname.replace(/\/$/, "")
                  ) {
                    event.preventDefault()
                    window.history.replaceState(null, "", target)
                  }
                  if (target.pathname === location.pathname && target.pathname.includes("/dashboard"))
                    window.dispatchEvent(new Event("kc:task-command"))
                  move(0)
                  toggle(false)
                  search("")
                }}
              >
                {entry.label}
              </Link>
            ))}
            {!tasks && <p>任务快照暂不可用</p>}
            {!results.length && <p>无匹配结果</p>}
          </div>
        </DialogContent>
      </Dialog>
    </>
  )
}
