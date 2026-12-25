"use client"

import { Suspense, useEffect, useState } from "react"
import { TimelineReturn } from "@/components/workflows/timeline-return"
import { RefreshCw } from "lucide-react"
import {
  ConsolePage,
  ConsolePageHeader,
  ConsoleToolbar,
  ConsoleSectionTabs,
  consoleTabClassName,
} from "@/components/layout/console-page"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { revisionLabel } from "@/components/workflows/workflow-data"
import { WorkflowView } from "@/components/workflows/workflow-view"
import { WorkflowScope, useDirectoryRoute } from "@/components/workflows/workflow-directory"
import { includesTerms } from "@/lib/console-search"
import {
  flowKey,
  readRun,
  runKey,
  useResource,
  useWorkflowDirectory,
  workflowName,
  stateName,
} from "@/components/workflows/workflow-data"
import { fetchWorkflowRuns } from "@/lib/api/workflows"
import { formatLocalDateTime } from "@/lib/utils"
import { Changes, VersionComparison } from "@/components/workflows/version-comparison"
import type { WorkflowDefinitionView } from "@/lib/api/types"

/** 工作流目录和运行历史共用仓库筛选。 */
function Workspace() {
  const { params, update, repo } = useDirectoryRoute()
  const [refresh, reload] = useState(0)
  const [savedFlows, setSavedFlows] = useState<Record<string, WorkflowDefinitionView>>({})
  const { definitions, capabilities, repositories } = useWorkflowDirectory(repo, refresh, true)
  const runs = useResource(fetchWorkflowRuns, repo || undefined, refresh)
  const runId = params.get("run") || ""
  const detail = useResource(readRun, runId, refresh)
  const run = detail?.value
  const runState = run?.run.state
  useEffect(() => {
    if (!runId || !runState || ["succeeded", "failed", "cancelled", "needs_reconciliation"].includes(runState)) return
    const timer = window.setInterval(() => reload((value) => value + 1), 5000)
    return () => window.clearInterval(timer)
  }, [runId, runState])
  const flowId = params.get("flow") || ""
  const history = params.get("tab") === "runs" || !!runId
  const queryKey = history ? "search" : "q"
  const query = params.get(queryKey) ?? "",
    filter = params.get("workflow") ?? "",
    state = params.get("state") ?? "",
    issue = params.get("issue") ?? ""
  const directory = definitions?.value ?? []
  const entries = directory.filter(({ definition: f }) =>
    includesTerms(query, [
      f.id,
      workflowName(flowKey(f)),
      f.revision,
      ...f.nodes.flatMap((n) => [n.id, n.name, n.capability]),
    ])
  )
  const records = (runs?.value ?? []).filter(
    (row) =>
      (!state || row.state === state) &&
      (!filter || runKey(row) === filter) &&
      (!issue || String(row.display_issue_number ?? row.issue_number) === issue) &&
      includesTerms(query, [
        row.run_id,
        row.workflow_id,
        workflowName(runKey(row)),
        row.repository_id,
        (row.display_issue_number ?? row.issue_number)
          ? "#" + (row.display_issue_number ?? row.issue_number)
          : "独立运行",
        stateName(row.state),
      ])
  )
  const active = directory.find((entry) => flowKey(entry.definition) === flowId)
  const activeDefinition = active
    ? (savedFlows[`${repo}:${flowKey(active.definition)}`] ?? active.definition)
    : undefined
  const close = {
    compare: "",
    base: "",
    target: "",
    flow: "",
    node: "",
    run: "",
    execution: "",
    focus: "",
  }
  const filters = { state: "", workflow: "", issue: "", search: "" }
  const current =
    run &&
    directory.find(
      (entry) =>
        flowKey(entry.definition) === runKey(run.run) &&
        (repo === run.run.repository_id || entry.source !== "repository")
    )?.definition
  const showing = !!(runId || flowId)
  const showHistory = (id: string) => update({ ...close, ...filters, tab: "runs", workflow: id }, true)
  const list = history ? runs : definitions
  const available = capabilities?.value ?? []
  return (
    <ConsolePage>
      <ConsolePageHeader title="Workflows" />
      <ConsoleSectionTabs aria-label="工作流视图">
        {["工作流", "运行历史"].map((label, i) => (
          <button
            key={label}
            className={consoleTabClassName(history === !!i)}
            aria-pressed={history === !!i}
            onClick={() => update({ ...close, tab: i ? "runs" : "" }, true)}
          >
            {label}
          </button>
        ))}
      </ConsoleSectionTabs>
      <ConsoleToolbar>
        <TimelineReturn />
        {showing ? (
          <Button size="sm" variant="outline" onClick={() => update(close, true)}>
            ← 返回{history ? "运行历史" : "工作流"}
          </Button>
        ) : (
          <>
            <WorkflowScope
              repo={repo}
              repositories={repositories?.value}
              onChange={(repo) => update({ ...filters, repo })}
            />
            <Input
              type="search"
              aria-label="搜索工作流"
              className="min-w-44 flex-1"
              placeholder={history ? "搜索运行 ID、仓库或 Issue" : "搜索工作流、版本、节点或能力"}
              value={query}
              onChange={(e) => update({ [queryKey]: e.target.value })}
            />
            {history && (
              <>
                <NativeSelect
                  aria-label="筛选工作流"
                  value={filter}
                  onChange={(e) => update({ workflow: e.target.value })}
                >
                  <option value="">全部工作流</option>
                  {[
                    ...new Set([
                      filter,
                      ...directory.map((e) => flowKey(e.definition)),
                      ...(runs?.value ?? []).map(runKey),
                    ]),
                  ]
                    .filter(Boolean)
                    .map((id) => (
                      <option value={id} key={id}>
                        {workflowName(id)}
                      </option>
                    ))}
                </NativeSelect>
                <NativeSelect
                  aria-label="运行状态"
                  value={state}
                  onChange={(e) => update({ state: e.target.value })}
                >
                  <option value="">全部状态</option>
                  {[...new Set([state, ...(runs?.value ?? []).map((row) => row.state)])]
                    .filter(Boolean)
                    .map((s) => (
                      <option key={s} value={s}>
                        {stateName(s)}
                      </option>
                    ))}
                </NativeSelect>
                {issue && (
                  <Button variant="outline" onClick={() => update({ issue: "" })}>
                    Issue #{issue} ×
                  </Button>
                )}
                {query.trim() && (
                  <Button variant="outline" onClick={() => update({ run: query.trim() }, true)}>
                    按 ID 打开
                  </Button>
                )}
              </>
            )}
            {(query || (history && (issue || filter || state))) && (
              <Button variant="ghost" onClick={() => update(history ? filters : { q: "" })}>
                清空筛选
              </Button>
            )}
          </>
        )}
        <Button
          className="ml-auto"
          variant="outline"
          size="icon"
          aria-label="刷新工作流"
          onClick={() => reload((n) => n + 1)}
        >
          <RefreshCw />
        </Button>
      </ConsoleToolbar>
      {[repositories?.error, capabilities?.error, definitions?.error, runs?.error, detail?.error].map(
        (error, i) =>
          error && (
            <p key={i} role="alert" className="text-sm text-destructive">
              {["仓库", "节点能力", "定义", "运行历史", "运行详情"][i]}加载失败 · {error}
            </p>
          )
      )}
      {runId ? (
        run ? (
          <>
            <div className="flex flex-wrap gap-3 text-sm">
              <strong>{stateName(run.run.state)}</strong>
              <span>
                {run.run.repository_id} ·{" "}
                {(run.run.display_issue_number ?? run.run.issue_number)
                  ? "#" + (run.run.display_issue_number ?? run.run.issue_number)
                  : "独立运行"}
              </span>
              <code className="break-all">{run.run.run_id}</code>
              <span>{formatLocalDateTime(run.run.created_at)}</span>
            </div>
            {current ? (
              <Changes current={current} frozen={run.run.frozen_definition} />
            ) : (
              <p className="text-sm text-muted-foreground">当前范围没有可对比的定义，仍可查看运行时快照。</p>
            )}
            <WorkflowView
              key={JSON.stringify([runId, params.get("execution"), params.get("focus")])}
              focusCurrent={params.get("focus") === "current" && !params.get("execution")}
              initialExecution={params.get("execution")}
              flow={run.run.frozen_definition}
              openRun={(run) => update({ ...close, run }, true)}
              detail={run}
              selected={params.get("node") ?? ""}
              select={(node) => update({ node })}
              capabilities={available}
              repo={run.run.repository_id}
              onChanged={() => reload((value) => value + 1)}
            />
          </>
        ) : (
          !detail && <p>正在加载运行记录…</p>
        )
      ) : flowId ? (
        active ? (
          <>
            {" "}
            <Button
              size="sm"
              variant="outline"
              onClick={() => update({ compare: params.get("compare") ? "" : "1" }, true)}
            >
              {params.get("compare") ? "收起版本对比" : "版本对比"}
            </Button>
            {params.get("compare") && runs?.value && activeDefinition && (
              <VersionComparison flow={activeDefinition} runs={runs.value} />
            )}
            {activeDefinition && (
              <WorkflowView
                key={`${repo}:${flowId}`}
                flow={activeDefinition}
                directory={directory.map((entry) => entry.definition)}
                openFlow={(flow) => update({ ...close, flow }, true)}
                selected={params.get("node") ?? ""}
                select={(node) => update({ node })}
                capabilities={available}
                repo={repo}
                source={active.source}
                onSaved={(definition) => {
                  setSavedFlows((previous) => ({ ...previous, [`${repo}:${flowId}`]: definition }))
                }}
              />
            )}
          </>
        ) : definitions?.value ? (
          <p>当前范围未找到该工作流。</p>
        ) : (
          !definitions && <p>正在加载定义…</p>
        )
      ) : !list ? (
        <p>正在加载…</p>
      ) : (
        list.value && (
          <>
            <div className="overflow-x-auto">
              <table className="workflow-table">
                <thead>
                  <tr>
                    {(history
                      ? ["工作流 / 运行 ID", "仓库", "Issue", "状态", "创建时间"]
                      : ["工作流", "来源", "版本", "节点", "近期运行", "操作"]
                    ).map((label) => (
                      <th key={label}>{label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {history
                    ? records.map((row) => (
                        <tr key={row.run_id}>
                          <td>
                            <button onClick={() => update({ run: row.run_id }, true)}>
                              {workflowName(runKey(row))}
                              <small>{row.run_id}</small>
                            </button>
                          </td>
                          <td>{row.repository_id}</td>
                          <td>
                            {(row.display_issue_number ?? row.issue_number)
                              ? "#" + (row.display_issue_number ?? row.issue_number)
                              : "独立运行"}
                          </td>
                          <td>{stateName(row.state)}</td>
                          <td className="whitespace-nowrap">{formatLocalDateTime(row.created_at)}</td>
                        </tr>
                      ))
                    : entries.map(({ definition: f, source }) => {
                        const open = () => update({ flow: flowKey(f) }, true)
                        return (
                          <tr key={flowKey(f)}>
                            <td>
                              <button onClick={open}>
                                <b>{workflowName(flowKey(f))}</b>
                                {workflowName(flowKey(f)) !== f.id && <small>{f.id}</small>}
                              </button>
                            </td>
                            <td>
                              {source === "system"
                                ? ["commit-stages", "publication"].includes(f.id)
                                  ? "系统子流程"
                                  : "系统流程"
                                : source === "builtin"
                                  ? "内置模板"
                                  : "仓库"}
                            </td>
                            <td title={f.revision}>{revisionLabel(f.revision)}</td>
                            <td>{f.nodes.length}</td>
                            <td>
                              <button onClick={() => showHistory(flowKey(f))}>
                                {runs?.value
                                  ? runs.value.filter((r) => runKey(r) === flowKey(f)).length + " 次"
                                  : "—"}
                              </button>
                            </td>
                            <td>
                              <button onClick={open}>流程图</button>{" "}
                              <button
                                className="ml-2"
                                onClick={() => update({ flow: flowKey(f), compare: "1" }, true)}
                              >
                                版本对比
                              </button>
                            </td>
                          </tr>
                        )
                      })}
                </tbody>
              </table>
            </div>
            {!(history ? records : entries).length && (
              <p className="py-6 text-center text-sm text-muted-foreground">
                没有匹配的{history ? "运行记录" : "工作流"}
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              近期运行按当前范围最近 100 条记录统计。
              {history
                ? "可直接输入完整运行 ID 查询更早记录。"
                : "选择仓库可查看仓库定义。可对比同一仓库的两次运行快照。"}
            </p>
          </>
        )
      )}
    </ConsolePage>
  )
}

/** 工作流列表与回放共用 URL 查询参数，支持刷新和前进后退。 */
export default function WorkflowsPage() {
  return (
    <Suspense fallback={<p>加载工作流…</p>}>
      <Workspace />
    </Suspense>
  )
}
