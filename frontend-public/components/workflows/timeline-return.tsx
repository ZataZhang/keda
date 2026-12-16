"use client"

import { useSearchParams } from "next/navigation"
import { Button } from "@/components/ui/button"

/** 重新挂载任务中心，让面板和任务定位共同消费本次返回参数。 */
export function TimelineReturn() {
  const params = useSearchParams()
  const task = params.get("returnTask")
  if (!task) return null
  const query = new URLSearchParams({
    task,
    panel: params.get("returnPanel") === "overview" ? "overview" : "timeline",
  })
  for (const [source, target] of [
    ["returnCall", "invocation"],
    ["returnEvent", "timelineEvent"],
    ["returnTop", "timelineTop"],
  ]) {
    const value = params.get(source)
    if (value) query.set(target, value)
  }
  return (
    <Button size="sm" variant="outline" asChild>
      <a
        href={"/app/dashboard/?" + query}
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return
          event.preventDefault()
          window.location.replace(event.currentTarget.href)
        }}
      >
        ← 返回任务时间线
      </a>
    </Button>
  )
}
