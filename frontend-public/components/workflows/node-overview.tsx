import { useState } from "react"
import { useBoardReport, Metrics, type BoardSample } from "./node-board-report"
import Link from "next/link"
import { nodeSource } from "@/lib/node-identity"
import { workflowName, stateName } from "./workflow-data"
import type { WorkflowCapabilityEntry } from "@/lib/api/types"
import { formatUsdCost } from "@/lib/model-pricing"
import { formatLocalDateTime } from "@/lib/utils"
import { runtimePhaseLabel } from "@/components/dashboard/runtime-task-phase"
import { Button } from "@/components/ui/button"
import { useWorkflowReport } from "./capability-usage"

const grid =
  "grid grid-cols-3 @[32rem]:grid-cols-5 @[42rem]:grid-cols-[minmax(0,2fr)_0.6fr_0.8fr_0.9fr_1fr_1fr] items-center gap-2 px-2 py-3 text-xs"
const nameClass = "col-span-full @[42rem]:col-span-1 text-sm font-medium [overflow-wrap:anywhere]"

/** 两类来源分别汇总，展开看板阶段可进入精确调用。 */
function Breakdown({ rows, heading }: { rows: BoardSample[]; heading: string }) {
  const groups = new Map<string, BoardSample[]>()
  for (const row of rows) {
    const group = groups.get(row.groupKey ?? row.group) ?? []
    group.push(row)
    groups.set(row.groupKey ?? row.group, group)
  }
  return (
    <div className="divide-y border-y">
      <div className={grid + " hidden bg-muted/50 text-right text-muted-foreground @[42rem]:grid"}>
        <span className="text-left">{heading}</span>
        <span>次数</span>
        <span>成功率</span>
        <span>平均耗时</span>
        <span>已知 Token</span>
        <span>已知估价</span>
      </div>
      {[...groups]
        .sort((a, b) => b[1].length - a[1].length)
        .map(([group, items]) => (
          <details key={group}>
            <summary className={grid + " cursor-pointer hover:bg-muted/30"}>
              <span className={nameClass}>{items[0].group} ▾</span>
              <Metrics rows={items} />
            </summary>
            <div className="max-h-72 overflow-auto bg-muted/30 px-3 text-xs">
              {items.map((row) => (
                <Link
                  key={row.task + "/" + row.id}
                  className="flex flex-wrap justify-between gap-2 border-t py-2 [overflow-wrap:anywhere] hover:text-primary"
                  href={
                    row.replay
                      ? { pathname: "/app/workflows/", query: row.replay }
                      : {
                          pathname: "/app/dashboard/",
                          query: { task: row.task, panel: "timeline", invocation: row.id },
                        }
                  }
                >
                  <span>
                    {row.task} ↗ · {row.replay ? "冻结定义" : nodeSource(row.identity)} ·{" "}
                    {runtimePhaseLabel(row.phase)} · {row.started ? formatLocalDateTime(row.started) : "—"} ·{" "}
                    {row.label}
                  </span>
                  <span>
                    {row.outcome} · {row.tokens?.toLocaleString("en-US") ?? "—"} Token ·{" "}
                    {row.cost == null ? "—" : formatUsdCost(row.cost)}
                  </span>
                </Link>
              ))}
            </div>
          </details>
        ))}
      <div className={grid + " font-semibold"}>
        <span className={nameClass}>合计</span>
        <Metrics rows={rows} />
      </div>
    </div>
  )
}

