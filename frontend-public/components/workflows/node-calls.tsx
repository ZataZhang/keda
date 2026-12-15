import Link from "next/link"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { runtimePhaseLabel } from "@/components/dashboard/runtime-task-phase"
import { includesTerms } from "@/lib/console-search"
import { formatLocalDateTime } from "@/lib/utils"
import { formatTaskDuration } from "@/lib/runtime-task"
import { Metrics, useBoardReport } from "./node-board-report"

/** 单个能力的历史候选与确切归属分开展示，禁止按名称匹配。 */
export function NodeCalls({ capability, repo }: { capability: string; repo: string }) {
  const { board, failed, progress, refreshBoard } = useBoardReport(repo)
  const [selection, select] = useState<string>("")
  const [phase, setPhase] = useState("")
  const [query, search] = useState("")
  const [limit, show] = useState(10)
  const all = board?.samples.filter((row) => row.identity?.capability_id === capability) ?? []
  const exact = all.filter((row) => row.identity?.source === "runner" || row.identity?.source === "workflow")
  const inferred = all.filter((row) => row.identity?.source === "inferred")
  const source = selection || (exact.length || !inferred.length ? "精确关联" : "阶段推断")
  const candidates = source === "精确关联" ? exact : inferred
  const rows = candidates.filter(
    (row) =>
      (!phase || row.phase === phase) &&
      includesTerms(query, [row.task, row.id, row.label, row.outcome, row.identity?.node_id ?? ""])
  )
  return (
    <section className="@container space-y-3 border-b pb-4 [overflow-wrap:anywhere]">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">看板调用</h3>
        <Button
          size="sm"
          variant="ghost"
          disabled={!board && !failed}
          onClick={() => {
            select("")
            setPhase("")
            show(10)
            refreshBoard()
          }}
        >
          刷新
        </Button>
      </div>
      {failed ? (
        <p role="alert">看板读取失败，请刷新重试。</p>
      ) : !board ? (
        <p role="status">正在读取调用… {progress}</p>
      ) : (
        <>
          <p className="text-muted-foreground">
            {repo || "全部仓库"} · 每个任务最近一次运行 · {board.windows} / {board.total} 个任务可查询
            {!!board.missing && " · " + board.missing + " 个读取失败"}
            {!!board.partial && " · 数据不完整"}
            {!board.pricing && " · 价格暂不可用"}
          </p>
          {!all.length ? (
            <p>可查询的记录中暂无关联调用。</p>
          ) : (
            <>
              <div className="flex gap-2">
                {["精确关联", "阶段推断"].map((name, i) => (
                  <Button
                    key={name}
                    size="sm"
                    aria-pressed={source === name}
                    variant={source === name ? "secondary" : "ghost"}
                    onClick={() => {
                      select(name)
                      setPhase("")
                      show(10)
                    }}
                  >
                    {name} {i ? inferred.length : exact.length}
                  </Button>
                ))}
              </div>
              {source === "阶段推断" && (
                <p className="text-muted-foreground">历史记录仅按阶段推断，不计入精确统计。</p>
              )}
              <div className="flex flex-wrap gap-2">
                <Input
                  className="h-8 min-w-36 flex-1"
                  type="search"
                  aria-label="搜索节点调用"
                  placeholder="搜索任务、模型、执行器或结果"
                  value={query}
                  onChange={(e) => {
                    search(e.target.value)
                    show(10)
                  }}
                />
                <div className="max-w-full">
                  <NativeSelect
                    aria-label="筛选调用阶段"
                    value={phase}
                    onChange={(e) => {
                      setPhase(e.target.value)
                      show(10)
                    }}
                  >
                    <option value="">全部阶段</option>
                    {[...new Set(candidates.map((r) => r.phase))].map((id) => (
                      <option value={id} key={id}>
                        {runtimePhaseLabel(id)}
                      </option>
                    ))}
                  </NativeSelect>
                </div>
              </div>
              {rows.length ? (
                <>
                  <div className="grid grid-cols-3 gap-3 border-y py-3 font-medium @[31rem]:grid-cols-5">
                    <Metrics rows={rows} />
                  </div>
                  <p className="text-muted-foreground">
                    正常退出 {rows.filter((r) => r.success).length} /{" "}
                    {rows.filter((r) => r.success != null).length} 次已知结果 ·{" "}
                    {rows.filter((r) => r.cost != null).length} 次可计价
                  </p>
                  <div className="divide-y">
                    {rows.slice(0, limit).map((row) => (
                      <div key={row.task + "/" + row.id} className="space-y-1.5 py-3 tabular-nums">
                        <div className="flex flex-wrap justify-between gap-1">
                          <Link
                            className="font-medium text-primary hover:underline"
                            href={{
                              pathname: "/app/dashboard/",
                              query: { task: row.task, panel: "timeline", invocation: row.id },
                            }}
                          >
                            {row.task} · {runtimePhaseLabel(row.phase)} ↗
                          </Link>
                          <span className="text-muted-foreground">
                            {row.started ? formatLocalDateTime(row.started) : "时间未知"}
                          </span>
                        </div>
                        <p>{row.label || "模型未记录"}</p>
                        <p className="flex flex-wrap gap-x-3 gap-y-1">
                          <span>{row.outcome}</span>
                          <span>{row.duration == null ? "耗时未知" : formatTaskDuration(row.duration)}</span>
                          <span>
                            {row.tokens == null
                              ? "Token 未记录"
                              : row.tokens.toLocaleString("en-US") + " Token"}
                          </span>
                          <strong>{row.fee}</strong>
                        </p>
                        <details className="text-muted-foreground">
                          <summary className="cursor-pointer">调用明细</summary>
                          <p className="mt-1">
                            {row.identity?.node_id} · {row.id}
                          </p>
                          {row.usage && (
                            <p>
                              输入 {row.usage.input_tokens?.toLocaleString("en-US") ?? "—"} · 输出{" "}
                              {row.usage.output_tokens?.toLocaleString("en-US") ?? "—"} · 缓存读取{" "}
                              {row.usage.cache_read_input_tokens?.toLocaleString("en-US") ?? "—"} · 缓存写入{" "}
                              {row.usage.cache_creation_input_tokens?.toLocaleString("en-US") ?? "—"}
                            </p>
                          )}
                        </details>
                      </div>
                    ))}
                  </div>
                  {rows.length > limit && (
                    <Button size="sm" variant="outline" onClick={() => show(limit + 10)}>
                      查看更多调用 · 剩余 {rows.length - limit} 次
                    </Button>
                  )}
                </>
              ) : (
                <p>暂无符合条件的调用。</p>
              )}
            </>
          )}
        </>
      )}
    </section>
  )
}
