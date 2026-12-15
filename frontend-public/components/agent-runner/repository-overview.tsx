// Renders a single repository's monitoring overview (health, queue counts, issues).

import { useMemo } from "react";
import { CompletionSummaryStrip } from "./completion-summary";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

import type {
  ConsoleIssueEntry,
  IssueMonitoringSnapshot,
  RepositoryMonitoringOverview,
  RepositoryCompletionStats,
} from "@/lib/api/types";
import { cn } from "@/lib/utils";

import { IssueList } from "@/components/agent-runner/issue-list";
import { prettyLabel, variantForLabel } from "@/components/agent-runner/label-variant";

/** 仓库概览的 Issue 范围：仅监控收录，或 GitHub 全量（含无 agent 标签者）。 */
export type IssueScope = "monitoring" | "all";

interface RepositoryOverviewProps {
  repository: RepositoryMonitoringOverview;
  stats?: RepositoryCompletionStats;
  onSelectIssue: (issue: IssueMonitoringSnapshot) => void;
  selectedIssueNumber: number | null;
  issueScope: IssueScope;
  onScopeChange: (scope: IssueScope) => void;
  /** 「全部」模式下的列表数据；``null`` 表示尚未加载完成。 */
  allIssues: ConsoleIssueEntry[] | null;
  onSelectConsoleIssue: (entry: ConsoleIssueEntry) => void;
}

const QUEUE_ORDER: Array<keyof RepositoryMonitoringOverview["queue_counts"]> = [
  "ready",
  "running",
  "supervising",
  "review",
  "failed",
  "blocked",
];

