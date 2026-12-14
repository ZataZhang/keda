"use client"
import { ChevronRight, History, Search, Layers3 } from "lucide-react"
import {
  Dialog,
  DialogTrigger,
  DialogContent,
  DialogDescription,
  DialogTitle,
  DialogHeader,
} from "@/components/ui/dialog"
import { prepareEvaluation } from "@/lib/api/console"
import { confirmAction } from "@/lib/confirm-action"
import { toast } from "sonner"
import topics from "./case-topics.json"
import { useState } from "react"
import { Input } from "@/components/ui/input"
import { NativeSelect } from "@/components/ui/native-select"
import { Button } from "@/components/ui/button"
import { ConsoleToolbar } from "@/components/layout/console-page"
import { CopyableCommand } from "@/components/agent-runner/copyable-command"
import { includesTerms } from "@/lib/console-search"
import type { EvaluationSuiteEntry, EvaluationRun, EvaluationRunDetail } from "@/lib/api/types"

import { useConsoleFilters } from "@/lib/console-filters"
/** URL 和分组中使用仓库短名，避免暴露本机绝对路径。 */
export function evaluationRepo(path?: string, suites: EvaluationSuiteEntry[] = []) {
  if (path === "/absolute/path/to/your/repo") return "未绑定样例"
  if (path === "." || path === "./") return "当前仓库"
  const name = path?.split(/[\\/]/).filter(Boolean).at(-1) || "未绑定"
  if (
    !path ||
    !suites.some(
      (s) => s.repo_path && s.repo_path !== path && s.repo_path.split(/[\\/]/).filter(Boolean).at(-1) === name
    )
  )
    return name
  const suffix = [...path].reduce(
    (hash, letter) => Math.imul(hash ^ letter.charCodeAt(0), 16777619) >>> 0,
    2166136261
  )
  return name + " · " + suffix.toString(36)
}
interface LibraryProps {
  planners: string[]
  onPrepared: (id: string) => void
  suites: EvaluationSuiteEntry[]
  runs: EvaluationRun[]
  onChoose: (id: string) => void
  onHistory: (id: string, sample?: string) => void
}

