"use client";

// 统一运行时看板的任务列表：按真实生命周期分桶呈现 Issue Agent 运行。
//
// 数据只来自 Console 的注册仓库观测路径（`.../console/runtime/tasks`），
// 不掺托管进程日志。颜色永远伴随文字：状态色只是加速识别，读屏与色觉障碍
// 用户都能从文案得到同样信息。降级信息（来源不可用、首扫未完成、行数截断）
// 单独呈现，避免「列表为空」被读成「一切正常」。

import { RuntimeTaskExecutor } from "./runtime-task-executor";
import { useMemo, useState, type ReactNode } from "react";
import { Check, Copy, Play } from "lucide-react";
import { FIELD_LABELS, RuntimeColumnSettings, useRuntimeColumnLayout, type Field } from "./runtime-column-layout";

import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Badge } from "@/components/ui/badge";
import { formatLifecycleDuration } from "@/components/backlog/prd-lifecycle-format";
import type { RuntimeTaskEntry, RuntimeTaskStatus } from "@/lib/api/types";
import { handleExternalLinkClick } from "@/lib/open-external";
import { cn, formatLocalDateTime } from "@/lib/utils";
import { extractLoopId, runtimeTaskOrigin, isDependencyWaitingRuntimeTask, isQueuedRuntimeTask } from "@/lib/runtime-task";

import { RuntimeTaskDependencies, RuntimeTaskDependencyPolicy } from "./runtime-task-dependencies";
import { STATUS_PRESENTATION, runtimeStatusPresentation } from "./runtime-task-presentation";
export { runtimeStatusPresentation } from "./runtime-task-presentation";

import { useRuntimeColumnWidths } from "./runtime-column-widths";

import { RuntimeTaskHumanReviewPage } from "./runtime-task-evidence-page";
import { runtimePhaseLabel } from "./runtime-task-phase";

/** 状态列筛选选项：``all`` 加上后端可能给出的每个分桶。 */
const STATUS_FILTERS: RuntimeTaskStatus[] = [
  "running",
  "deferred",
  "blocked",
  "failed",
  "waiting",
  "completed",
  "closed",
  "unknown",
];

const DEFAULT_WIDTHS: Record<Field, number> = {
  status: 80, origin: 100, title: 250, phase: 80, outcome: 70, machine: 155, agent: 125,
  duration: 105, started: 145, labels: 125, links: 125, time: 70,
};

/** 运行结果文案在行内与详情说明中共用。 */
const OUTCOME_LABELS: Record<string, string> = {
  completed: "成功",
  success: "成功",
  failed: "失败",
  blocked: "阻塞",
  deferred: "暂缓重试",
};

/** 后端运行摘要降级来源的人读说明，避免把内部来源 ID 当成错误信息。 */
const UNAVAILABLE_SOURCE_MESSAGES: Record<string, string> = {
  monitor_snapshot:
    "仓库监控快照不可用，任务状态可能缺失或过期；请到「仓库监控」查看同步状态。",
  run_history: "运行历史不可用，任务结果与耗时信息可能不完整。",
  attempt_ledger: "执行尝试记录不可用，阶段、执行器与重试信息可能不完整。",
  invocation_ledger: "模型调用记录不可用，流水线节点、当前执行器与失败诊断可能不完整。",
};

/** 任务身份文案：``keda#283``，前端选路与展示共用。 */
export function runtimeTaskKey(task: RuntimeTaskEntry): string {
  return `${task.repo_id}#${task.issue_number}`;
}

/** PR 链接文案，只有确认是草稿时才加上「draft」标记。 */
export function runtimeTaskPrLabel(task: RuntimeTaskEntry): string {
  const prName = task.pr_number ? `PR #${task.pr_number}` : "PR";
  return task.pr_is_draft === true ? `${prName} · draft` : prName;
}

/** 最近时间列与排序使用相同的时间来源。 */
function runtimeTaskTime(task: RuntimeTaskEntry): string {
  return task.last_observed_at ?? task.finished_at ?? task.started_at ?? "";
}

