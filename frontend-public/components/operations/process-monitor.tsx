"use client"

import { useEffect, useState, useRef, useCallback } from "react"
import Link from "next/link"
import { fetchProcesses, fetchProcessLog } from "@/lib/api/console"
import type { RunnerProcessRecord, RunnerProcessKind } from "@/lib/api/types"
import { useLogSearch } from "@/components/backlog/log-search"
import { useConsoleFilters } from "@/lib/console-filters"
import { includesTerms } from "@/lib/console-search"
import { Badge, type BadgeVariant } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { ConsoleToolbar } from "@/components/layout/console-page"
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet"

export const KIND_LABELS: Record<RunnerProcessKind, string> = {
  daemon: "daemon（实现队列）",
  memory_worker: "memory-worker（全机 loop 记忆）",
  run_once: "run（单轮）",
  blocked_continue: "blocked-continue",
}
const labels = {
  running: "运行中",
  stopped: "手动停止",
  failed: "异常退出",
  finished: "正常结束",
  unknown: "退出码未知",
  none: "无记录",
}
const tones: Record<keyof typeof labels, BadgeVariant> = {
  running: "ready",
  stopped: "default",
  failed: "error",
  finished: "default",
  unknown: "warning",
  none: "default",
}

/** 异常退出与人工停止分别归类，未知退出码不判为成功。 */
export function processState(record?: RunnerProcessRecord): keyof typeof labels {
  if (!record) return "none"
  if (record.status === "running" || record.status === "stopped") return record.status
  if (record.status === "killed") return "failed"
  return record.exit_code == null ? "unknown" : record.exit_code === 0 ? "finished" : "failed"
}

/** 仓库摘要按最近一次 daemon 启动判断，不混入单轮任务。 */
export function daemonFor(rows: RunnerProcessRecord[], repo: string) {
  return rows
    .filter((row) => row.repo_id === repo && row.kind === "daemon")
    .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))[0]
}

/** 统一展示仓库与进程的运行状态。 */
export function ProcessBadge({ record }: { record?: RunnerProcessRecord }) {
  const status = processState(record)
  return <Badge variant={tones[status]}>{labels[status]}</Badge>
}

/** 保留最后一次成功快照并标记读取故障，手动刷新使较早的请求失效。 */
export function useProcessMonitor() {
  const [rows, setRows] = useState<RunnerProcessRecord[] | null>(null)
  const [error, report] = useState("")
  const version = useRef(0)
  const refresh = useCallback(async () => {
    const id = ++version.current
    try {
      const records = await fetchProcesses()
      if (id === version.current) {
        setRows(records)
        report("")
      }
    } catch (reason) {
      if (id === version.current) report(reason instanceof Error ? reason.message : "无法加载进程列表")
    }
  }, [])
  useEffect(() => {
    let active = true
    let timer: number
    const poll = async () => {
      await refresh()
      if (active) timer = window.setTimeout(poll, 5000)
    }
    void poll()
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [refresh])
  const { read, update } = useConsoleFilters()
  const query = read("q"),
    status = read("status"),
    repo = read("repo")
  const records = rows ?? []
  const visible = records.filter(
    (row) =>
      (!repo || row.repo_id === repo) &&
      (!status || status === processState(row)) &&
      includesTerms(query, [
        row.repo_id,
        row.kind,
        KIND_LABELS[row.kind],
        String(row.pid),
        row.process_id,
        labels[processState(row)],
      ])
  )
  const selected = records.find((row) => row.process_id === read("log"))
  return {
    records,
    visible,
    repo,
    status,
    query,
    ready: rows !== null && !error,
    refresh,
    update,
    toolbar: (directory = false) => (
      <>
        <ConsoleToolbar>
          <Input
            type="search"
            className="min-w-40 flex-1"
            aria-label={directory ? "搜索仓库" : "搜索进程"}
            placeholder={directory ? "搜索仓库、路径或 PID" : "搜索仓库、进程类型或 PID"}
            value={query}
            onChange={(e) => update({ q: e.target.value })}
          />
          <NativeSelect
            aria-label={directory ? "最近 daemon 状态" : "进程状态"}
            value={status}
            onChange={(e) => update({ status: e.target.value })}
          >
            <option value="">{directory ? "全部 daemon 状态" : "全部状态"}</option>
            {Object.entries(labels)
              .filter(([key]) => directory || key !== "none")
              .map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
          </NativeSelect>
          {!directory && (
            <NativeSelect
              aria-label="按仓库筛选进程"
              value={repo}
              onChange={(e) => update({ repo: e.target.value }, true)}
            >
              <option value="">全部仓库</option>
              {[...new Set([repo, ...records.map((r) => r.repo_id)])].filter(Boolean).map((id) => (
                <option key={id}>{id}</option>
              ))}
            </NativeSelect>
          )}
          {(query || status || repo) && (
            <Button size="sm" variant="ghost" onClick={() => update({ repo: "", status: "", q: "" })}>
              {repo ? "显示全部仓库" : "清空筛选"}
            </Button>
          )}
        </ConsoleToolbar>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            进程状态更新失败，已有记录可能过期。{error}
          </p>
        )}
        {!rows && !error && <p className="text-sm text-muted-foreground">读取进程中…</p>}
        {selected && (
          <ProcessLog
            key={selected.process_id}
            record={selected}
            running={records.find(
              (r) => r.repo_id === selected.repo_id && r.kind === selected.kind && r.status === "running"
            )}
            close={() => update({ log: "" })}
          />
        )}
      </>
    ),
  }
}