/** 只检索公开开发题。留出题只参与数量统计。 */
export function EvaluationLibrary({ suites, runs, onChoose, onHistory, planners, onPrepared }: LibraryProps) {
  const [planner, selectPlanner] = useState("")
  const [preparing, setPreparing] = useState(false)
  const agent = planners.includes(planner) ? planner : planners[0]
  const { read, update } = useConsoleFilters()
  const query = read("q"),
    repo = read("repo"),
    grouped = read("group") === "repo",
    onlyHistory = read("tested") === "1"
  const topic = read("topic")
  const label = (id: string) => (Object.hasOwn(topics, id) ? topics[id as keyof typeof topics] : "未分类")
  const repoName = (path?: string) => evaluationRepo(path, suites)
  const repos = [...new Set(suites.map((s) => repoName(s.repo_path)))]
  const count = (id: string, question: string) =>
    runs.filter((run) => run.suite_id === id && run.case_ids.includes(question) && !!run.started_at).length
  const rows = suites
    .filter((s) => !repo || repoName(s.repo_path) === repo)
    .map((suite) => {
      const publicCases = suite.cases?.filter((c) => c.split !== "holdout") ?? []
      const fields = [suite.suite_id ?? "", suite.title ?? "", suite.repo_path ?? ""]
      const matches = publicCases.filter(
        (c) =>
          (!topic || label(c.case_id) === topic) &&
          (!onlyHistory || count(suite.suite_id ?? "", c.case_id) > 0) &&
          includesTerms(query, [...fields, label(c.case_id), c.case_id, c.prompt, c.check_recipe])
      )
      return { suite, publicCases, matches }
    })
    .filter(
      (row) =>
        row.matches.length ||
        (!topic &&
          !onlyHistory &&
          includesTerms(query, [row.suite.suite_id ?? "", row.suite.title ?? "", row.suite.repo_path ?? ""]))
    )
  const selectedSuite = rows.find((r) => r.suite.suite_id === read("library")) ?? rows[0]
  return (
    <section className="space-y-3" aria-label="数据集">
      <ConsoleToolbar>
        <div className="relative min-w-44 flex-1">
          <Search
            aria-hidden
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
          />
          <Input
            className="pl-9"
            type="search"
            aria-label="搜索数据集"
            placeholder="搜索数据集、开发题或判分方式"
            value={query}
            onChange={(e) => update({ q: e.target.value })}
          />
        </div>
        <Button
          size="sm"
          variant="outline"
          aria-pressed={grouped}
          onClick={() => update({ group: grouped ? "" : "repo" })}
        >
          <Layers3 aria-hidden className="size-4" />
          {grouped ? "按数据集" : "按仓库"}
        </Button>
        <NativeSelect
          value={repo}
          aria-label="评测仓库"
          onChange={(e) => update({ repo: e.target.value }, true)}
        >
          <option value="">全部仓库</option>
          {repos.map((path) => (
            <option key={path}>{path}</option>
          ))}
        </NativeSelect>
        <NativeSelect
          aria-label="能力分类"
          value={topic}
          onChange={(event) => update({ topic: event.target.value })}
        >
          <option value="">全部能力</option>
          {[
            ...new Set(
              suites.flatMap(
                (s) => s.cases?.filter((q) => q.split !== "holdout").map((q) => label(q.case_id)) ?? []
              )
            ),
          ].map((name) => (
            <option key={name}>{name}</option>
          ))}
        </NativeSelect>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={onlyHistory}
            onChange={() => update({ tested: onlyHistory ? "" : "1" })}
          />
          仅看有实测的题
        </label>
      </ConsoleToolbar>
      {grouped
        ? repos.map((path) => {
            const selected = rows.filter((r) => repoName(r.suite.repo_path) === path)
            return selected.length ? (
              <button
                key={path}
                className="flex w-full flex-wrap justify-between gap-2 border-b p-3 text-left text-sm hover:bg-muted"
                onClick={() => {
                  update({ repo: path, group: "" }, true)
                }}
              >
                <span className="break-all">{path}</span>
                <span>
                  {selected.length} 个数据集 · {selected.reduce((sum, r) => sum + r.matches.length, 0)}{" "}
                  道开发题
                </span>
              </button>
            ) : null
          })
        : selectedSuite && (
            <div className="grid min-w-0 overflow-hidden rounded-lg border bg-card lg:grid-cols-[minmax(15rem,25%)_minmax(0,1fr)]">
              <nav aria-label="选择数据集" className="hidden space-y-1 border-r bg-muted/20 p-2 lg:block">
                <div className="px-3 py-2 text-xs font-medium text-muted-foreground">
                  数据集 · {rows.length}
                </div>
                {rows.map(({ suite, matches }) => (
                  <button
                    key={suite.file}
                    aria-pressed={selectedSuite.suite === suite}
                    onClick={() => update({ library: suite.suite_id ?? suite.file }, true)}
                    className="block w-full rounded-md px-3 py-2 text-left text-sm break-all hover:bg-muted aria-pressed:bg-primary/10 aria-pressed:text-primary"
                  >
                    <span className="font-medium">{suite.suite_id}</span>
                    <span className="mt-1 block text-xs text-muted-foreground">
                      v{suite.version} · {repoName(suite.repo_path)} · {matches.length} 题
                    </span>
                  </button>
                ))}
              </nav>
              <NativeSelect
                aria-label="当前数据集"
                className="m-3 w-[calc(100%-1.5rem)] min-w-0 lg:hidden"
                value={selectedSuite.suite.suite_id}
                onChange={(event) => update({ library: event.target.value }, true)}
              >
                {rows.map(({ suite }) => (
                  <option key={suite.file} value={suite.suite_id}>
                    {suite.suite_id} · v{suite.version}
                  </option>
                ))}
              </NativeSelect>
              {[selectedSuite].map(({ suite, publicCases, matches }) => {
                const id = suite.suite_id ?? suite.file
                const history = runs.filter((run) => run.suite_id === id)
                return (
                  <section key={suite.file} className="min-w-0 text-sm" aria-label="数据集详情">
                    <header className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
                      <div className="min-w-0">
                        <h2 className="hidden text-base font-semibold break-all lg:block">
                          {id}{" "}
                          <span className="ml-1 text-xs font-normal text-muted-foreground">
                            v{suite.version}
                          </span>
                        </h2>
                        <p className="mt-1 text-xs text-muted-foreground">
                          {matches.length === publicCases.length
                            ? matches.length
                            : matches.length + " / " + publicCases.length}{" "}
                          道开发题 · {(suite.cases?.length ?? 0) - publicCases.length} 道留出题 ·{" "}
                          {history.length} 条历史
                        </p>
                      </div>
                      <ConsoleToolbar>
                        <Button variant="outline" size="sm" onClick={() => onHistory(id)}>
                          <History aria-hidden className="size-4" />
                          查看历史
                        </Button>
                        <Button variant="ghost" size="sm" onClick={() => onChoose(id)}>
                          用此数据集创建
                        </Button>
                      </ConsoleToolbar>
                    </header>
                    <div className="hidden grid-cols-[minmax(0,1fr)_7rem_7rem_5rem_1rem] gap-3 border-y bg-muted/40 px-5 py-2 text-xs text-muted-foreground xl:grid">
                      <span>开发题</span>
                      <span>能力分类</span>
                      <span>判分方式</span>
                      <span className="text-right">实测次数</span>
                    </div>
                    {matches.length === 0 && (
                      <p className="p-6 text-center text-muted-foreground">此版本没有公开开发题</p>
                    )}
                    {matches.map((question) => {
                      const attempts = count(id, question.case_id)
                      return (
                        <Dialog key={question.case_id}>
                          <DialogTrigger asChild>
                            <button className="group grid w-full grid-cols-[minmax(0,1fr)_auto_1rem] items-center gap-x-3 gap-y-1 border-b px-5 py-3 text-left last:border-0 hover:bg-muted/50 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset xl:grid-cols-[minmax(0,1fr)_7rem_7rem_5rem_1rem]">
                              <span className="font-medium break-all group-hover:text-primary">
                                {question.case_id}
                              </span>
                              <span className="col-start-1 row-start-2 text-xs text-muted-foreground xl:col-auto xl:row-auto">
                                {label(question.case_id)}
                                <span className="xl:hidden"> · {question.check_recipe}</span>
                              </span>
                              <span className="hidden font-mono text-xs break-all text-muted-foreground xl:block">
                                {question.check_recipe}
                              </span>
                              <span
                                className={
                                  attempts
                                    ? "text-right text-primary tabular-nums"
                                    : "text-right text-xs text-muted-foreground"
                                }
                              >
                                {attempts ? attempts + " 次" : "未实测"}
                              </span>
                              <ChevronRight
                                className="size-4 text-muted-foreground group-hover:text-primary"
                                aria-hidden
                              />
                            </button>
                          </DialogTrigger>
                          <DialogContent className="max-h-[85dvh] overflow-y-auto sm:max-w-3xl">
                            <DialogHeader>
                              <DialogTitle className="pr-6 break-all">{question.case_id}</DialogTitle>
                              <DialogDescription>
                                {label(question.case_id)} · {question.check_recipe} ·{" "}
                                {repoName(suite.repo_path)}
                              </DialogDescription>
                            </DialogHeader>
                            <p className="text-sm leading-6 [overflow-wrap:anywhere] whitespace-pre-wrap">
                              {question.prompt}
                            </p>
                            <p className="text-xs break-all text-muted-foreground">
                              基线 <code>{question.base_ref || suite.base_ref || "未记录"}</code>
                            </p>
                            <div className="min-w-0 space-y-2 border-t pt-3">
                              <h3 className="text-sm font-medium">交给 Agent 准备评测</h3>
                              <CopyableCommand
                                className="[&_code]:break-words [&_code]:whitespace-normal"
                                command={`${repoName(suite.repo_path).startsWith("未绑定") ? "先确认目标仓库，确认前请勿执行。" : ""}请为 ${id} v${suite.version} 的开发题 ${question.case_id} 准备评测。核对基线和校准，先给出预设与开销，不启动运行或外发评审。`}
                              />
                              {agent ? (
                                <div className="flex flex-wrap items-center gap-2">
                                  <NativeSelect
                                    aria-label="规划 Agent"
                                    value={agent}
                                    onChange={(event) => selectPlanner(event.target.value)}
                                  >
                                    {planners.map((name) => (
                                      <option key={name}>{name}</option>
                                    ))}
                                  </NativeSelect>
                                  <Button
                                    size="sm"
                                    disabled={preparing}
                                    onClick={async () => {
                                      if (
                                        !(await confirmAction(
                                          "调用 " +
                                            agent +
                                            " 一次，发送数据集 ID、题号和预设名称，可能产生模型费用。仅创建待执行的单题评测，不启动候选或外发评审。继续？"
                                        ))
                                      )
                                        return
                                      setPreparing(true)
                                      try {
                                        const created = await prepareEvaluation({
                                          suite_id: id,
                                          case_id: question.case_id,
                                          planner: agent,
                                          confirmed: true,
                                        })
                                        onPrepared(created.run_id)
                                      } catch (error) {
                                        toast.error(error instanceof Error ? error.message : "规划失败")
                                      } finally {
                                        setPreparing(false)
                                      }
                                    }}
                                  >
                                    {preparing ? "正在规划…" : "让 Agent 创建"}
                                  </Button>
                                </div>
                              ) : (
                                <p className="text-xs text-muted-foreground">
                                  尚无可禁用工具的规划预设，可复制指令交给当前 Agent。
                                </p>
                              )}
                            </div>
                            <Button
                              variant="outline"
                              className="justify-self-end"
                              size="sm"
                              onClick={() => onHistory(id, question.case_id)}
                            >
                              查看单题历史
                            </Button>
                          </DialogContent>
                        </Dialog>
                      )
                    })}
                  </section>
                )
              })}
            </div>
          )}
      {!rows.length && <p className="text-sm text-muted-foreground">没有匹配的数据集</p>}
    </section>
  )
}

