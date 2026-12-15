"use client"

import { useState, useRef } from "react"
import { Ellipsis, RefreshCw, ChevronLeft, ChevronRight } from "lucide-react"
import {
  ConsolePage,
  ConsolePageHeader,
  ConsoleSectionTabs,
  consoleTabClassName,
  ConsoleToolbar,
} from "@/components/layout/console-page"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu"
import { StartProcessSheet } from "@/components/operations/start-process-sheet"
import { Input } from "@/components/ui/input"
import {
  useProcessMonitor,
  ProcessBadge,
  processState,
  processLabels,
  KIND_LABELS,
} from "@/components/operations/process-monitor"
import { useProcessActions } from "@/components/operations/process-actions"
import { ProcessDetail, TaskLink } from "@/components/operations/process-detail"
import {
  processDuration,
  processGroups,
  useRepositoryTasks,
  exitReason,
} from "@/components/operations/process-view"
import { useRepositorySelection } from "@/lib/console-repository-selection"
import { includesTerms } from "@/lib/console-search"
import { formatLocalDateTime } from "@/lib/utils"
import type { RunnerProcessRecord } from "@/lib/api/types"

const pageSize = 50
const columns =
  "grid items-center gap-x-3 gap-y-2 px-2 grid-cols-[minmax(0,1fr)_auto] @[44rem]:grid-cols-[minmax(0,1.2fr)_6rem_minmax(0,1fr)_9rem_5.5rem]"

