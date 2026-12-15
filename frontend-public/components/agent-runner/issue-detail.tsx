// Right-pane Issue detail view: labels, PR, worktree, event timeline, anomalies, suggested CLI.

import { IconAlertTriangle, IconCheck, IconExternalLink } from "@tabler/icons-react";

import { Badge } from "@/components/ui/badge";
import { runtimePhaseLabel } from "@/components/dashboard/runtime-task-phase";
import { cn } from "@/lib/utils";
import type { IssueMonitoringSnapshot } from "@/lib/api/types";

import { CopyableCommand } from "@/components/agent-runner/copyable-command";
import { IssueLabelEditor } from "@/components/agent-runner/issue-label-editor";
import type { IssueLabelsChangedInfo } from "@/components/agent-runner/issue-label-editor";
import { ANOMALY_DESCRIPTIONS, prettyLabel, variantForLabel } from "@/components/agent-runner/label-variant";
import { VerifierTakeoverCard } from "@/components/agent-runner/verifier-takeover-card";

interface IssueDetailProps {
  issue: IssueMonitoringSnapshot;
  /** 提供后渲染可编辑标签面板（FR-5）。 */
  repoId?: string;
  /** 标签需要在父级触发重新读取时递增。 */
  labelRefreshVersion?: number;
  /** 标签读取/写回后的状态汇报，让父级同步「全部」列表的标签展示。 */
  onLabelsChanged?: (info: IssueLabelsChangedInfo) => void;
  /** verifier 交班确认后请求父级刷新监控快照（Issue 已翻到 review）。 */
  onTakeoverSettled?: () => void | Promise<void>;
}

/** 将异常、检查、标签和时间线集中在同一个详情面板。 */
export function IssueDetail({
  issue,
  repoId,
  labelRefreshVersion = 0,
  onLabelsChanged,
  onTakeoverSettled,
}: IssueDetailProps) {
  const snapshot = issue.labels.length ? (
    <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
      监控快照
      {issue.labels.map((label) => (
        <Badge key={label} variant={variantForLabel(label)}>
          {prettyLabel(label)}
        </Badge>
      ))}
    </div>
  ) : undefined;
  return (
    <article
      className="min-w-0 space-y-4 border-t py-4 text-sm [overflow-wrap:anywhere]"
      data-testid="monitor-issue-detail"
    >
      <header className="flex items-start justify-between gap-3">
        <h2 className="text-base font-semibold">{issue.title}</h2>
        {issue.url && (
          <a
            className="inline-flex shrink-0 items-center gap-1 text-xs text-primary hover:underline"
            href={issue.url}
            target="_blank"
            rel="noreferrer"
          >
            GitHub <IconExternalLink className="size-3" />
          </a>
        )}
      </header>
      {issue.anomalies.length === 0 ? (
        <p className="flex items-center gap-1 text-xs text-muted-foreground">
          <IconCheck className="size-4 text-emerald-600" />
          未检测到状态异常
        </p>
      ) : (
        issue.anomalies.map((anomaly, index) => (
          <details
            key={anomaly.type + index}
            className={cn(
              "rounded-md px-3 py-2 text-xs",
              anomaly.severity === "error"
                ? "bg-destructive/10 text-destructive"
                : "bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
            )}
          >
            <summary className="cursor-pointer font-medium">
              <IconAlertTriangle className="mx-1 inline size-4" />
              {anomaly.severity === "error" ? "错误" : "提醒"} ·{" "}
              {ANOMALY_DESCRIPTIONS[anomaly.type] ?? anomaly.type}
            </summary>
            <p className="mt-2">
              <code>{anomaly.type}</code> · {anomaly.message}
            </p>
          </details>
        ))
      )}
      {repoId ? (
        <VerifierTakeoverCard
          key={`${repoId}:${issue.number}`}
          repoId={repoId}
          issueNumber={issue.number}
          initialVerifier={issue.active_verifier ?? null}
          prUrl={issue.pr?.url ?? null}
          onTakeoverSettled={onTakeoverSettled}
        />
      ) : null}

      <div className="space-y-3">
        <PrBlock issue={issue} />
        <WorktreeBlock issue={issue} />
      </div>
      <section className="space-y-2 border-t pt-3">
        <h3 className="font-medium">
          标签 <span className="text-xs font-normal text-muted-foreground">仅可编辑标准标签</span>
        </h3>
        {repoId ? (
          <IssueLabelEditor
            key={`${repoId}:${issue.number}:${labelRefreshVersion}`}
            fallback={snapshot}
            repoId={repoId}
            issueNumber={issue.number}
            onLabelsChanged={onLabelsChanged}
          />
        ) : (
          snapshot
        )}
      </section>
      <section className="space-y-3 border-t pt-3">
        <h3 className="font-medium">
          事件时间线 <span className="text-xs text-muted-foreground">{issue.timeline.length}</span>
        </h3>
        <TimelineList issue={issue} />
      </section>
      <details className="border-t pt-3">
        <summary className="cursor-pointer text-xs text-muted-foreground">
          建议命令 · {issue.suggested_cli_commands.length} 条 · 仅复制，不执行
        </summary>
        <div className="mt-2 space-y-2">
          {issue.suggested_cli_commands.length
            ? issue.suggested_cli_commands.map((command) => (
                <CopyableCommand key={command} command={command} />
              ))
            : "暂无推荐命令。"}
        </div>
      </details>
    </article>
  );
}

