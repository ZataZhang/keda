"use client"

import { useEffect, useState } from "react"
import { get } from "@/lib/api/client"

type Section = {
  memory_id: string
  index: number
  status: string
  estimated_tokens: number
}
type History = {
  version: string
  run_id: string
  attempt_id: string | null
  nodes: string[]
  node_id: string | null
  sections: Section[]
}
type Comparison = {
  label: string
  pairs: number
  delta_pp: number | null
  unknown: number
}
type Payload = {
  history?: History[]
  reports?: { id: string; mode: string; comparisons: Comparison[] }[]
}
const states: Record<string, string> = {
  delivered: "已送达",
  budget: "超出预算",
  changed: "文件已改版",
  disabled: "已关闭",
  unavailable: "文件不可用",
  unconfirmed: "送达未确认",
  bound: "已绑定，未调用",
}

/** 仅在当前查询有效时展示脱敏记录，切换范围后不沿用旧响应。 */
function MemoryReadout({
  url,
  run,
  reports,
}: {
  url: string
  run?: string
  reports?: boolean
}) {
  const [result, setResult] = useState<Payload | null>()
  useEffect(() => {
    const controller = new AbortController()
    void get<Payload>(url)
      .then((payload) => {
        if (!controller.signal.aborted) setResult(payload)
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult(null)
      })
    return () => controller.abort()
  }, [url])
  if (result === undefined) return <p role="status">正在读取记忆记录…</p>
  if (result === null)
    return <p role="alert">记录暂时不可用，请检查仓库权限后刷新。</p>
  if (reports)
    return result.reports?.length ? (
      <>
        {result.reports.map((report) => (
          <article key={report.id} className="space-y-3 rounded-lg border p-4">
            <h3 className="font-medium">
              {report.mode === "offline"
                ? "受控样例 · 未验证真实收益"
                : "模型试跑 · 仅供探索"}{" "}
              · {report.id.slice(0, 8)}
            </h3>
            <div className="overflow-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr>
                    {[
                      "比较（前者减后者）",
                      "有效对",
                      "不可比较",
                      "通过率差",
                    ].map((label) => (
                      <th key={label} className="pb-2">
                        {label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {report.comparisons.map((row) => (
                    <tr className="border-t" key={row.label}>
                      <td className="py-2">{row.label}</td>
                      <td>{row.pairs}</td>
                      <td>{row.unknown}</td>
                      <td className="tabular-nums">
                        {row.delta_pp === null
                          ? "未知"
                          : (row.delta_pp > 0 ? "+" : "") +
                            row.delta_pp +
                            " 个百分点"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-muted-foreground">
              A 原生 · B 原生加记忆 · C 工作流 · D
              工作流加记忆。未测量真实接管时不建议退役。
            </p>
          </article>
        ))}
      </>
    ) : (
      <p>
        暂无已登记报告。使用{" "}
        <code>kc eval memory --output-dir DIR --register</code>{" "}
        生成并登记本机对照报告。
      </p>
    )
  const rows = result.history ?? []
  if (!rows.length)
    return (
      <p className="text-muted-foreground">
        {run
          ? "本次没有可追溯的绑定记录，旧运行的送达情况未知。"
          : "此工作流暂无记忆来源记录。"}
      </p>
    )
  const latest = rows[0]
  if (!run)
    return (
      <p>
        最近绑定版本 <code>{latest.version.slice(0, 10)}</code> ·{" "}
        {latest.nodes.join("、")} · 运行 {latest.run_id.slice(0, 8)}
        。下次运行仍需显式指定。
      </p>
    )
  return (
    <div className="max-h-64 overflow-auto">
      {rows.map((row) => (
        <div key={row.attempt_id ?? row.run_id} className="space-y-1 py-2">
          <h4>
            {row.node_id ?? row.nodes.join("、")} · 版本{" "}
            {row.version.slice(0, 10)}{" "}
            {row.attempt_id && "· 尝试 " + row.attempt_id.slice(0, 8)}
          </h4>
          {row.sections.map((entry) => (
            <div
              key={entry.memory_id}
              className="flex flex-wrap justify-between gap-2 text-muted-foreground"
            >
              <span>
                条目 {entry.index} · <code>{entry.memory_id.slice(0, 10)}</code>
              </span>
              <span>
                {states[entry.status] ?? "未知"} · 片段约{" "}
                {entry.estimated_tokens} Tokens
              </span>
            </div>
          ))}
        </div>
      ))}
    </div>
  )
}

/** 在工作流定义和持久运行中复用同一只读记忆视图。 */
export function WorkflowMemoryPanel({
  repo,
  flow,
  run,
}: {
  repo: string
  flow?: string
  run?: string
}) {
  const params = new URLSearchParams({ repo_id: repo })
  if (run) params.set("run_id", run)
  if (flow) params.set("workflow_id", flow)
  const url = "/v1/agent-runner/workflow-memory?" + params
  return (
    <details className="rounded-lg border p-3 text-sm">
      <summary className="cursor-pointer font-medium">
        {run ? "本次使用的记忆" : "记忆来源"}
      </summary>
      {repo ? (
        <MemoryReadout key={url} url={url} run={run} />
      ) : (
        <p>选择仓库后查看绑定记录。</p>
      )}
    </details>
  )
}

/** 展示显式登记的评测投影，不向服务器提交本机文件路径。 */
export function MemoryEvaluationPanel() {
  return (
    <section className="space-y-3 text-sm">
      <h2 className="font-semibold">记忆评测</h2>
      <MemoryReadout reports url="/v1/agent-runner/console/evaluation/memory" />
    </section>
  )
}