/** 仅在打开运行分析时读取两类历史。 */
export function NodeOverview({
  repo,
  capabilities,
}: {
  repo: string
  capabilities?: WorkflowCapabilityEntry[]
}) {
  const { report, pending, error, load } = useWorkflowReport(repo)
  const { board, failed, progress, refreshBoard } = useBoardReport(repo)
  const [mode, setMode] = useState("执行阶段")
  const names = new Map(capabilities?.map((c) => [c.id, c.name]))
  const title = (id: string) => names.get(id) ?? id
  const byInstance = mode === "节点实例"
  const rows: BoardSample[] =
    report?.rows.map((r) => ({
      groupKey: byInstance
        ? JSON.stringify([r.run.repository_id, r.run.workflow_id, r.run.revision, r.node, r.capability])
        : r.capability,
      group: byInstance
        ? r.run.repository_id +
          " · " +
          workflowName(r.run.workflow_id) +
          " " +
          r.run.revision +
          " / " +
          r.node +
          " · " +
          title(r.capability)
        : title(r.capability),
      duration: r.duration,
      cost: r.cost,
      tokens: r.tokens,
      success: r.call.state === "succeeded" ? true : r.call.state === "failed" ? false : undefined,
      task: workflowName(r.run.workflow_id) + " / " + r.node,
      started: r.call.started_at,
      phase: r.capability,
      label: r.configLabel,
      id: r.call.attempt_id,
      outcome: stateName(r.call.state),
      replay: { repo: r.run.repository_id, run: r.run.run_id, execution: r.call.execution_id, tab: "runs" },
    })) ?? []
  const buckets = new Map<string, BoardSample[]>()
  for (const row of board?.samples ?? []) {
    const id = row.identity
    const phase = mode === "执行阶段"
    const inferred = id?.source === "inferred"
    const exact = id?.source === "runner" || id?.source === "workflow"
    const bucket = phase
      ? "按原始阶段"
      : !exact && !inferred
        ? "未关联"
        : inferred
          ? "阶段推断 · 不计入精确统计"
          : "精确关联"
    const group =
      phase || !id?.capability_id
        ? runtimePhaseLabel(row.phase)
        : byInstance
          ? (inferred ? "候选" : id.source === "runner" ? "原生" : id.workflow_id) +
            " / " +
            id.node_id +
            " · " +
            title(id.capability_id)
          : title(id.capability_id)
    const list = buckets.get(bucket) ?? []
    const groupKey =
      phase || !id?.capability_id
        ? row.phase
        : byInstance
          ? JSON.stringify([id.source, id.workflow_id, id.node_id, id.capability_id])
          : id.capability_id
    list.push({ ...row, group, groupKey })
    buckets.set(bucket, list)
  }
  return (
    <div className="@container space-y-5 text-xs">
      <div className="flex items-center justify-between gap-3 text-muted-foreground">
        <div className="flex flex-wrap gap-1">
          {["执行阶段", "节点能力", "节点实例"].map((label) => (
            <Button
              key={label}
              size="sm"
              variant={mode === label ? "secondary" : "ghost"}
              aria-pressed={mode === label}
              onClick={() => setMode(label)}
            >
              {label}
            </Button>
          ))}
        </div>
        <Button
          variant="outline"
          size="sm"
          disabled={pending || (!failed && !board)}
          onClick={() => {
            refreshBoard()
            void load(false)
          }}
        >
          刷新
        </Button>
      </div>
      <section className="space-y-3">
        <h2 className="text-sm font-semibold">显式工作流 · 按冻结定义统计尝试</h2>
        {error ? (
          <p role="alert">{error}</p>
        ) : !report ? (
          <p>正在读取工作流…</p>
        ) : (
          <>
            <p>
              已读取 {report.seen.size} 次运行 · {rows.length} 次尝试{" "}
              {rows.length > 0 && " · " + rows.filter((row) => row.cost != null).length + " 次可计价"}{" "}
              {report.missing > 0 && " · 读取失败 " + report.missing} {!report.pricing && " · 价格暂不可用"}
            </p>
            {!!rows.length && <Breakdown rows={rows} heading={byInstance ? "节点实例" : "节点能力"} />}
            {report.more && (
              <Button size="sm" variant="outline" disabled={pending} onClick={() => void load(true)}>
                加载更早的运行
              </Button>
            )}
          </>
        )}
      </section>
      <section className="space-y-3">
        <h2 className="text-sm font-semibold">看板阶段 · 每个任务最近一次运行</h2>
        {failed ? (
          <p role="alert">看板读取失败，请刷新重试。</p>
        ) : !board ? (
          <p>正在读取调用… {progress}</p>
        ) : (
          <>
            <p>
              {board.total} 个任务 · {board.windows} 个可查询窗口 · {board.samples.length} 次调用 ·{" "}
              {board.samples.filter((row) => row.cost != null).length} 次可计价{" "}
              {board.missing > 0 && " · 读取失败 " + board.missing} {!!board.partial && " · 看板数据不完整"}{" "}
              {!board.pricing && " · 价格暂不可用"}
            </p>
            {mode !== "执行阶段" && (
              <p className="text-muted-foreground">
                原生步骤和工作流实例分别记录。历史阶段只能推断候选能力，无法确认的调用保留原阶段。
              </p>
            )}
            {["精确关联", "阶段推断 · 不计入精确统计", "未关联", "按原始阶段"].map((label) => {
              const samples = buckets.get(label)
              if (!samples) return null
              return (
                <div key={mode + label} className="space-y-2">
                  {mode !== "执行阶段" && (
                    <h3 className="font-medium">
                      {label} · {samples.length} 次
                    </h3>
                  )}
                  <Breakdown rows={samples} heading={label === "未关联" ? "原始阶段" : mode} />
                </div>
              )
            })}
          </>
        )}
      </section>
      <p className="text-muted-foreground">
        成功率仅统计结果明确的尝试。看板按调用正常退出计算，不代表任务交付成功。耗时、Token
        和估价只统计有记录的部分。
      </p>
    </div>
  )
}