/** 按仓库切换监控任务、全部 Issue 及环境检查。 */
export function RepositoryOverview({
  repository,
  stats,
  onSelectIssue,
  selectedIssueNumber,
  issueScope,
  onScopeChange,
  allIssues,
  onSelectConsoleIssue,
}: RepositoryOverviewProps) {
  // 本地快照使用完整标签，旧版数据使用队列短名。
  const counts: Record<string, number> = repository.queue_counts;
  const ordered = useMemo(() => {
    const rank = (issue: IssueMonitoringSnapshot) => {
      const index = QUEUE_ORDER.findIndex((key) => repository.labels[key] === issue.primary_label);
      return index < 0 ? QUEUE_ORDER.length : index;
    };
    return [...repository.issues].sort((a, b) => rank(a) - rank(b));
  }, [repository]);
  return (
    <div className="min-w-0 space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1" data-testid={`dashboard-issue-scope-${repository.repo_id}`}>
          {(["monitoring", "all"] as const).map((scope) => (
            <Button
              key={scope}
              size="sm"
              variant={issueScope === scope ? "secondary" : "ghost"}
              className="h-7 px-2 text-xs"
              aria-pressed={issueScope === scope}
              onClick={() => onScopeChange(scope)}
            >
              {scope === "monitoring" ? "监控中" : "全部"}
            </Button>
          ))}
        </div>

        <CompletionSummaryStrip stats={stats} />
        <details className="ml-auto text-xs text-muted-foreground open:w-full">
          <summary className="cursor-pointer text-right">环境与队列</summary>
          <div className="flex flex-wrap items-center gap-2 py-2">
            <HealthPill label="GitHub CLI" ok={repository.health.gh_available} />
            <HealthPill label="仓库路径" ok={repository.health.repo_path_exists} />
            <HealthPill label={`远端 ${repository.remote}`} ok={repository.health.publish_remote_exists} />
          </div>
          <div className="flex flex-wrap gap-2">
            {QUEUE_ORDER.map((queueKey) => {
              const label = repository.labels[queueKey];
              const count = counts[label] ?? counts[queueKey];
              return (
                <Badge
                  key={queueKey}
                  variant={count > 0 ? variantForLabel(label) : "default"}
                  className="text-xs"
                >
                  {label.replace(/^agent\//, "")} {count ?? "—"}
                </Badge>
              );
            })}
            <Badge
              variant={
                repository.anomaly_summary.error > 0
                  ? "error"
                  : repository.anomaly_summary.warning > 0
                    ? "warning"
                    : "default"
              }
              className="ml-auto text-xs"
            >
              异常 {repository.anomaly_count}
              {repository.anomaly_summary.warning > 0 || repository.anomaly_summary.error > 0
                ? ` (${repository.anomaly_summary.warning}w / ${repository.anomaly_summary.error}e)`
                : ""}
            </Badge>
          </div>
        </details>
      </div>
      {issueScope === "all" ? (
        <AllIssuesBlock
          entries={allIssues}
          selectedIssueNumber={selectedIssueNumber}
          onSelect={onSelectConsoleIssue}
        />
      ) : ordered.length ? (
        <IssueList issues={ordered} onSelect={onSelectIssue} selectedIssueNumber={selectedIssueNumber} />
      ) : (
        <p className="py-2 text-xs text-muted-foreground">
          当前没有匹配工作流标签的 Issue，可切换到「全部」查看。
        </p>
      )}
    </div>
  );
}

/** 展示单项环境检查结果。 */
function HealthPill({ label, ok }: { label: string; ok: boolean }) {
  return (
    <span
      title={ok ? "检查通过" : "检查未通过"}
      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] ${
        ok
          ? "border-emerald-200 bg-emerald-50 text-emerald-800 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"
          : "border-red-200 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
      }`}
    >
      <span
        aria-hidden
        className={`inline-block size-1.5 rounded-full ${ok ? "bg-emerald-500" : "bg-red-500"}`}
      />
      {label}
      {!ok && " · 异常"}
    </span>
  );
}

/** 「全部」模式的 Issue 行列表：open Issue 含无 agent 标签者，未收录的标注未入队。 */
function AllIssuesBlock({
  entries,
  selectedIssueNumber,
  onSelect,
}: {
  entries: ConsoleIssueEntry[] | null;
  selectedIssueNumber: number | null;
  onSelect: (entry: ConsoleIssueEntry) => void;
}) {
  if (entries === null) {
    return <p className="text-sm text-slate-500">正在加载全量 Issue…</p>;
  }
  if (entries.length === 0) {
    return <p className="text-sm text-slate-500">该仓库当前没有 open Issue。</p>;
  }
  return (
    <ul
      className="divide-y divide-slate-200 overflow-hidden rounded-md border border-slate-200 dark:divide-slate-800 dark:border-slate-800"
      data-testid="dashboard-all-issues"
    >
      {entries.map((entry) => (
        <li
          key={entry.number}
          className={cn(
            "flex flex-wrap items-center gap-2 bg-white px-3 py-2 text-sm transition-colors dark:bg-slate-950",
            selectedIssueNumber === entry.number
              ? "bg-slate-50 dark:bg-slate-900"
              : "hover:bg-slate-50 dark:hover:bg-slate-900",
          )}
        >
          <Button
            variant="ghost"
            size="sm"
            className="min-w-0 flex-1 justify-start gap-2 px-1"
            onClick={() => onSelect(entry)}
          >
            <span className="font-mono text-xs text-slate-500">#{entry.number}</span>
            <span className="truncate text-left text-slate-900 dark:text-slate-100">{entry.title}</span>
          </Button>
          {entry.monitored ? (
            <Badge variant="default" className="text-xs">
              监控中
            </Badge>
          ) : (
            <Badge variant="warning" className="text-xs">
              未入队
            </Badge>
          )}
          <span className="hidden max-w-40 flex-wrap items-center gap-1 sm:flex">
            {entry.labels.slice(0, 3).map((label) => (
              <Badge key={label} variant={variantForLabel(label)} className="text-[10px]">
                {prettyLabel(label)}
              </Badge>
            ))}
          </span>
        </li>
      ))}
    </ul>
  );
}
