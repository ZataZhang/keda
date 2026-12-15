import { useState, useEffect } from "react"
import { fetchRuntimeTasks } from "@/lib/api/console"
import type { RunnerProcessRecord, RuntimeTaskEntry } from "@/lib/api/types"
import { processState } from "./process-monitor"

/** 同仓库的看板任务只能用于说明仓库动态，不能据此推断 PID 归属。 */
export function useRepositoryTasks() {
  const [tasks, setTasks] = useState<Map<string, RuntimeTaskEntry[]>>()
  const [notice, setNotice] = useState("")
  useEffect(() => {
    let active = true
    let timer: number
    const poll = async () => {
      try {
        const snapshot = await fetchRuntimeTasks(false)
        if (!active) return
        const groups = new Map<string, RuntimeTaskEntry[]>()
        for (const task of snapshot.tasks) {
          if (!["running", "waiting", "blocked", "deferred"].includes(task.status)) continue
          const list = groups.get(task.repo_id) ?? []
          if (task.status === "running") list.unshift(task)
          else list.push(task)
          groups.set(task.repo_id, list)
        }
        setTasks(groups)
        setNotice(
          snapshot.truncated || snapshot.unavailable_sources?.length || snapshot.missing_repo_ids?.length
            ? "部分仓库任务未加载。"
            : ""
        )
      } catch {
        if (active) {
          setTasks(undefined)
          setNotice("仓库任务暂不可用。")
        }
      } finally {
        if (active) timer = window.setTimeout(poll, 30000)
      }
    }
    void poll()
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [])
  return { tasks, notice }
}

/** 后端按启动时间倒序返回，只将已启用仓库未恢复的守护进程异常和重复守护进程列为需关注。 */
export function processGroups(records: RunnerProcessRecord[], enabled: Set<string>) {
  const live: RunnerProcessRecord[] = []
  const history: RunnerProcessRecord[] = []
  const daemonCounts = new Map<string, number>()
  const latest = new Set<string>()
  const problems = new Map<string, string>()
  for (const row of records) {
    const key = row.repo_id + ":" + row.kind
    if (row.status === "running") {
      live.push(row)
      if (row.kind === "daemon") daemonCounts.set(row.repo_id, (daemonCounts.get(row.repo_id) ?? 0) + 1)
    } else {
      history.push(row)
      if (row.kind === "daemon" && enabled.has(row.repo_id) && !latest.has(key)) {
        const reason = exitReason(row)
        if (reason) problems.set(row.process_id, reason)
      }
    }
    latest.add(key)
  }
  for (const row of history) {
    if (daemonCounts.has(row.repo_id)) problems.delete(row.process_id)
  }
  for (const row of live) {
    if (row.kind === "daemon" && (daemonCounts.get(row.repo_id) ?? 0) > 1)
      problems.set(row.process_id, "同仓库存在多个守护进程")
  }
  return {
    live,
    history,
    daemonCounts,
    problems,
    alerts: records.filter((row) => problems.has(row.process_id)),
  }
}

/** 未知退出码与强制结束单列，避免把人工操作当作程序崩溃。 */
export function exitReason(row: RunnerProcessRecord) {
  if (row.status === "killed") return "已强制停止"
  if (processState(row) === "unknown") return "未取得退出码"
  if (processState(row) === "failed") return "异常退出 · 退出码 " + row.exit_code
  return ""
}

/** 结束后冻结时长；缺少结束时间时不推算。 */
export function processDuration(row: RunnerProcessRecord) {
  const end = row.status === "running" ? Date.now() : Date.parse(row.stopped_at ?? "")
  const seconds = Math.floor((end - Date.parse(row.started_at)) / 1000)
  if (!Number.isFinite(seconds) || seconds < 0) return "—"
  const mins = Math.floor(seconds / 60),
    hours = Math.floor(mins / 60)
  if (hours >= 24) return Math.floor(hours / 24) + " 天 " + (hours % 24) + " 小时"
  if (hours) return hours + " 小时 " + (mins % 60) + " 分"
  return mins ? mins + " 分 " + (seconds % 60) + " 秒" : seconds + " 秒"
}
