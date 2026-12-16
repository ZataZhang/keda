"use client"

import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { Button } from "@/components/ui/button"

/** 只返回固定的任务中心路径，携带原任务的时间线定位信息。 */
export function TimelineReturn() {
  const params = useSearchParams()
  const task = params.get("returnTask")
  if (!task) return null
  return (
    <Button size="sm" variant="outline" asChild>
      <Link
        replace
        href={{
          pathname: "/app/dashboard/",
          query: {
            task,
            panel: params.get("returnPanel") === "overview" ? "overview" : "timeline",
            invocation: params.get("returnCall") || undefined,
            timelineEvent: params.get("returnEvent") || undefined,
            timelineTop: params.get("returnTop") || undefined,
          },
        }}
      >
        ← 返回任务时间线
      </Link>
    </Button>
  )
}
