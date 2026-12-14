"use client"

// 托管进程页：启动/停止各仓库 runner 进程，实时查看日志。
//
// 日志通过 offset 轮询续读（2.5s），仅在日志抽屉打开时轮询。

import { ConsolePage, ConsolePageHeader, ConsoleToolbar } from "@/components/layout/console-page"
import { NativeSelect } from "@/components/ui/native-select"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import {
  OperationsHeader,
  useProcessMonitor,
  ProcessBadge,
  KIND_LABELS,
} from "@/components/operations/process-monitor"
import { formatLocalDateTime } from "@/lib/utils"
import { confirmAction } from "@/lib/confirm-action"
import { useRepositorySelection } from "@/lib/console-repository-selection"
import { startProcess, stopProcess } from "@/lib/api/console"
import type { RunnerProcessKind, RunnerProcessRecord } from "@/lib/api/types"

const STARTABLE_KINDS: RunnerProcessKind[] = ["daemon", "run_once"]

/** 管理仓库的托管进程并查看运行日志。 */
export default function ProcessesPage() {
  const monitor = useProcessMonitor()
  const { records: processes, refresh: refreshProcesses } = monitor
  const { enabledRepositories: repositories, selectedRepoId, selectRepoId } = useRepositorySelection()
  const [selectedKind, setSelectedKind] = useState<RunnerProcessKind>("daemon")
  const [starting, setStarting] = useState(false)
  const [startingAll, setStartingAll] = useState(false)
  const synced = useRef("")
  useEffect(() => {
    if (
      monitor.repo !== synced.current &&
      (!monitor.repo || repositories.some((r) => r.repo_id === monitor.repo))
    ) {
      synced.current = monitor.repo
      if (monitor.repo) selectRepoId(monitor.repo)
    }
  }, [monitor.repo, repositories, selectRepoId])

  // 已有在跑 daemon 的仓库：全局启动要跳过它们，否则后端会按同类常驻进程去重报错。
  const daemonRepoIds = new Set(
    processes
      .filter((record) => record.kind === "daemon" && record.status === "running")
      .map((record) => record.repo_id)
  )

  /** 确认目标后调用现有启动接口。 */
  async function handleStart(repo = selectedRepoId, kind = selectedKind) {
    if (!repo) {
      toast.warning("请先选择目标仓库。")
      return
    }
    const confirmed = await confirmAction(`确认为仓库 ${repo} 启动 ${KIND_LABELS[kind]} 进程？`)
    if (!confirmed) {
      return
    }
    setStarting(true)
    try {
      const record = await startProcess({
        repo_id: repo,
        kind: kind,
      })
      toast.success(`已启动进程 ${record.process_id}（pid ${record.pid}）。`)
      await refreshProcesses()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "启动进程失败。")
    } finally {
      setStarting(false)
    }
  }

  /** 为所有启用仓库各启动一个 daemon，已在运行的仓库跳过。 */
  async function handleStartAll() {
    if (repositories.length === 0) {
      toast.warning("没有可用的启用仓库。")
      return
    }
    const targets = repositories.filter(
      (entry) => entry.path_exists !== false && !daemonRepoIds.has(entry.repo_id)
    )
    if (targets.length === 0) {
      toast.info("当前没有可启动的仓库。")
      return
    }
    const confirmed = await confirmAction(
      `确认给 ${targets.length} 个仓库启动 daemon？\n将启动：${targets.map((r) => r.repo_id).join("、")}。\n跳过：${
        repositories
          .filter((r) => !targets.includes(r))
          .map((r) => r.repo_id + (r.path_exists === false ? "（路径不存在）" : "（已运行）"))
          .join("、") || "无"
      }。`
    )
    if (!confirmed) {
      return
    }
    setStartingAll(true)
    const started: string[] = []
    const failures: string[] = []
    // 串行启动：当前仓库数量是个位数，串行能给出稳定的顺序与逐条错误归属。
    for (const entry of targets) {
      try {
        const record = await startProcess({
          repo_id: entry.repo_id,
          kind: "daemon",
        })
        started.push(`${entry.repo_id}（pid ${record.pid}）`)
      } catch (error) {
        failures.push(`${entry.repo_id}：${error instanceof Error ? error.message : "启动失败。"}`)
      }
    }
    try {
      if (started.length > 0) {
        toast.success(`已启动 ${started.length} 个 daemon：${started.join("、")}`)
      }
      if (failures.length > 0) {
        toast.error(`${failures.length} 个仓库启动失败：${failures.join("；")}`)
      }
    } finally {
      setStartingAll(false)
      await refreshProcesses()
    }
  }

  /** 停止前确认对应的进程身份。 */
  async function handleStop(record: RunnerProcessRecord) {
    const confirmed = await confirmAction(
      `确认停止进程 ${record.process_id}（${record.repo_id} / ${KIND_LABELS[record.kind]}）？`
    )
    if (!confirmed) {
      return
    }
    try {
      const stopped = await stopProcess(record.process_id)
      toast.success(`进程 ${record.process_id} 已 ${stopped.status}。`)
      await refreshProcesses()
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "停止进程失败。")
    }
  }

  return (
    <ConsolePage>
      <ConsolePageHeader
        title="托管进程"
        description={
          <>
            {" "}
            每个仓库一个 daemon 进程即可获得多项目并发。进程脱离后端运行， 后端重启不影响执行中的
            runner。{" "}
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">启动新进程</CardTitle>
        </CardHeader>
        <CardContent>
          <ConsoleToolbar>
            <NativeSelect
              value={selectedRepoId}
              onChange={(event) => selectRepoId(event.target.value)}
              aria-label="目标仓库"
            >
              {repositories.length === 0 ? <option value="">（无可用仓库）</option> : null}
              {repositories.map((entry) => (
                <option key={entry.repo_id} value={entry.repo_id}>
                  {entry.display_name || entry.repo_id}
                </option>
              ))}
            </NativeSelect>
            <NativeSelect
              value={selectedKind}
              onChange={(event) => setSelectedKind(event.target.value as RunnerProcessKind)}
              aria-label="进程类型"
            >
              {STARTABLE_KINDS.map((kind) => (
                <option key={kind} value={kind}>
                  {KIND_LABELS[kind]}
                </option>
              ))}
            </NativeSelect>
            <Button
              size="sm"
              onClick={() => void handleStart()}
              disabled={starting || startingAll || !selectedRepoId}
            >
              {starting ? "启动中…" : "启动"}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => void handleStartAll()}
              disabled={!monitor.ready || starting || startingAll || repositories.length === 0}
              title="为所有启用仓库各启动一个 daemon；已在运行的仓库自动跳过"
            >
              {startingAll ? "批量启动中…" : "全部仓库启动 daemon"}
            </Button>
          </ConsoleToolbar>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-sm">
            进程列表 · {monitor.visible.length} / {processes.length}
          </CardTitle>
          {monitor.toolbar()}
        </CardHeader>
        <CardContent>
          {monitor.visible.length === 0 ? (
            <p className="text-sm text-slate-500">
              {processes.length ? "没有匹配的进程。" : monitor.ready ? "暂无托管进程。" : null}
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <OperationsHeader columns={["仓库", "类型", "PID", "状态", "退出码", "启动时间", "操作"]} />
                <tbody>
                  {monitor.visible.map((record) => (
                    <tr key={record.process_id} className="border-b border-slate-100 dark:border-slate-800">
                      <td className="py-2 pr-3 font-medium">{record.repo_id}</td>
                      <td className="py-2 pr-3">
                        <code className="text-xs">{KIND_LABELS[record.kind]}</code>
                      </td>
                      <td className="py-2 pr-3 font-mono text-xs">{record.pid}</td>
                      <td className="py-2 pr-3">
                        <ProcessBadge record={record} />
                      </td>
                      <td className="py-2 pr-3 font-mono text-xs">{record.exit_code ?? "—"}</td>
                      <td className="py-2 pr-3 font-mono text-[11px] text-slate-500">
                        {formatLocalDateTime(record.started_at)}
                      </td>
                      <td className="py-2 pr-3">
                        <div className="flex gap-1">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => monitor.update({ log: record.process_id }, true)}
                          >
                            日志
                          </Button>
                          {record.status === "running" ? (
                            <Button size="sm" variant="destructive" onClick={() => void handleStop(record)}>
                              停止
                            </Button>
                          ) : record.kind === "daemon" &&
                            repositories.some(
                              (r) => r.repo_id === record.repo_id && r.path_exists !== false
                            ) &&
                            !daemonRepoIds.has(record.repo_id) ? (
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={starting || startingAll || !monitor.ready}
                              onClick={() => void handleStart(record.repo_id, "daemon")}
                            >
                              重新启动
                            </Button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </ConsolePage>
  )
}