interface RuntimeTaskListProps {
  /** 摘要任务列表（已按后端顺序呈现：状态优先级 → 新近度）。 */
  tasks: RuntimeTaskEntry[];
  /** 当前选中任务键；``null`` 表示尚未选中。 */
  selectedKey: string | null;
  /** 点击某一行时回调选中任务。 */
  onSelect: (task: RuntimeTaskEntry) => void;
  /** 来源不可用的标识（``monitor_snapshot`` 等），用于降级横幅。 */
  unavailableSources?: string[];
  /** 快照同步状态，用于区分「没有任务」与「尚未同步」。 */
  syncStatus?: string;
  /** 启用但还没有快照的仓库标识。 */
  missingRepoIds?: string[];
  /** 摘要是否因行数上限被截断。 */
  truncated?: boolean;
}

/**
 * 渲染运行看板任务列表（含筛选、搜索与空态/降级态）。
 *
 * @param props - 任务数据与选中回调。
 * @returns 任务列表面板。
 */
export function RuntimeTaskList({
  tasks,
  selectedKey,
  onSelect,
  unavailableSources = [],
  syncStatus = "ready",
  missingRepoIds = [],
  truncated = false,
}: RuntimeTaskListProps) {
  const [statusFilter, setStatusFilter] = useState<RuntimeTaskStatus | "all" | "active">("active");
  const [originFilter, setOriginFilter] = useState<"all" | ReturnType<typeof runtimeTaskOrigin>>("all");
  const [query, setQuery] = useState("");
  const [sortState, setSortState] = useState<{ field: "status" | "origin" | "title" | "time"; direction: "asc" | "desc" }>(() => {
    try {
      const parsedSort: unknown = JSON.parse(localStorage.getItem("keda.runtime.task-sort.v1") ?? "null");
      if (parsedSort && typeof parsedSort === "object" &&
        ["status", "origin", "title", "time"].includes((parsedSort as { field?: string }).field ?? "") &&
        ["asc", "desc"].includes((parsedSort as { direction?: string }).direction ?? "")) {
        return parsedSort as { field: "status" | "origin" | "title" | "time"; direction: "asc" | "desc" };
      }
    } catch { /* 损坏或不可用的排序偏好回退默认值。 */ }
    return { field: "status", direction: "asc" };
  });
  const { layout, save, groups } = useRuntimeColumnLayout();
  const { widths, startResize, changeWidth, resetWidths } = useRuntimeColumnWidths();
  const columnKeys = groups.map(group => group.join("+"));
  const tableColumnWidths = groups.map((group, index) =>
    widths[columnKeys[index]] ?? Math.max(...group.map(field => DEFAULT_WIDTHS[field])));
  const tableColumns = tableColumnWidths.map((width, index) =>
    groups[index].includes("title") && !widths[columnKeys[index]] ? `minmax(${width}px, 2fr)` : `${width}px`).join(" ");
  const tableMinWidth = 24 + tableColumnWidths.reduce((sum, width) => sum + width, 0)
    + (groups.length - 1) * 8;

  const counts = useMemo(() => {
    const bucket: Record<string, number> = {};
    for (const task of tasks) {
      bucket[task.status] = (bucket[task.status] ?? 0) + 1;
    }
    return bucket;
  }, [tasks]);

  const statusMatchedTasks = useMemo(() => {
    return tasks.filter((task) => {
      if (statusFilter === "active") {
        return isActiveRuntimeTask(task);
      }
      return statusFilter === "all" || task.status === statusFilter;
    });
  }, [tasks, statusFilter]);

  const originCounts = useMemo(() => {
    const counts = { Loop: 0, PRD: 0, Issue: 0 };
    for (const task of statusMatchedTasks) counts[runtimeTaskOrigin(task)]++;
    return counts;
  }, [statusMatchedTasks]);

  const visibleTasks = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const filteredTasks = statusMatchedTasks.filter((task) => {
      if (originFilter !== "all" && runtimeTaskOrigin(task) !== originFilter) return false;
      if (!needle) {
        return true;
      }
      const loopId = extractLoopId(task.labels);
      const haystack = [
        task.repo_id,
        task.repo_display_name ?? "",
        task.issue_title ?? "",
        `#${task.issue_number}`,
        runtimeTaskKey(task),
        loopId ? `loop/${loopId} ${loopId}` : "",
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
    // 状态升序沿用后端的状态优先级与同状态内的新近度；倒序只反转分组。
    if (sortState.field === "status" && sortState.direction === "asc") return filteredTasks;
    const statusOrder = new Map(statusMatchedTasks.map((task, index) => [task.status, index]));
    const orderedTasks = [...filteredTasks].sort((leftTask, rightTask) => {
      const values = {
        status: statusOrder.get(leftTask.status)! - statusOrder.get(rightTask.status)!,
        origin: runtimeTaskOrigin(leftTask).localeCompare(runtimeTaskOrigin(rightTask)),
        title: (leftTask.issue_title ?? "").localeCompare(rightTask.issue_title ?? ""),
        time: runtimeTaskTime(leftTask).localeCompare(runtimeTaskTime(rightTask)),
      };
      return values[sortState.field] * (sortState.direction === "asc" ? 1 : -1);
    });
    return orderedTasks;
  }, [statusMatchedTasks, originFilter, query, sortState]);

  /** 保存用户选择的排序字段和方向。 */
  function updateSort(field: typeof sortState.field) {
    const nextSort = { field, direction: sortState.field === field && sortState.direction === "asc" ? "desc" as const : "asc" as const };
    setSortState(nextSort);
    try { localStorage.setItem("keda.runtime.task-sort.v1", JSON.stringify(nextSort)); } catch { /* 存储不可用时仅保留会话内排序。 */ }
  }
  /** 恢复默认排序和列宽，并清除对应偏好。 */
  function resetTaskLayout() {
    resetWidths();
    setSortState({ field: "status", direction: "asc" });
    try { localStorage.removeItem("keda.runtime.task-sort.v1"); } catch { /* 存储不可用时仅恢复会话内默认排序。 */ }
  }
  const unavailableSourceMessages = unavailableSources
    .filter(
      (source) =>
        source !== "monitor_snapshot" || syncStatus !== "pending_first_sync",
    )
    .map(
      (source) =>
        UNAVAILABLE_SOURCE_MESSAGES[source] ??
        `数据来源「${source}」不可用，相关字段可能不完整。`,
    );

  const filterHeaders: Partial<Record<Field, ReactNode>> = {
    status: (
      <label className="min-w-0">
        <span className="sr-only">按状态筛选任务</span>
        <NativeSelect
          value={statusFilter}
          onChange={(event) =>
            setStatusFilter(event.target.value as typeof statusFilter)
          }
          className="h-8 w-full border-0 bg-transparent px-0 text-xs shadow-none"
          data-testid="runtime-status-filter"
        >
          <option value="active">
            活动 · {tasks.filter(isActiveRuntimeTask).length}
          </option>
          <option value="all">全部 · {tasks.length}</option>
          {STATUS_FILTERS.map((status) => (
            <option key={status} value={status}>
              {STATUS_PRESENTATION[status].label} · {counts[status] ?? 0}
            </option>
          ))}
        </NativeSelect>
      </label>
    ),
    origin: (
      <label className="min-w-0">
        <span className="sr-only">按任务来源筛选</span>
        <NativeSelect
          value={originFilter}
          onChange={(event) =>
            setOriginFilter(event.target.value as typeof originFilter)
          }
          className="h-8 w-full border-0 bg-transparent px-0 text-xs shadow-none"
          data-testid="runtime-origin-filter"
        >
          <option value="all">来源 · 全部 {statusMatchedTasks.length}</option>
          {Object.entries(originCounts).map(([origin, count]) => (
            <option key={origin} value={origin}>
              {origin} · {count}
            </option>
          ))}
        </NativeSelect>
      </label>
    ),
  }

  return (
    <div className="flex min-h-0 flex-col gap-3" data-testid="runtime-task-list">
      <section className="min-w-0 overflow-hidden rounded-xl border border-border bg-card" aria-label="任务列表">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-3 py-2">
          <h2 className="text-sm font-semibold text-foreground">
            任务列表 <span className="ml-1 font-normal tabular-nums text-muted-foreground">{tasks.length}</span>
          </h2>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <label className="min-w-0">
              <span className="sr-only">搜索仓库、Issue 号、Loop 或标题</span>
              <Input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索仓库 / Issue / Loop / 标题"
                className="h-8 w-56 max-w-full"
                data-testid="runtime-task-search"
              />
            </label>
            <RuntimeColumnSettings layout={layout} save={save} onResetLayout={resetTaskLayout} />
            <label className="flex items-center gap-1 text-xs text-muted-foreground">
              排序
              <NativeSelect aria-label="任务排序字段" value={sortState.field} onChange={(event) => updateSort(event.target.value as typeof sortState.field)} className="h-8 w-28" data-testid="runtime-task-sort-field">
                <option value="status">状态</option><option value="origin">来源</option><option value="title">标题</option><option value="time">最近时间</option>
              </NativeSelect>
              <button type="button" aria-label="切换排序方向" data-testid="runtime-task-sort-direction" onClick={() => updateSort(sortState.field)} className="h-8 rounded-md border px-2">{sortState.direction === "asc" ? "升序" : "降序"}</button>
            </label>
          </div>
        </div>
        <button type="button" onClick={resetWidths} className="self-end px-3 py-1 text-xs text-muted-foreground">恢复默认列宽</button>
        <div className="overflow-x-auto" data-testid="runtime-task-table-scroll">
        <div className="grid items-center gap-2 border-b border-border bg-muted/40 px-3 py-2 text-xs text-muted-foreground" style={{ gridTemplateColumns: tableColumns, minWidth: tableMinWidth }} data-testid="runtime-task-table-head">
          {groups.map((group, index) => <div key={columnKeys[index]} className="relative min-w-0 pr-2">
            {group.map(field => <div key={field}>{filterHeaders[field] ?? FIELD_LABELS[field]}</div>)}
            <span role="separator" aria-orientation="vertical" aria-label={`调整${group.map(field => FIELD_LABELS[field]).join("、")}列宽`} aria-valuemin={64} aria-valuemax={1600} aria-valuenow={Math.round(tableColumnWidths[index])} title="拖动或使用左右方向键调整列宽；双击恢复默认" tabIndex={0}
              onPointerDown={(event) => startResize(event, columnKeys[index])}
              onKeyDown={(event) => {
                if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                  event.preventDefault();
                  changeWidth(columnKeys[index], event.currentTarget.parentElement!.getBoundingClientRect().width + (event.key === "ArrowRight" ? 16 : -16));
                }
              }}
              onDoubleClick={resetWidths}
              className="absolute -right-1 top-0 h-full w-2 cursor-col-resize touch-none border-r border-border hover:border-primary focus:border-primary" />
          </div>)}
        </div>
      {syncStatus === "pending_first_sync" ? (
        <p className="text-xs text-amber-700 dark:text-amber-300" data-testid="runtime-degraded">
          尚未获得可用的首次监控快照，任务列表还不能反映真实运行；请到「仓库监控」查看同步状态。
        </p>
      ) : null}
      {unavailableSourceMessages.length > 0 ? (
        <p
          className="text-xs text-amber-700 dark:text-amber-300"
          data-testid="runtime-source-partial"
        >
          看板数据不完整：{unavailableSourceMessages.join("；")}
        </p>
      ) : null}
      {missingRepoIds.length > 0 ? (
        <p className="text-xs text-slate-500" data-testid="runtime-missing-repos">
          尚无监控快照的仓库：{missingRepoIds.join("、")}。
        </p>
      ) : null}

      {visibleTasks.length === 0 ? (
        <div
          className="p-6 text-center text-sm text-muted-foreground"
          data-testid="runtime-task-empty"
        >
          {tasks.length === 0
            ? syncStatus === "pending_first_sync"
              ? "等待首次同步后显示任务。"
              : "当前没有已注册仓库的运行任务。"
            : statusFilter === "active" && !query.trim()
              ? "当前没有活动任务；可切换「全部」「已完成」或「已关闭」查看历史。"
              : "没有符合筛选条件的任务。"}
        </div>
      ) : (
        <ul className="min-h-0 divide-y divide-border overflow-y-auto" style={{ minWidth: tableMinWidth }}>
          {visibleTasks.map((task) => (
            <RuntimeTaskRow
              key={runtimeTaskKey(task)}
              task={task}
              selected={runtimeTaskKey(task) === selectedKey}
              onSelect={onSelect}
              groups={groups}
              tableColumns={tableColumns}
              relatedTasks={tasks}
            />
          ))}
        </ul>
      )}
        </div>
      </section>
      {truncated ? (
        <p className="text-xs text-slate-500" data-testid="runtime-truncated">
          任务数超出看板上限，仅显示排序靠前的部分；历史复盘请看统计页。
        </p>
      ) : null}
    </div>
  );
}

