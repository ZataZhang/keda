"use client"
import { useEffect } from "react"
import { useSearchParams } from "next/navigation"
import { toast } from "sonner"
import type { RuntimeTaskSummary, RuntimeTaskEntry } from "@/lib/api/types"
import { runtimeTaskKey } from "./runtime-task-list"

/** 消费命令面板的任务定位请求，保留当前筛选与排序。 */
export function TaskJump({
  summary,
  choose,
  setView,
}: {
  summary: RuntimeTaskSummary | null
  choose: (task: RuntimeTaskEntry) => void
  setView: (view: "runtime") => void
}) {
  const key = useSearchParams().get("task")
  useEffect(() => {
    if (!key || !summary) return
    const url = new URL(location.href)
    if (url.searchParams.get("task") !== key) return
    const task = summary.tasks.find((row) => runtimeTaskKey(row) === key)
    if (task) {
      setView("runtime")
      choose(task)
    } else toast.info("当前任务快照未包含该任务。")
    if (task && (url.searchParams.has("invocation") || url.searchParams.has("timelineEvent")))
      url.searchParams.set("logTask", key)
    if (!task) {
      url.searchParams.delete("panel")
      url.searchParams.delete("invocation")
      url.searchParams.delete("timelineEvent")
      url.searchParams.delete("timelineTop")
    }
    url.searchParams.delete("task")
    window.history.replaceState(null, "", url)
  }, [key, summary, choose, setView])
  return null
}