/** 默认只展示运行中进程，历史记录与操作均以稳定进程 ID 为准。 */
export default function ProcessesPage() {
  const { read, update, records, repo, query, status, ready, error, loading, refresh } = useProcessMonitor()
  const selection = useRepositorySelection()
  const { repositories, enabledRepositories: enabled, loading: loadingRepos } = selection
  const { live, history, alerts, problems, daemonCounts } = processGroups(
    records,
    new Set(enabled.map((r) => r.repo_id))
  )
  const { tasks, notice } = useRepositoryTasks()
  const { busy, failures, apply } = useProcessActions(refresh)
  const [batch, setBatch] = useState(false)
  const [checked, setChecked] = useState<string[]>([])
  const mode = read("view") || (status && status !== "running" ? "history" : "live")
  const past = mode === "history",
    running = !past && mode !== "alerts"
  const chosenKind = read("kind"),
    date = past ? read("date") : ""
  const missing = enabled.filter((entry) => !daemonCounts.has(entry.repo_id))
  const available = missing.filter((entry) => entry.path_exists !== false)
  const eligible = (row: RunnerProcessRecord) =>
    row.kind === "daemon" &&
    daemonCounts.get(row.repo_id) === 1 &&
    enabled.some((entry) => entry.repo_id === row.repo_id && entry.path_exists !== false)
  const filter = (patch: Record<string, string>) => {
    setChecked([])
    update({ page: "", ...patch })
  }
  const candidates = (running ? live : past ? history : alerts).filter((row) => {
    if (
      (repo && row.repo_id !== repo) ||
      (chosenKind && row.kind !== chosenKind) ||
      (status && processState(row) !== status)
    )
      return false
    if (date && formatLocalDateTime(row.started_at).slice(0, 10) !== date) return false
    return (
      !query ||
      includesTerms(query, [
        row.repo_id,
        row.kind,
        KIND_LABELS[row.kind],
        String(row.pid),
        row.process_id,
        processLabels[processState(row)],
        ...(row.status === "running"
          ? (tasks
              ?.get(row.repo_id)
              ?.map((task) => "#" + task.issue_number + " " + (task.issue_title ?? "")) ?? [])
          : []),
      ])
    )
  })
  if (past && read("group") === "repo") candidates.sort((a, b) => a.repo_id.localeCompare(b.repo_id))
  const pages = Math.max(1, Math.ceil(candidates.length / pageSize))
  const page = Math.max(1, Math.min(pages, parseInt(read("page")) || 1))
  const rows = candidates.slice((page - 1) * pageSize, page * pageSize)
  const selected = running ? candidates.filter((row) => checked.includes(row.process_id)) : []
  const table = useRef<HTMLElement>(null)
  const detailId = read("log") || read("process")
  const detail = detailId ? records.find((row) => row.process_id === detailId) : undefined
  const showLog = (id: string) => update({ log: id, process: "" })
  const blocked = busy || !ready
  const batchAction = async (verb: "重启" | "停止") => {
    if (await apply({ verb, rows: selected })) {
      setBatch(false)
      setChecked([])
    }
  }
  const startMissing = () =>
    apply({ verb: "启动", rows: available.map((entry) => ({ repo_id: entry.repo_id, kind: "daemon" })) })
  const go = (n: number) => {
    update({ page: String(n) })
    table.current?.scrollIntoView({ block: "start" })
  }
  return (
    <ConsolePage>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <ConsolePageHeader title="托管进程" />
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="icon-sm" aria-label="刷新进程" onClick={() => void refresh()}>
            <RefreshCw />
          </Button>
          {running && (
            <Button
              variant="ghost"
              size="sm"
              disabled={busy}
              onClick={() => {
                setBatch(!batch)
                setChecked([])
              }}
            >
              {batch ? "取消批量" : "批量管理"}
            </Button>
          )}
          <StartProcessSheet
            selection={selection}
            daemonCounts={daemonCounts}
            blocked={blocked}
            apply={apply}
            startMissing={startMissing}
            count={available.length}
            repo={repo}
          />
        </div>
      </div>
      <ConsoleSectionTabs aria-label="进程视图">
        {(
          [
            ["live", "运行中", live],
            ["alerts", "需关注", alerts],
            ["history", "运行历史", history],
          ] as const
        ).map(([id, label, group]) => (
          <button
            key={id}
            aria-pressed={mode === id}
            className={consoleTabClassName(mode === id)}
            onClick={() => {
              setBatch(false)
              filter({ view: id, status: "", date: "", group: "" })
            }}
          >
            {label} <span className="ml-1 text-xs tabular-nums">{group.length}</span>
          </button>
        ))}
      </ConsoleSectionTabs>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          进程状态读取失败，已有记录可能过期。{error}
        </p>
      )}
      {ready && !loadingRepos && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
          <span>
            已启用仓库 <b className="text-foreground">{enabled.length}</b>
          </span>
          <span>
            托管守护进程覆盖{" "}
            <b className="text-foreground">
              {enabled.length - missing.length} / {enabled.length}
            </b>
          </span>
          {missing.length > 0 && (
            <details className="group min-w-0 open:basis-full">
              <summary className="cursor-pointer text-amber-700 dark:text-amber-400">
                {missing.length} 个仓库未运行托管守护进程
              </summary>
              <div className="mt-2 divide-y rounded-md border px-3">
                {missing.map((entry) => (
                  <div className="flex items-center justify-between gap-2 py-2" key={entry.repo_id}>
                    <span className="break-all">{entry.repo_id}</span>
                    {entry.path_exists === false ? (
                      "路径不存在"
                    ) : (
                      <Button
                        disabled={blocked}
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          void apply({ verb: "启动", rows: [{ repo_id: entry.repo_id, kind: "daemon" }] })
                        }
                      >
                        启动
                      </Button>
                    )}
                  </div>
                ))}
              </div>
            </details>
          )}
          {available.length > 0 && (
            <button
              className="text-primary hover:underline"
              disabled={blocked}
              onClick={() => void startMissing()}
            >
              补齐 {available.length} 个
            </button>
          )}
          <span className="ml-auto">进程每 5 秒刷新</span>
        </div>
      )}
      {!!failures.length && (
        <div role="alert" className="text-xs break-all text-destructive">
          {failures.map((failure, i) => (
            <p key={i}>{failure}</p>
          ))}
        </div>
      )}
      <section className="@container min-w-0 scroll-mt-14 space-y-3" ref={table} aria-label="进程列表">
        <ConsoleToolbar>
          <Input
            type="search"
            className="basis-full @[38rem]:min-w-44 @[38rem]:flex-1"
            aria-label="搜索进程"
            placeholder={past ? "搜索仓库或 PID" : "搜索仓库、PID 或仓库任务"}
            value={query}
            onChange={(e) => filter({ q: e.target.value })}
          />
          <NativeSelect
            aria-label="按仓库筛选进程"
            value={repo}
            className="flex-1 @[38rem]:max-w-40"
            onChange={(e) => filter({ repo: e.target.value })}
          >
            <option value="">全部仓库</option>
            {[...new Set([repo, ...repositories.map((r) => r.repo_id), ...records.map((r) => r.repo_id)])]
              .filter(Boolean)
              .sort()
              .map((id) => (
                <option key={id}>{id}</option>
              ))}
          </NativeSelect>
          <NativeSelect
            aria-label="按进程类型筛选"
            value={chosenKind}
            className="flex-1 @[38rem]:max-w-40"
            onChange={(e) => filter({ kind: e.target.value })}
          >
            <option value="">全部类型</option>
            {[...new Set([...Object.keys(KIND_LABELS), ...records.map((row) => row.kind)])].map((k) => (
              <option key={k} value={k}>
                {KIND_LABELS[k as keyof typeof KIND_LABELS] || k}
              </option>
            ))}
          </NativeSelect>
          {past && (
            <>
              <NativeSelect
                aria-label="进程状态"
                value={status}
                onChange={(e) => filter({ status: e.target.value })}
              >
                <option value="">全部状态</option>
                {Object.entries(processLabels)
                  .filter(([k]) => !["none", "running"].includes(k))
                  .map(([k, label]) => (
                    <option key={k} value={k}>
                      {label}
                    </option>
                  ))}
              </NativeSelect>
              <Input
                type="date"
                className="w-40"
                aria-label="本地启动日期"
                value={date}
                onChange={(e) => filter({ date: e.target.value })}
              />
              <Button
                variant="ghost"
                size="sm"
                aria-pressed={read("group") === "repo"}
                className="aria-pressed:bg-muted"
                onClick={() => filter({ group: read("group") === "repo" ? "" : "repo" })}
              >
                按仓库分组
              </Button>
            </>
          )}
          {(query || status || repo || chosenKind || date) && (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => filter({ repo: "", status: "", q: "", kind: "", date: "" })}
            >
              {repo ? "显示全部仓库" : "清空筛选"}
            </Button>
          )}
        </ConsoleToolbar>
        {running && notice && <p className="text-xs text-muted-foreground">{notice}</p>}
        {mode === "alerts" && (
          <p className="text-xs text-muted-foreground">
            列出重复的守护进程，以及已启用仓库最近异常结束且尚未恢复的守护进程。其他退出记录可在运行历史中筛选。
          </p>
        )}
        {batch && running && (
          <ConsoleToolbar>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setChecked(candidates.map((r) => r.process_id))}
            >
              全选筛选结果
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setChecked([])}>
              清空选择
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={blocked || !selected.length || !selected.every(eligible)}
              onClick={() => void batchAction("重启")}
            >
              重启守护进程 ({selected.length})
            </Button>
            <Button
              size="sm"
              variant="ghost"
              className="text-destructive"
              disabled={blocked || !selected.length}
              onClick={() => void batchAction("停止")}
            >
              停止所选 ({selected.length})
            </Button>
          </ConsoleToolbar>
        )}
        <div className="divide-y border-y">
          <div className={columns + " hidden bg-muted/50 py-2 text-xs text-muted-foreground @[44rem]:grid"}>
            <span>仓库 / 进程</span>
            <span>状态</span>
            <span>{running ? "仓库任务" : past ? "退出信息" : "关注原因"}</span>
            <span>时长 / 启动时间</span>
            <span className="pr-2 text-right">操作</span>
          </div>
          {!rows.length && (
            <p className="py-10 text-center text-sm text-muted-foreground">
              {loading
                ? "读取进程中…"
                : !ready
                  ? "暂无可用记录"
                  : mode === "alerts"
                    ? "暂无符合条件的异常"
                    : "没有符合条件的进程。"}
            </p>
          )}
          {rows.map((row, index) => {
            const id = row.process_id
            const active = row.status === "running"
            const related = tasks?.get(row.repo_id)
            const canStart =
              row.kind === "daemon" && !active && available.some((r) => r.repo_id === row.repo_id)
            return (
              <div key={id}>
                {past && read("group") === "repo" && rows[index - 1]?.repo_id !== row.repo_id && (
                  <p className="bg-muted/50 px-2 py-1.5 text-xs font-medium break-all">{row.repo_id}</p>
                )}
                <div data-testid="process-row" className={columns + " py-3 text-xs hover:bg-muted/30"}>
                  <div className="flex min-w-0 items-center gap-2">
                    {batch && running && (
                      <input
                        type="checkbox"
                        aria-label={"选择进程 " + row.pid}
                        checked={checked.includes(id)}
                        onChange={(e) =>
                          setChecked(
                            e.target.checked ? [...checked, id] : checked.filter((value) => value !== id)
                          )
                        }
                      />
                    )}
                    <button
                      className="min-w-0 text-left hover:text-primary"
                      onClick={() => update({ process: id, log: "", section: "" }, true)}
                    >
                      <span className="block text-sm font-semibold [overflow-wrap:anywhere]">
                        {row.repo_id}
                      </span>
                      <span className="text-muted-foreground">
                        {row.kind} · PID <span>{row.pid}</span>
                      </span>
                    </button>
                  </div>
                  <div className="justify-self-end @[44rem]:justify-self-start">
                    <ProcessBadge record={row} />
                  </div>
                  <div className="min-w-0 [overflow-wrap:anywhere] text-muted-foreground">
                    {running ? (
                      related?.length ? (
                        <>
                          <TaskLink task={related[0]} />
                          {related.length > 1 && (
                            <button
                              className="ml-1 text-primary hover:underline"
                              aria-label={"查看全部仓库任务 " + row.repo_id}
                              onClick={() => update({ process: id, log: "", section: "tasks" })}
                            >
                              +{related.length - 1}
                            </button>
                          )}
                        </>
                      ) : tasks ? (
                        notice ? (
                          "未确认"
                        ) : (
                          "暂无活跃任务"
                        )
                      ) : notice ? (
                        "未加载"
                      ) : (
                        "读取中…"
                      )
                    ) : (
                      problems.get(id) ||
                      exitReason(row) ||
                      (row.exit_code == null ? "—" : "退出码 " + row.exit_code)
                    )}
                  </div>
                  <div className="col-start-1 tabular-nums @[44rem]:col-auto">
                    <div>{processDuration(row)}</div>
                    <div className="mt-1 text-muted-foreground">{formatLocalDateTime(row.started_at)}</div>
                  </div>
                  <div className="col-start-2 row-span-2 row-start-2 flex items-center justify-end @[44rem]:col-auto @[44rem]:row-auto @[44rem]:row-span-1">
                    <Button size="sm" variant="ghost" onClick={() => showLog(id)}>
                      日志
                    </Button>
                    {active || canStart ? (
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            size="icon-sm"
                            variant="ghost"
                            aria-label={"管理进程 " + row.pid}
                            disabled={blocked}
                          >
                            <Ellipsis />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          {active && eligible(row) && (
                            <DropdownMenuItem onSelect={() => void apply({ verb: "重启", rows: [row] })}>
                              重启
                            </DropdownMenuItem>
                          )}
                          {active && (
                            <DropdownMenuItem
                              variant="destructive"
                              onSelect={() => void apply({ verb: "停止", rows: [row] })}
                            >
                              停止
                            </DropdownMenuItem>
                          )}
                          {canStart && (
                            <DropdownMenuItem
                              onSelect={() =>
                                void apply({ verb: "启动", rows: [{ repo_id: row.repo_id, kind: "daemon" }] })
                              }
                            >
                              重新启动
                            </DropdownMenuItem>
                          )}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    ) : (
                      <span className="w-8" />
                    )}
                  </div>
                </div>
              </div>
            )
          })}
        </div>
        {pages > 1 && (
          <div className="flex items-center justify-end gap-2 text-xs text-muted-foreground">
            共 {candidates.length} 条
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="上一页"
              disabled={page === 1}
              onClick={() => go(page - 1)}
            >
              <ChevronLeft />
            </Button>
            {page} / {pages}
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="下一页"
              disabled={page === pages}
              onClick={() => go(page + 1)}
            >
              <ChevronRight />
            </Button>
          </div>
        )}
      </section>
      {detail && (
        <ProcessDetail
          key={detail.process_id}
          record={detail}
          records={records}
          path={repositories.find((entry) => entry.repo_id === detail.repo_id)?.path}
          tasks={tasks ? (tasks.get(detail.repo_id) ?? []) : undefined}
          notice={notice}
          reason={problems.get(detail.process_id)}
          initialLog={!!read("log")}
          initialTasks={read("section") === "tasks"}
          close={() => update({ process: "", log: "", section: "" })}
          showLog={showLog}
        />
      )}
    </ConsolePage>
  )
}