/**
 * 看板单行任务：状态徽章 + 身份 + 阶段 + 执行者 + 耗时。
 *
 * 状态色永远与文字同现，颜色只是加速识别，不单独承担含义。
 *
 * @param props.task - 摘要里的一条任务。
 * @param props.selected - 是否为当前选中行。
 * @param props.onSelect - 点击行时回调。
 * @param props.groups - 用户选择在行内呈现的运行信息。
 * @param props.tableColumns - 与表头共用的列宽配置。
 * @returns 可点击的任务行。
 */
function RuntimeTaskRow({
  task,
  selected,
  onSelect,
  groups,
  tableColumns,
  relatedTasks,
}: {
  task: RuntimeTaskEntry;
  selected: boolean;
  onSelect: (task: RuntimeTaskEntry) => void;
  groups: Field[][];
  tableColumns: string;
  relatedTasks: RuntimeTaskEntry[];
}) {
  const presentation = runtimeStatusPresentation(task.status, task.waiting_reason);
  const loopId = extractLoopId(task.labels);
  const originLabel = loopId ? `Loop · ${loopId}` : runtimeTaskOrigin(task);
  const identity = `${task.repo_display_name ?? task.repo_id}#${task.issue_number}`;
  const issueUrl = task.issue_url;
  const prUrl = task.pr_url;
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [reviewPageOpen, setReviewPageOpen] = useState(false);
  const evidenceUrl = task.evidence_video_available ? evidenceVideoUrl(task) : null;
  const taskSummary = isQueuedRuntimeTask(task)
    ? isDependencyWaitingRuntimeTask(task)
      ? "本轮尚未开始，等待上游依赖满足。"
      : "本轮尚未开始，等待 Runner 领取任务。"
    : task.status === "blocked"
      ? task.blocking_reason?.trim() || task.status_reason || "查看阻塞原因"
      : task.status === "failed"
        ? task.failure_reason || task.last_error_summary || task.status_reason || "查看失败原因"
        : task.status_reason || "查看任务详情";
  const observedAt = runtimeTaskTime(task);
  const observedAtLabel = observedAt ? formatLocalDateTime(observedAt) : null;
  const showRunInfo = !isQueuedRuntimeTask(task);
  const phase = showRunInfo
    ? task.pipeline_stage ?? (task.status === "failed" ? task.failure_stage : null)
    : null;
  const cells: Record<Field, ReactNode> = {
    status: (
      <span>
        <Badge variant={presentation.variant}>{presentation.label}</Badge>
      </span>
    ),
    origin: (
      <span
        className="block min-w-0 truncate text-xs text-muted-foreground"
        title={originLabel}
        data-testid="runtime-task-origin"
      >
        {originLabel}
      </span>
    ),
    title: (
      <button
        type="button"
        aria-current={selected ? "true" : undefined}
        onClick={() => onSelect(task)}
        className="block w-full min-w-0 text-left"
      >
        <span className="block text-[11px] leading-4 font-semibold text-muted-foreground">
          {identity}
        </span>
        <strong
          className="block text-sm leading-5 font-medium break-words text-foreground"
          title={task.issue_title ?? undefined}
        >
          {task.issue_title ?? "（账本未记录标题）"}
        </strong>
        <span
          className="block text-[11px] leading-4 break-words text-muted-foreground"
          title={taskSummary}
        >
          {taskSummary}
        </span>
        {task.dependency_issues?.length ? (
          <span className="mt-1 block text-xs text-primary">
            依赖：
            {task.dependency_issues.map((number) => `#${number}`).join("、")}
            <RuntimeTaskDependencyPolicy task={task} />
          </span>
        ) : null}
      </button>
    ),
    phase: (
      <span
        className="min-w-0 text-xs text-muted-foreground"
        data-testid="runtime-task-row-phase"
      >
        {phase ? (
          <Badge
            variant="review"
            title={`最近阶段：${runtimePhaseLabel(phase)}`}
          >
            {runtimePhaseLabel(phase)}
          </Badge>
        ) : (
          "—"
        )}
      </span>
    ),
    outcome: (
      <span
        className="min-w-0 text-xs text-muted-foreground"
        data-testid="runtime-task-row-outcome"
      >
        {showRunInfo && task.last_outcome
          ? (OUTCOME_LABELS[task.last_outcome] ?? task.last_outcome)
          : "—"}
      </span>
    ),
    machine: !showRunInfo ? (
      "本轮未开始"
    ) : task.executor_host ? (
      <RuntimeTaskExecutor
        task={task}
        className="max-w-full break-all whitespace-normal"
      />
    ) : (
      "执行机器：未知"
    ),
    agent: showRunInfo ? `最近执行：${task.agent ?? "未知"}` : "—",
    duration:
      showRunInfo && task.duration_seconds != null ? (
        <RuntimeTaskDuration task={task} />
      ) : (
        "—"
      ),
    started:
      showRunInfo && task.started_at
        ? `开始：${formatLocalDateTime(task.started_at)}`
        : "—",
    labels: (
      <span className="flex min-w-0 flex-wrap items-start gap-1">
        {task.labels.length
          ? task.labels.map((label) => {
              const color = task.label_colors?.[label]
              const backgroundColor =
                color && /^[0-9a-f]{6}$/i.test(color) ? `#${color}` : undefined
              return (
                <span
                  key={label}
                  title={label}
                  className="max-w-full truncate rounded-full border bg-muted px-2 py-0.5 text-[11px] leading-4 font-medium"
                  style={
                    backgroundColor
                      ? {
                          backgroundColor,
                          color: labelTextColor(backgroundColor),
                        }
                      : undefined
                  }
                >
                  {label}
                </span>
              )
            })
          : "—"}
      </span>
    ),
    links: (
      <div
        className="flex min-w-0 flex-wrap items-center gap-1"
        data-testid="runtime-task-links"
      >
        <RuntimeTaskDependencies
          task={task}
          tasks={relatedTasks}
          showPolicy={false}
        />
        {issueUrl ? (
          <ExternalLinkPill
            href={issueUrl}
            label={`Issue #${task.issue_number}`}
            tone="issue"
            linkTestId="runtime-task-issue-link"
            copyTestId="runtime-task-issue-copy"
            description={`Issue #${task.issue_number}`}
          />
        ) : null}
        {prUrl ? (
          <ExternalLinkPill
            href={prUrl}
            label={runtimeTaskPrLabel(task)}
            tone="pr"
            linkTestId="runtime-task-pr-link"
            copyTestId="runtime-task-pr-copy"
            description={task.pr_number ? `PR #${task.pr_number}` : "PR"}
          />
        ) : null}
        {evidenceUrl ? (
          <button
            type="button"
            onClick={() => setEvidenceOpen(true)}
            className="rounded-md border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-700 dark:border-emerald-900 dark:bg-emerald-950/50 dark:text-emerald-300"
            title="播放该任务的证据视频"
            data-testid="runtime-task-evidence-play"
          >
            <Play size={11} aria-hidden /> Video
          </button>
        ) : null}
        {task.evidence_page_available ? (
          <button
            type="button"
            onClick={() => setReviewPageOpen(true)}
            className="rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] text-amber-700 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-300"
            title="查看该任务的交付证据"
            data-testid="runtime-task-evidence-page"
          >
            查看证据
          </button>
        ) : null}
      </div>
    ),
    time: (
      <span
        className="text-right text-[11px] leading-4 text-muted-foreground"
        title={observedAtLabel ?? undefined}
      >
        {observedAtLabel ? observedAtLabel.slice(5, 16) : "—"}
      </span>
    ),
  }
  return (
    <li className={cn("relative", selected ? "bg-primary/5" : "hover:bg-muted/40")}>
      <div data-testid={`runtime-task-row-${task.repo_id}-${task.issue_number}`}
        onClick={(event) => {
          if (!(event.target as Element).closest("button, a")) onSelect(task);
        }}>
        <div data-testid="runtime-task-row-metadata" style={{ gridTemplateColumns: tableColumns }}
          className="grid min-w-0 items-center gap-2 px-3 py-2 text-sm">
          {groups.map(group => <div key={group.join("+")} className="flex min-w-0 flex-col items-start gap-1">
            {group.map(field => <div key={field} className="w-full min-w-0 text-xs text-muted-foreground">
              {cells[field]}
            </div>)}
          </div>)}
        </div>
      </div>
      {evidenceOpen && evidenceUrl ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-6"
          role="dialog"
          aria-modal="true"
          aria-label={`${identity} 证据视频`}
          data-testid="runtime-task-evidence-dialog"
          onClick={() => setEvidenceOpen(false)}
        >
          <div
            className="w-full max-w-4xl rounded-lg bg-white p-3 shadow-xl dark:bg-slate-900"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="mb-2 flex items-center justify-between gap-3 text-sm">
              <span className="font-medium text-slate-900 dark:text-slate-100">
                {identity} 证据视频
              </span>
              <span className="flex items-center gap-3 text-xs">
                <a href={evidenceUrl} target="_blank" rel="noreferrer" className="underline">
                  在新标签页打开
                </a>
                <button
                  type="button"
                  onClick={() => setEvidenceOpen(false)}
                  className="rounded-md border border-slate-200 px-2 py-0.5 dark:border-slate-700"
                >
                  关闭
                </button>
              </span>
            </div>
            <video
              src={evidenceUrl}
              controls
              autoPlay
              className="max-h-[70vh] w-full rounded-md bg-black"
              data-testid="runtime-task-evidence-video"
            />
          </div>
        </div>
      ) : null}
      {reviewPageOpen ? (
        <RuntimeTaskHumanReviewPage
          repoId={task.repo_id}
          issueNumber={task.issue_number}
          prdPath={task.prd_path}
          identity={identity}
          onClose={() => setReviewPageOpen(false)}
        />
      ) : null}
    </li>
  );
}

