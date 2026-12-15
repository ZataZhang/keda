import { useState } from "react"
import { toast } from "sonner"
import { startProcess, stopProcess, fetchProcesses, fetchRegistryRepositories } from "@/lib/api/console"
import { confirmAction } from "@/lib/confirm-action"
import type { RunnerProcessKind, RunnerProcessRecord } from "@/lib/api/types"
import { KIND_LABELS } from "./process-monitor"

type Target = { repo_id: string; kind: RunnerProcessKind }
type Action = { verb: "启动"; rows: Target[] } | { verb: "重启" | "停止"; rows: RunnerProcessRecord[] }

/** 批量操作仅针对确认时的进程 ID，逐项执行并保留失败原因。 */
export function useProcessActions(refresh: () => Promise<void>) {
  const [busy, setBusy] = useState(false)
  const [failures, setFailures] = useState<string[]>([])
  /** 确认后核对目标，拒绝重启已失效或无法重新启动的进程。 */
  async function apply(action: Action) {
    if (busy || !action.rows.length) return false
    const targets = action.rows.map(
      (row) => row.repo_id + " · " + KIND_LABELS[row.kind] + ("pid" in row ? " · PID " + row.pid : "")
    )
    const warning =
      action.verb === "启动"
        ? ""
        : "\n可能中断正在执行的任务。" +
          (action.verb === "重启" ? "将依次停止并重新启动，启动失败后该仓库可能没有守护进程。" : "")
    setBusy(true)
    try {
      if (
        !(await confirmAction(
          "确认" + action.verb + "以下 " + targets.length + " 个进程？\n" + targets.join("\n") + warning
        ))
      )
        return false
      setFailures([])
      const errors: string[] = []
      const current = await fetchProcesses()
      const registry = action.verb === "重启" ? await fetchRegistryRepositories() : []
      for (const row of action.rows) {
        let stopped = false
        try {
          if ("process_id" in row) {
            if (
              !current.some(
                (entry) =>
                  entry.process_id === row.process_id && entry.status === "running" && entry.pid === row.pid
              )
            )
              throw new Error("进程已变化，请刷新后重试")
            if (
              action.verb === "重启" &&
              (row.kind !== "daemon" ||
                !registry.some(
                  (repo) => repo.repo_id === row.repo_id && repo.enabled && repo.path_exists !== false
                ) ||
                current.some(
                  (entry) =>
                    entry.repo_id === row.repo_id &&
                    entry.kind === "daemon" &&
                    entry.status === "running" &&
                    entry.process_id !== row.process_id
                ))
            )
              throw new Error("仓库不可用或存在重复守护进程，未重启")
            const result = await stopProcess(row.process_id)
            if (
              result.process_id !== row.process_id ||
              result.pid !== row.pid ||
              !["exited", "stopped", "killed"].includes(result.status)
            )
              throw new Error("未确认原进程已停止")
            stopped = true
          }
          if (action.verb !== "停止") {
            if (
              !stopped &&
              row.kind === "daemon" &&
              current.some(
                (entry) =>
                  entry.repo_id === row.repo_id && entry.kind === "daemon" && entry.status === "running"
              )
            )
              throw new Error("已有守护进程运行，已跳过")
            await startProcess({ repo_id: row.repo_id, kind: row.kind })
          }
        } catch (error) {
          errors.push(
            row.repo_id +
              " · " +
              (stopped ? "已停止，重新启动失败 · " : "") +
              (error instanceof Error ? error.message : "操作失败")
          )
        }
      }
      setFailures(errors)
      const success = action.rows.length - errors.length
      if (success) toast.success("已" + action.verb + " " + success + " 个进程")
      if (errors.length) toast.error(errors[0])
      return !errors.length
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "读取进程失败，未执行操作")
      return false
    } finally {
      await refresh()
      setBusy(false)
    }
  }
  return { busy, failures, apply }
}