/** 展示最近 daemon 和所有活跃进程，日志始终按稳定进程 ID 读取。 */
export function RepositoryProcesses({ records, repo }: { records: RunnerProcessRecord[]; repo: string }) {
  const latest = daemonFor(records, repo)
  const { update } = useConsoleFilters()
  const count = records.filter((row) => row.repo_id === repo && row.status === "running").length
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <ProcessBadge record={latest} />
      {latest && (
        <button
          className="text-primary hover:underline"
          onClick={() => update({ log: latest.process_id }, true)}
        >
          日志 · PID {latest.pid}
        </button>
      )}
      <Link
        className="text-primary hover:underline"
        href={{ pathname: "/app/processes/", query: { repo } }}
      >
        进程 · {count} 运行中 ↗
      </Link>
    </div>
  )
}

/** 独立日志会话保留历史 PID，重启后展示对应的新 PID。 */
function ProcessLog({
  record,
  running,
  close,
}: {
  record: RunnerProcessRecord
  running?: RunnerProcessRecord
  close: () => void
}) {
  const id = record.process_id
  const [paused, pause] = useState(false),
    [error, report] = useState("")
  const [logContent, setLogContent] = useState("")
  const search = useLogSearch(logContent)
  const offsetRef = useRef(0)
  const containerRef = useRef<HTMLPreElement | null>(null)

  useEffect(() => {
    if (paused) return
    let cancelled = false

    /** 上一次读取完成后才安排下一次，避免重复拼接。 */
    async function pollLog() {
      if (cancelled) {
        return
      }
      try {
        const chunk = await fetchProcessLog(id, offsetRef.current)
        if (cancelled) {
          return
        }
        report("")
        if (chunk.content) {
          offsetRef.current = chunk.next_offset
          setLogContent((current) => {
            const merged = current + chunk.content
            // 防止超长日志拖垮页面，只保留尾部 ~200KB。
            return merged.length > 200_000 ? merged.slice(-200_000) : merged
          })
        }
      } catch (error) {
        if (!cancelled) {
          report(error instanceof Error ? error.message : "读取日志失败。")
        }
      }
    }

    let timer: number
    const next = async () => {
      await pollLog()
      if (!cancelled) timer = window.setTimeout(next, 2500)
    }
    void next()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [id, paused])

  useEffect(() => {
    const container = containerRef.current
    if (container && !search.query) {
      container.scrollTop = container.scrollHeight
    }
  }, [logContent, search.query])

  return (
    <Sheet open onOpenChange={(open) => !open && close()}>
      <SheetContent side="right" className="w-full sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="text-sm">
            {record
              ? `日志：${record.repo_id} / ${KIND_LABELS[record.kind]}（${record.process_id}）`
              : "日志"}
          </SheetTitle>
        </SheetHeader>
        {/* 行首 [HH:MM:SS] 由 runner 机器写入，不含日期/时区，浏览器无法可靠
            换算，原样展示不做转换（见 docs/guides/agent-runner.md）。 */}
        <p className="px-4 pb-2 text-xs text-slate-400">
          行首时间 [HH:MM:SS] 为 runner 机器的本地墙钟，不含时区，未做浏览器时区换算。
        </p>
        <div className="flex flex-wrap items-center gap-3 px-4 text-xs">
          <ProcessBadge record={record} /> PID {record.pid}
          {running && running.process_id !== id && <span>当前运行 PID {running.pid}</span>}
          <Button size="sm" variant="outline" onClick={() => pause(!paused)}>
            {paused ? "继续跟随" : "暂停跟随"}
          </Button>
        </div>
        <div className="px-4">{search.controls}</div>
        {error && <p role="alert">{error}</p>}
        <pre
          ref={containerRef}
          className="mx-4 mb-4 h-[80vh] overflow-auto rounded-md bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-100"
        >
          {search.output || "（暂无输出）"}
        </pre>
      </SheetContent>
    </Sheet>
  )
}

/** 进程记录和仓库列表共用列标题样式。 */
export function OperationsHeader({ columns }: { columns: string[] }) {
  return (
    <thead>
      <tr className="border-b text-xs text-muted-foreground">
        {columns.map((label) => (
          <th scope="col" key={label} className="py-2 pr-3 whitespace-nowrap">
            {label}
          </th>
        ))}
      </tr>
    </thead>
  )
}
