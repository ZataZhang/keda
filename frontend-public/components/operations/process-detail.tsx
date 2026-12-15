import Link from "next/link"
import { useState } from "react"
import { Sheet, SheetContent, SheetTitle, SheetHeader, SheetDescription } from "@/components/ui/sheet"
import { consoleTabClassName } from "@/components/layout/console-page"
import { Button } from "@/components/ui/button"
import { runtimeStatusPresentation } from "@/components/dashboard/runtime-task-presentation"
import { runtimePhaseLabel } from "@/components/dashboard/runtime-task-phase"
import type { RunnerProcessRecord, RuntimeTaskEntry } from "@/lib/api/types"
import { formatLocalDateTime } from "@/lib/utils"
import { ProcessBadge, ProcessLogContent, KIND_LABELS } from "./process-monitor"
import { exitReason, processDuration } from "./process-view"

/** 任务链接打开对应 Issue 的执行过程。 */
export function TaskLink({ task, full = false }: { task: RuntimeTaskEntry; full?: boolean }) {
  return (
    <Link
      href={{
        pathname: "/app/dashboard/",
        query: { task: task.task_key || task.repo_id + "#" + task.issue_number, panel: "timeline" },
      }}
      className="hover:text-primary hover:underline"
      title={task.issue_title ?? undefined}
    >
      #{task.issue_number} {runtimeStatusPresentation(task.status, task.waiting_reason).label}
      {full && <span className="ml-2">{task.issue_title}</span>}
    </Link>
  )
}

/** 同一抽屉中查看进程身份、仓库任务、指定日志和历史。 */
export function ProcessDetail({
  record,
  records,
  path,
  tasks,
  notice,
  reason,
  initialLog,
  initialTasks,
  close,
  showLog,
}: {
  record: RunnerProcessRecord
  records: RunnerProcessRecord[]
  path?: string
  tasks?: RuntimeTaskEntry[]
  notice: string
  reason?: string
  initialLog: boolean
  initialTasks: boolean
  close: () => void
  showLog: (id: string) => void
}) {
  const [tab, setTab] = useState(initialLog ? "日志" : initialTasks ? "仓库任务" : "概览")
  const [limit, setLimit] = useState(50)
  const repoRecords = records.filter((row) => row.repo_id === record.repo_id)
  const running = repoRecords.find((row) => row.status === "running" && row.kind === record.kind)
  const past = repoRecords.filter((row) => row.status !== "running")
  const diagnosis = reason || exitReason(record)
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <SheetContent className="w-full sm:max-w-2xl">
        <SheetHeader className="pr-12 pb-0">
          <SheetTitle className="break-all">{record.repo_id}</SheetTitle>
          <SheetDescription>
            {KIND_LABELS[record.kind] || record.kind} · PID {record.pid}
          </SheetDescription>
        </SheetHeader>
        <div className="flex shrink-0 overflow-x-auto border-b px-2">
          {["概览", "仓库任务", "日志", "运行历史"].map((name) => (
            <button
              key={name}
              aria-pressed={tab === name}
              className={consoleTabClassName(tab === name) + " whitespace-nowrap"}
              onClick={() => setTab(name)}
            >
              {name}
            </button>
          ))}
        </div>
        {tab === "日志" ? (
          <ProcessLogContent record={record} running={running} />
        ) : (
          <div className="min-h-0 overflow-y-auto px-5 pb-5 text-sm [overflow-wrap:anywhere]">
            {tab === "概览" ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-3">
                  <ProcessBadge record={record} />
                  {diagnosis && (
                    <span className="text-amber-700 dark:text-amber-400">{diagnosis}，可查看日志核对。</span>
                  )}
                </div>
                <dl className="divide-y">
                  {Object.entries({
                    运行时长: processDuration(record),
                    启动时间: formatLocalDateTime(record.started_at),
                    结束时间: formatLocalDateTime(record.stopped_at),
                    退出码: record.exit_code ?? "—",
                    "进程 ID": record.process_id,
                    仓库注册路径: path || "—",
                    日志路径: record.log_path || "—",
                  }).map(([label, value]) => (
                    <div className="grid grid-cols-[6rem_minmax(0,1fr)] gap-3 py-3" key={label}>
                      <dt className="text-muted-foreground">{label}</dt>
                      <dd>{value}</dd>
                    </div>
                  ))}
                </dl>
                <p className="mt-3 text-xs text-muted-foreground">
                  运行状态来自系统进程存活检查，不能据此确认任务是否有进展。
                </p>
              </>
            ) : tab === "仓库任务" ? (
              <>
                <p className="mb-3 text-xs text-muted-foreground">
                  当前仓库的看板快照，无法确认任务由此 PID 执行。{notice}
                </p>
                {!tasks?.length && <p>{tasks ? "暂无活跃任务" : notice || "正在读取…"}</p>}
                {tasks?.map((task) => (
                  <div key={task.task_key} className="space-y-2 border-b py-3">
                    <TaskLink task={task} full />
                    <p className="text-xs text-muted-foreground">
                      {[
                        runtimePhaseLabel(task.phase),
                        task.unclosed_invocation_executor || task.agent,
                        task.unclosed_invocation_model || task.model,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </p>
                  </div>
                ))}
              </>
            ) : (
              <>
                <p className="mb-2 text-xs text-muted-foreground">
                  该仓库已结束的托管进程 · {past.length} 条
                </p>
                {past.slice(0, limit).map((row) => (
                  <div key={row.process_id} className="flex flex-wrap items-center gap-2 border-b py-3">
                    <div className="mr-auto">
                      <p>
                        {row.kind} · PID {row.pid}
                      </p>
                      <p className="text-xs text-muted-foreground">{formatLocalDateTime(row.started_at)}</p>
                    </div>
                    <ProcessBadge record={row} />
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setTab("日志")
                        showLog(row.process_id)
                      }}
                    >
                      日志
                    </Button>
                  </div>
                ))}
                {past.length > limit && (
                  <Button variant="ghost" onClick={() => setLimit(limit + 50)}>
                    再加载 50 条
                  </Button>
                )}
              </>
            )}
          </div>
        )}
      </SheetContent>
    </Sheet>
  )
}