/** Issue / PR 胶囊的配色（左半是跳转链接，右半是复制按钮，共用同一个外壳）。 */
const LINK_PILL_TONES = {
  issue: {
    shell:
      "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-900 dark:bg-sky-950/50 dark:text-sky-300",
    segment: "hover:bg-sky-100 dark:hover:bg-sky-900/60",
    divider: "border-sky-200 dark:border-sky-900",
  },
  pr: {
    shell:
      "border-violet-200 bg-violet-50 text-violet-700 dark:border-violet-900 dark:bg-violet-950/50 dark:text-violet-300",
    segment: "hover:bg-violet-100 dark:hover:bg-violet-900/60",
    divider: "border-violet-200 dark:border-violet-900",
  },
} as const;

/**
 * 本地证据视频的播放地址。
 *
 * 路径由后端按 registry 登记的仓库根目录解析，前端只传身份参数，因此不能借这个
 * 端点读任意文件。
 *
 * @param task - 当前任务行。
 * @returns 可直接交给 <video src> 的同源地址。
 */
function evidenceVideoUrl(task: RuntimeTaskEntry): string {
  const params = new URLSearchParams({
    repo_id: task.repo_id,
    issue: String(task.issue_number),
  });
  if (task.prd_path) params.set("prd_path", task.prd_path);
  return `/api/v1/agent-runner/console/runtime/evidence/video?${params.toString()}`;
}