/** 检查结果与合并能力相互独立，未知状态不显示成失败。 */
function Checks({ state }: { state: string | null }) {
  const known: Record<string, string> = { FAILURE: "检查失败", PENDING: "检查中", SUCCESS: "检查通过" };
  return (
    <Badge
      variant={
        state === "FAILURE"
          ? "error"
          : state === "PENDING"
            ? "warning"
            : state === "SUCCESS"
              ? "ready"
              : "default"
      }
    >
      {state ? (known[state] ?? state) : "检查状态未知"}
    </Badge>
  );
}

/** 保留完整分支、提交和每条检查明细。 */
function PrBlock({ issue }: { issue: IssueMonitoringSnapshot }) {
  const pr = issue.pr;
  if (!pr) return <p className="text-xs text-muted-foreground">未匹配到 PR</p>;
  const name = `PR #${pr.number ?? "?"}${pr.is_draft ? " · 草稿" : ""}`;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {pr.url ? (
          <a href={pr.url} target="_blank" rel="noreferrer" className="text-primary hover:underline">
            {name} <IconExternalLink className="inline size-3" />
          </a>
        ) : (
          name
        )}
        <Checks state={pr.checks_state} />
        <Badge variant={pr.mergeable === false ? "error" : "default"}>
          {pr.mergeable === false ? "存在冲突" : pr.mergeable === true ? "可合并" : "合并状态未知"}
        </Badge>
      </div>
      <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <code>{pr.branch || "—"}</code>
        <span>
          Head <code title={pr.head_sha}>{pr.head_sha?.slice(0, 7) || "—"}</code>
        </span>
        <span>
          Base <code title={pr.base_sha}>{pr.base_sha?.slice(0, 7) || "—"}</code>
        </span>
      </div>
      {!!pr.checks_summary.length && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">检查明细 · {pr.checks_summary.length} 项</summary>
          <ul className="mt-2 list-disc space-y-1 pl-5">
            {pr.checks_summary.map((line, index) => (
              <li key={index}>{line}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

/** 无本地工作区时仅显示一行提示。 */
function WorktreeBlock({ issue }: { issue: IssueMonitoringSnapshot }) {
  const wt = issue.worktree;
  if (!wt.exists) return <p className="text-xs text-muted-foreground">Worktree · 未找到本地路径</p>;
  return (
    <div className="rounded-md border border-slate-200 p-3 text-sm dark:border-slate-800">
      <div className="flex items-center justify-between font-medium text-slate-700 dark:text-slate-200">
        <span>Worktree</span>
        <Badge variant={wt.is_clean ? "ready" : "warning"}>{wt.is_clean ? "clean" : "dirty"}</Badge>
      </div>
      <dl className="mt-2 grid grid-cols-1 gap-1 text-xs text-slate-600 dark:text-slate-300">
        <div>
          <dt className="inline text-slate-400">path: </dt>
          <dd className="inline font-mono break-all">{wt.path || "—"}</dd>
        </div>
        <div>
          <dt className="inline text-slate-400">branch: </dt>
          <dd className="inline font-mono">{wt.branch || "—"}</dd>
        </div>
        <div>
          <dt className="inline text-slate-400">head: </dt>
          <dd className="inline font-mono">{wt.head_sha?.slice(0, 7) || "—"}</dd>
        </div>
      </dl>
      {wt.dirty_files.length > 0 ? (
        <details className="mt-2 text-xs text-slate-500">
          <summary className="cursor-pointer">未跟踪变更 ({wt.dirty_files.length})</summary>
          <ul className="mt-1 space-y-0.5">
            {wt.dirty_files.map((file) => (
              <li key={file} className="font-mono">
                {file}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

/** 按快照顺序展示事件，不合并相同阶段的不同记录。 */
function TimelineList({ issue }: { issue: IssueMonitoringSnapshot }) {
  if (issue.timeline.length === 0) {
    return <p className="text-sm text-slate-500">尚无事件记录。</p>;
  }
  return (
    <ol className="ml-1 border-l">
      {issue.timeline.map((entry, index) => (
        <li
          key={`${entry.comment_index}-${entry.cycle}-${index}`}
          className="flex items-start gap-3 pb-3 text-sm last:pb-0"
        >
          <span className="mt-1.5 -ml-[3.5px] size-1.5 shrink-0 rounded-full bg-primary/70" />
          <div className="flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-xs text-slate-500">第 {entry.cycle} 轮</span>
              <span title={entry.phase} className="font-medium">
                {runtimePhaseLabel(entry.phase)}
              </span>
              {entry.action ? <Badge variant="default">{entry.action}</Badge> : null}
              {entry.mergeable === false ? <Badge variant="error">存在冲突</Badge> : null}
              {entry.checks_state && <Checks state={entry.checks_state} />}
            </div>
            {entry.summary && <p className="text-xs text-muted-foreground">{entry.summary}</p>}
            {entry.head_sha ? (
              <div className="text-xs text-slate-500">
                head <span className="font-mono">{entry.head_sha.slice(0, 7)}</span>
                {entry.pr_branch ? (
                  <>
                    {" "}
                    · branch <span className="font-mono">{entry.pr_branch}</span>
                  </>
                ) : null}
              </div>
            ) : null}
          </div>
        </li>
      ))}
    </ol>
  );
}
