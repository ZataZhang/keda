// Compact Issue list rows used inside the repository overview.

import { IconAlertTriangle, IconExternalLink } from "@tabler/icons-react";

import { Badge } from "@/components/ui/badge";

import { cn } from "@/lib/utils";
import type { IssueMonitoringSnapshot } from "@/lib/api/types";

import { variantForLabel } from "@/components/agent-runner/label-variant";

interface IssueListProps {
  issues: IssueMonitoringSnapshot[];
  onSelect: (issue: IssueMonitoringSnapshot) => void;
  selectedIssueNumber: number | null;
}

/** 在窄栏中为 PR 和异常保留完整的一行。 */
export function IssueList({ issues, onSelect, selectedIssueNumber }: IssueListProps) {
  return (
    <ul className="@container divide-y">
      {issues.map((issue) => (
        <li
          key={issue.number}
          className={cn(
            "grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 rounded-sm px-2 py-2 @[45rem]:grid-cols-[minmax(0,1fr)_auto_auto]",
            selectedIssueNumber === issue.number ? "bg-primary/5" : "hover:bg-muted/60",
          )}
        >
          <button
            type="button"
            aria-current={selectedIssueNumber === issue.number ? "true" : undefined}
            className="flex min-w-0 items-baseline gap-2 text-left text-sm hover:text-primary"
            title={issue.title}
            onClick={() => onSelect(issue)}
          >
            <span className="shrink-0 text-xs text-muted-foreground tabular-nums">#{issue.number}</span>
            <span className="line-clamp-2 break-words">{issue.title}</span>
          </button>
          <div className="col-span-2 row-start-2 flex min-w-0 flex-wrap items-center gap-2 @[45rem]:col-span-1 @[45rem]:col-start-2 @[45rem]:row-start-1">
            {issue.labels.includes("human/taken-over") && <Badge variant="review">人工已接管</Badge>}
            <Badge className="max-w-full break-all" variant={variantForLabel(issue.primary_label)}>
              {issue.primary_label.replace(/^agent\//, "")}
            </Badge>
            {issue.published_prd_url ? (
              <a
                href={issue.published_prd_url}
                target="_blank"
                rel="noopener noreferrer"
                className="shrink-0 text-xs text-primary underline"
                aria-label={`打开 Issue #${issue.number} 的已发布需求`}
              >
                已发布 PRD
              </a>
            ) : null}
            <PrSummary issue={issue} />
            <AnomalyIndicator issue={issue} />
          </div>
          {issue.url ? (
            <a
              href={issue.url}
              target="_blank"
              rel="noreferrer"
              className="col-start-2 row-start-1 text-muted-foreground hover:text-primary @[45rem]:col-start-3"
              aria-label={`打开 Issue #${issue.number}`}
            >
              <IconExternalLink className="size-4" />
            </a>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** 呈现关联 PR 的草稿和检查状态。 */
function PrSummary({ issue }: { issue: IssueMonitoringSnapshot }) {
  if (!issue.pr) {
    return (
      <span className="text-xs text-slate-400" title="尚未创建 PR">
        PR —
      </span>
    );
  }
  const state = describePrState(issue);
  return (
    <span
      className={cn(
        "rounded-md border px-1.5 py-0.5 text-[11px] whitespace-nowrap tabular-nums",
        state.classes,
      )}
      title={state.tooltip}
    >
      PR #{issue.pr.number ?? "?"}
      {issue.pr.is_draft === true ? " · draft" : ""} {state.label}
    </span>
  );
}

/** 优先显示合并冲突和检查故障。 */
function describePrState(issue: IssueMonitoringSnapshot) {
  const mergeable = issue.pr?.mergeable;
  if (mergeable === false) {
    return {
      label: "DIRTY",
      tooltip: "PR 当前不可合并，可能存在冲突。",
      classes: "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200",
    };
  }
  if (issue.pr?.checks_state === "FAILURE") {
    return {
      label: "checks FAIL",
      tooltip: "PR 状态检查存在失败项。",
      classes: "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200",
    };
  }
  if (issue.pr?.checks_state === "PENDING") {
    return {
      label: "checks…",
      tooltip: "PR 状态检查仍在进行。",
      classes:
        "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200",
    };
  }
  return {
    label: mergeable === true ? "clean" : "open",
    tooltip: "PR 已开启。",
    classes:
      "border-slate-200 bg-slate-50 text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300",
  };
}

/** 标出异常数量和最高严重程度。 */
function AnomalyIndicator({ issue }: { issue: IssueMonitoringSnapshot }) {
  if (!issue.has_anomaly) {
    return null;
  }
  const hasError = issue.anomalies.some((a) => a.severity === "error");
  return (
    <span
      title={issue.anomalies.map((a) => a.message).join("\n")}
      className={cn(
        "inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px]",
        hasError
          ? "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
          : "border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200",
      )}
    >
      <IconAlertTriangle className="size-3" />
      {issue.anomalies.length}
    </span>
  );
}