/** 在同一运行的同一题目内对比预设，不将缺测或未运行记作零分。 */
export function EvaluationComparison({ detail }: { detail: EvaluationRunDetail }) {
  const [selected, pick] = useState("")
  const ids = [...new Set(detail.results.map((r) => r.case_id))]
  const current = ids.includes(selected) ? selected : ids[0]
  const results = detail.results.filter((row) => row.case_id === current)
  if (!results.length) return null
  return (
    <section className="space-y-3 rounded-lg border p-4">
      <ConsoleToolbar>
        <strong className="text-sm">同题对比</strong>
        <NativeSelect aria-label="对比题目" value={current} onChange={(e) => pick(e.target.value)}>
          {ids.map((id) => (
            <option key={id}>{id}</option>
          ))}
        </NativeSelect>
      </ConsoleToolbar>
      <div className="overflow-auto">
        <table className="w-full text-left text-sm">
          <thead>
            <tr>
              {["执行预设", "重复次数", "检查通过 / 已检查", "平均耗时"].map((label) => (
                <th className="p-2 whitespace-nowrap" key={label}>
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...new Set(results.map((row) => row.execution_preset_id))].map((preset) => {
              const rows = results.filter((row) => row.execution_preset_id === preset)
              const measured = rows.flatMap((row) =>
                row.duration_seconds == null ? [] : [row.duration_seconds]
              )
              const checked = rows.filter((row) => row.check_status !== "not_run")
              return (
                <tr key={preset} className="border-t">
                  <td className="p-2">{preset}</td>
                  <td>{rows.length}</td>
                  <td>
                    {checked.length
                      ? checked.filter((row) => row.check_status === "passed").length + " / " + checked.length
                      : "—"}
                  </td>
                  <td>
                    {measured.length
                      ? (measured.reduce((sum, n) => sum + n, 0) / measured.length).toFixed(1) +
                        " s · " +
                        measured.length +
                        " 次"
                      : "—"}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