/**
 * 一分为二的外链胶囊：左半跳转，右半只复制 URL（复制不触发跳转）。
 *
 * @param props - 目标地址、左半文案、配色语义、两段各自的 testid 与读屏用描述。
 * @returns 可跳转 + 可复制的外链胶囊。
 */
function ExternalLinkPill({
  href,
  label,
  tone,
  linkTestId,
  copyTestId,
  description,
}: {
  href: string;
  label: string;
  tone: keyof typeof LINK_PILL_TONES;
  linkTestId: string;
  copyTestId: string;
  description: string;
}) {
  const [copied, setCopied] = useState(false);
  const toneClass = LINK_PILL_TONES[tone];

  /** 复制 URL；失败时保持图标不变，用户仍可选中链接文本手动复制。 */
  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(href);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // 复制失败是环境限制（非安全上下文/无权限），不该弹窗打断看板浏览。
    }
  }

  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-stretch overflow-hidden whitespace-nowrap rounded-md border leading-4",
        toneClass.shell,
      )}
    >
      <a
        href={href}
        target="_blank"
        rel="noreferrer"
        onClick={handleExternalLinkClick}
        className={cn("inline-flex items-center px-2 py-0.5", toneClass.segment)}
        data-testid={linkTestId}
      >
        {label}
      </a>
      <button
        type="button"
        onClick={() => void handleCopy()}
        className={cn("flex items-center border-l px-1.5", toneClass.divider, toneClass.segment)}
        aria-label={copied ? "已复制链接" : `复制 ${description} 链接`}
        title={copied ? "已复制" : `复制 ${description} 链接`}
        data-testid={copyTestId}
      >
        {copied ? <Check size={11} aria-hidden /> : <Copy size={11} aria-hidden />}
      </button>
    </span>
  );
}

