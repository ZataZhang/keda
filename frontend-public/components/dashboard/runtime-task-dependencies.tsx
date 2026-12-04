"use client"

import type { RuntimeTaskEntry } from "@/lib/api/types"
import { handleExternalLinkClick } from "@/lib/open-external"
import { runtimeStatusPresentation } from "./runtime-task-presentation"

/** 展示声明的上游任务；快照缺失时明确保留未知状态。 */
export function RuntimeTaskDependencies({
  task,
  tasks = [],
  showPolicy = true,
}: {
  task: RuntimeTaskEntry
  tasks?: RuntimeTaskEntry[]
  showPolicy?: boolean
}) {
  if (!task.dependency_issues?.length) return null
  return (
    <span
      className="flex w-full flex-wrap gap-1 text-xs"
      data-testid="runtime-task-dependencies"
    >
      {showPolicy ? <RuntimeTaskDependencyPolicy task={task} /> : null}
      {task.dependency_issues.map((number) => {
        const upstream = tasks.find(
          (candidate) =>
            candidate.repo_id === task.repo_id &&
            candidate.issue_number === number
        )
        const stateLabel = upstream
          ? runtimeStatusPresentation(upstream.status, upstream.waiting_reason)
              .label
          : "状态未知"
        const url =
          upstream?.issue_url ??
          (task.issue_url && /\/issues\/\d+$/.test(task.issue_url)
            ? task.issue_url.replace(/\/issues\/\d+$/, `/issues/${number}`)
            : null)
        return url ? (
          <a
            key={number}
            href={url}
            target="_blank"
            rel="noreferrer"
            onClick={handleExternalLinkClick}
            className="text-primary underline"
          >
            依赖 #{number} · {stateLabel}
          </a>
        ) : (
          <span key={number}>
            依赖 #{number} · {stateLabel}
          </span>
        )
      })}
    </span>
  )
}

/** 展示与 Runner 一致的依赖放行条件。 */
export function RuntimeTaskDependencyPolicy({
  task,
}: {
  task: RuntimeTaskEntry
}) {
  return (
    <span
      className="block w-full text-muted-foreground"
      data-testid="runtime-task-dependency-policy"
    >
      {task.dependency_sequence === "stack"
        ? "分支接续：上游分支存在开放或已合并 PR 后可认领，无需等待合并。"
        : task.dependency_sequence === "via-main"
          ? "主线串行：等待上游 Issue 关闭（通常在 PR 合并后），再认领。"
          : "放行条件待同步"}
    </span>
  )
}
