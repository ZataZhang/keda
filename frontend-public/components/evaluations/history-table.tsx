"use client"
import { useState } from "react"
import { NativeSelect } from "@/components/ui/native-select"
import { Columns3 } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuCheckboxItem,
} from "@/components/ui/dropdown-menu"
import { Badge } from "@/components/ui/badge"
import { useConsoleFilters } from "@/lib/console-filters"
import type { EvaluationRun } from "@/lib/api/types"
import { formatLocalDateTime } from "@/lib/utils"
import { RUN_STATUS_META } from "./evaluation-format"

const storage = "kc.eval.history.fields"
const labels = ["数据集", "状态", "执行 / 评审", "创建时间"]
/** 展示列与排序保存在本机，选中的运行和过滤条件由地址维护。 */
export function HistoryTable({
  runs,
  selectedRunId,
}: {
  runs: EvaluationRun[]
  selectedRunId: string | null
}) {
  const { update } = useConsoleFilters()
  const [preferences, setPreferences] = useState<{ order: string; hidden: number[] }>(() => {
    try {
      const parsed = JSON.parse(localStorage.getItem(storage) ?? "null")
      if (Array.isArray(parsed?.hidden) && ["latest", "oldest", "suite", "status"].includes(parsed.order))
        return parsed
    } catch {}
    return { order: "latest", hidden: [] }
  })
  const { order, hidden } = preferences
  const save = (next: typeof preferences) => {
    setPreferences(next)
    try {
      localStorage.setItem(storage, JSON.stringify(next))
    } catch {}
  }
  const visibleRuns = [...runs].sort((a, b) => {
    const date = Date.parse(b.created_at) - Date.parse(a.created_at)
    if (order === "oldest") return -date
    if (order === "suite") return a.suite_id.localeCompare(b.suite_id) || date
    if (order === "status") return a.status.localeCompare(b.status) || date
    return date
  })
  return (
    <div className="overflow-x-auto">
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
        <h2 className="mr-auto text-sm font-semibold">评测记录 · {runs.length}</h2>
        <NativeSelect
          aria-label="历史排序"
          value={order}
          onChange={(event) => save({ ...preferences, order: event.target.value })}
        >
          <option value="latest">最新创建</option>
          <option value="oldest">最早创建</option>
          <option value="suite">按数据集</option>
          <option value="status">按状态</option>
        </NativeSelect>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="sm" variant="outline">
              <Columns3 aria-hidden className="size-4" />
              显示列
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {labels.map((label, i) => (
              <DropdownMenuCheckboxItem
                key={label}
                checked={!hidden.includes(i)}
                onSelect={(event) => event.preventDefault()}
                onCheckedChange={(checked) =>
                  save({
                    ...preferences,
                    hidden: checked ? hidden.filter((n) => n !== i) : [...hidden, i],
                  })
                }
              >
                {label}
              </DropdownMenuCheckboxItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <table className="w-full min-w-[760px] text-left text-sm">
        <thead className="bg-muted/40 text-xs text-muted-foreground">
          <tr>
            <th className="rounded-l-lg px-3 py-2 font-medium">运行 ID</th>
            {labels.map(
              (label, index) =>
                !hidden.includes(index) && (
                  <th key={label} className="px-3 py-2 font-medium">
                    {label}
                  </th>
                )
            )}
          </tr>
        </thead>
        <tbody>
          {visibleRuns.map((run) => {
            const meta = RUN_STATUS_META[run.status]
            return (
              <tr
                key={run.run_id}
                onClick={() => update({ run: run.run_id }, true)}
                className={`cursor-pointer border-b last:border-b-0 ${
                  run.run_id === selectedRunId ? "bg-primary/10" : ""
                }`}
              >
                <td className="px-3 py-2 font-mono text-xs">
                  <button
                    className="text-primary hover:underline"
                    onClick={() => document.getElementById("run-selection")?.scrollIntoView()}
                  >
                    {run.run_id}
                  </button>
                </td>
                {!hidden.includes(0) && (
                  <td className="px-3 py-2 text-xs">
                    {run.suite_id} v{run.suite_version}
                  </td>
                )}
                {!hidden.includes(1) && (
                  <td className="px-3 py-2">
                    {meta ? <Badge variant={meta.variant}>{meta.label}</Badge> : <Badge>{run.status}</Badge>}
                  </td>
                )}
                {!hidden.includes(2) && (
                  <td className="px-3 py-2 text-xs">
                    {run.execution_preset_snapshots.map((preset) => preset.preset_name).join(", ")}
                    {" · "}
                    {run.judge_preset_snapshots.length === 0
                      ? "无评审"
                      : run.judge_preset_snapshots.map((preset) => preset.preset_name).join(", ")}
                  </td>
                )}
                {!hidden.includes(3) && (
                  <td className="px-3 py-2 text-xs tabular-nums">{formatLocalDateTime(run.created_at)}</td>
                )}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