/** 展示本机 PR 值守探活；未知不能当作未启动。 */
export function RuntimeTaskWatch({ task }: { task: RuntimeTaskEntry }) {
  if (task.status !== "waiting" || task.waiting_reason === "queued") return null;
  const label =
    task.review_daemon_running === true
      ? "PR 值守运行中"
      : task.review_daemon_running === false
        ? "PR 值守未启动"
        : "PR 值守状态未知";
  return (
    <span
      className="text-xs text-slate-500"
      title="仅观测本机 PR 值守进程；不代表当前正在执行或已获自动合并授权。"
    >
      {label}
    </span>
  );
}

/** 共享运行耗时口径，区分历史运行和当前轮次。 */
export function RuntimeTaskDuration({ task, historical = false }: { task: RuntimeTaskEntry; historical?: boolean }) {
  if (!historical && isQueuedRuntimeTask(task)) return null;
  if (task.duration_seconds === null) return null;
  const label = task.finished_at ? "上次运行耗时" : task.status === "running" ? "本轮耗时" : "记录耗时";
  return <span>{label}：{formatLifecycleDuration(task.duration_seconds)}</span>;
}

/**
 * 在任务行与详情里呈现最近一次请求人工处理的具体原因。
 *
 * @param props.task - 当前任务摘要。
 * @param props.compact - 是否使用任务行和桌面小窗的紧凑样式。
 * @returns 阻塞原因；没有对应监督摘要时返回 ``null``。
 */
export function RuntimeTaskBlockingReason({
  task,
  compact = false,
}: {
  task: RuntimeTaskEntry;
  compact?: boolean;
}) {
  const blockingReason = task.blocking_reason?.trim();
  if (task.status !== "blocked" || !blockingReason) return null;

  return (
    <span
      className={
        compact
          ? "mt-1 block max-w-full line-clamp-2 break-words text-xs text-amber-800 dark:text-amber-300"
          : "block whitespace-pre-wrap break-words rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
      }
      title={blockingReason}
      data-testid="runtime-task-blocking-reason"
    >
      阻塞原因：{blockingReason}
    </span>
  );
}

/** 活动列表包含状态待核实的任务，避免未知状态被历史任务掩盖。 */
export function isActiveRuntimeTask(task: RuntimeTaskEntry): boolean {
  return task.status !== "completed" && task.status !== "closed";
}

/** 在列表、小窗和详情中直接披露运行依据及历史终态。 */
export function RuntimeTaskObservation({
  task,
  showLastOutcome = !isQueuedRuntimeTask(task),
}: {
  task: RuntimeTaskEntry;
  /** 当前状态区域可隐藏历史结果，历史区域和列表默认保留。 */
  showLastOutcome?: boolean;
}) {
  const lastObservedStatus = task.last_observed_status
    ? runtimeStatusPresentation(task.last_observed_status, task.waiting_reason).label
    : null;
  const staleObservation = task.sync_error
    ? task.last_observed_at
      ? lastObservedStatus
        ? `最后确认状态：${lastObservedStatus} · ${formatLocalDateTime(task.last_observed_at)}（快照已过期）`
        : `最后一次同步：${formatLocalDateTime(task.last_observed_at)}（快照已过期；当时状态未能判定）`
      : "尚无可用的成功快照，GitHub 恢复后会重新确认。"
    : null;
  const reason = task.sync_error
    ? `状态同步失败，正在自动重试：${task.sync_error}。${staleObservation}`
    : task.status === "running"
      ? `${task.status_reason ?? "监控标记运行"}；运行标记不代表执行进程已探活。`
      : task.status === "unknown" || task.status === "closed" || task.status === "deferred"
        ? task.status_reason
        : null;
  const lastOutcome = showLastOutcome ? task.last_outcome : null;
  if (!reason && !lastOutcome) return null;
  return (
    <span className="mt-1 block text-xs text-slate-500" data-testid="runtime-task-observation">
      {reason}
      {reason && lastOutcome ? " · " : ""}
      {lastOutcome ? `上次运行结果：${OUTCOME_LABELS[lastOutcome] ?? lastOutcome}` : ""}
    </span>
  );
}

/** 根据标签底色的相对亮度选择对比度更高的文字。 */
function labelTextColor(hex: string): string {
  const [red, green, blue] = [1, 3, 5].map((offset) => {
    const channel = parseInt(hex.slice(offset, offset + 2), 16) / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.179 ? "#000" : "#fff";
}
