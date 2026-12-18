"use client";

// 统一运行时看板的任务列表：按真实生命周期分桶呈现 Issue Agent 运行。
//
// 数据只来自 Console 的注册仓库观测路径（`.../console/runtime/tasks`），
// 不掺托管进程日志。颜色永远伴随文字：状态色只是加速识别，读屏与色觉障碍
// 用户都能从文案得到同样信息。降级信息（来源不可用、首扫未完成、行数截断）
// 单独呈现，避免「列表为空」被读成「一切正常」。

import { matchesRuntimeTask } from "@/lib/runtime-task";
import { recoveryHeadline, recoverySummary } from "./recovery-summary";
import { RuntimeTaskExecutor } from "./runtime-task-executor";
import { TaskLabels } from "./task-labels";
import { TaskPreview, TaskViews, MatchedText } from "./task-browser";
import { useEffect, useRef, useMemo, useState, type ReactNode } from "react";
import { FileCheck2, Play, Search } from "lucide-react";
import {
  FIELD_LABELS,
  RuntimeColumnSettings,
  useRuntimeColumnLayout,
  type Field,
} from "./runtime-column-layout";

import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { Badge } from "@/components/ui/badge";
import { formatLifecycleDuration } from "@/components/backlog/prd-lifecycle-format";
import type { RuntimeTaskEntry, RuntimeTaskStatus } from "@/lib/api/types";
import { ExternalLinkPill } from "./external-link-pill";
import { FilterRecovery, TaskShortcuts, useTaskFit } from "./task-tools";
import { cn, formatLocalDateTime } from "@/lib/utils";
import {
  extractLoopId,
  runtimeTaskOrigin,
  isDependencyWaitingRuntimeTask,
  isQueuedRuntimeTask,
} from "@/lib/runtime-task";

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
  status: 78,
  origin: 110,
  title: 200,
  phase: 68,
  outcome: 68,
  machine: 130,
  agent: 130,
  duration: 94,
  started: 94,
  labels: 84,
  links: 126,
  time: 70,
};

const NARROW_WIDTHS: Record<Field, number> = {
  ...DEFAULT_WIDTHS,
  origin: 102,
  title: 182,
  phase: 64,
  outcome: 64,
  machine: 115,
  agent: 115,
  duration: 88,
  started: 88,
  links: 120,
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
  monitor_snapshot: "仓库监控快照不可用，任务状态可能缺失或过期；请到「仓库监控」查看同步状态。",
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
  viewButtons?: ReactNode;
  children?: ReactNode;
  onVisible: (rows: RuntimeTaskEntry[]) => void;
  compact?: boolean;
  paneWidth?: number;
  restorePane?: (split: boolean, width: number) => void;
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
  viewButtons,
  children,
  tasks,
  selectedKey,
  onSelect,
  unavailableSources = [],
  syncStatus = "ready",
  missingRepoIds = [],
  truncated = false,
  onVisible,
  compact = false,
  paneWidth = 38,
  restorePane,
}: RuntimeTaskListProps) {
  const input = useRef<HTMLInputElement>(null);
  const [statusFilter, setStatusFilter] = useState<RuntimeTaskStatus | "all" | "active">("active");
  const [originFilter, setOriginFilter] = useState<"all" | ReturnType<typeof runtimeTaskOrigin>>("all");
  const [query, setQuery] = useState("");
  const [sortState, setSortState] = useState<{
    field: "status" | "origin" | "title" | "time";
    direction: "asc" | "desc";
  }>(() => {
    try {
      const parsedSort: unknown = JSON.parse(localStorage.getItem("keda.runtime.task-sort.v1") ?? "null");
      if (
        parsedSort &&
        typeof parsedSort === "object" &&
        ["status", "origin", "title", "time"].includes((parsedSort as { field?: string }).field ?? "") &&
        ["asc", "desc"].includes((parsedSort as { direction?: string }).direction ?? "")
      ) {
        return parsedSort as { field: "status" | "origin" | "title" | "time"; direction: "asc" | "desc" };
      }
    } catch {
      /* 损坏或不可用的排序偏好回退默认值。 */
    }
    return { field: "status", direction: "asc" };
  });
  const { layout, save, groups: original } = useRuntimeColumnLayout();
  const { widths, startResize, changeWidth, resetWidths, saveWidths } = useRuntimeColumnWidths();
  const { groups, container, adaptive, toggle, narrow } = useTaskFit(original, DEFAULT_WIDTHS, widths);
  const columnSizes = narrow ? NARROW_WIDTHS : DEFAULT_WIDTHS;
  useEffect(() => {
    const apply = () => {
      setStatusFilter("blocked");
      setQuery("");
      setOriginFilter("all");
    };
    window.addEventListener("kc:blocked", apply);
    return () => window.removeEventListener("kc:blocked", apply);
  }, []);
  const columnKeys = groups.map((group) => group.join("+"));
  const tableColumnWidths = groups.map(
    (group, index) => widths[columnKeys[index]] ?? Math.max(...group.map((field) => columnSizes[field])),
  );
  const tableColumns = tableColumnWidths
    .map((width, index) =>
      groups[index].includes("title") && !widths[columnKeys[index]]
        ? `minmax(${width}px, 2fr)`
        : `${width}px`,
    )
    .join(" ");
  const tableMinWidth =
    24 + tableColumnWidths.reduce((sum, width) => sum + width, 0) + (groups.length - 1) * 8;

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

  const sortedTasks = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const filteredTasks = statusMatchedTasks.filter((task) => {
      if (originFilter !== "all" && runtimeTaskOrigin(task) !== originFilter) return false;
      if (!needle) {
        return true;
      }
      return matchesRuntimeTask(task, needle);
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

  // 分栏按表格的实际状态文案分组，同组保留原始顺序，键盘导航也使用屏幕顺序。
  const { visibleTasks, headings } = useMemo(() => {
    const headings = new Map<number, string>();
    if (!compact || sortState.field !== "status") return { visibleTasks: sortedTasks, headings };
    const buckets = new Map<string, RuntimeTaskEntry[]>();
    for (const task of sortedTasks) {
      const label = runtimeStatusPresentation(task.status, task.waiting_reason).label;
      const bucket = buckets.get(label);
      if (bucket) bucket.push(task);
      else buckets.set(label, [task]);
    }
    const visibleTasks: RuntimeTaskEntry[] = [];
    for (const [label, rows] of buckets) {
      headings.set(visibleTasks.length, label + " · " + rows.length);
      visibleTasks.push(...rows);
    }
    return { visibleTasks, headings };
  }, [compact, sortState.field, sortedTasks]);
  useEffect(() => onVisible(visibleTasks), [visibleTasks, onVisible]);
  const terms = [...new Set(query.trim().split(/\s+/).filter(Boolean))];
  const hasFilters = terms.length > 0 || statusFilter !== "active" || originFilter !== "all";
  /** 保存用户选择的排序字段和方向。 */
  function updateSort(field: typeof sortState.field) {
    const nextSort = {
      field,
      direction:
        sortState.field === field && sortState.direction === "asc" ? ("desc" as const) : ("asc" as const),
    };
    setSortState(nextSort);
    try {
      localStorage.setItem("keda.runtime.task-sort.v1", JSON.stringify(nextSort));
    } catch {
      /* 存储不可用时仅保留会话内排序。 */
    }
  }
  /** 恢复默认排序和列宽，并清除对应偏好。 */
  function resetTaskLayout() {
    resetWidths();
    toggle(false);
    setSortState({ field: "status", direction: "asc" });
    try {
      localStorage.removeItem("keda.runtime.task-sort.v1");
    } catch {
      /* 存储不可用时仅恢复会话内默认排序。 */
    }
  }
  const unavailableSourceMessages = unavailableSources
    .filter((source) => source !== "monitor_snapshot" || syncStatus !== "pending_first_sync")
    .map(
      (source) => UNAVAILABLE_SOURCE_MESSAGES[source] ?? `数据来源「${source}」不可用，相关字段可能不完整。`,
    );

  const filterHeaders: Partial<Record<Field, ReactNode>> = {
    status: (
      <label className="min-w-0">
        <span className="sr-only">按状态筛选任务</span>
        <NativeSelect
          value={statusFilter}
          onChange={(event) => setStatusFilter(event.target.value as typeof statusFilter)}
          className="h-6 w-full border-0 bg-transparent px-0 text-xs shadow-none"
          data-testid="runtime-status-filter"
        >
          <option value="active">活动 · {tasks.filter(isActiveRuntimeTask).length}</option>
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
          onChange={(event) => setOriginFilter(event.target.value as typeof originFilter)}
          className="h-6 w-full border-0 bg-transparent px-0 text-xs shadow-none"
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
  };

  return (
    <div className="flex min-h-0 flex-col gap-3" data-testid="runtime-task-list">
      <section className="@container min-w-0 bg-card" aria-label="任务列表">
        <div className="flex flex-wrap items-center gap-2 border-b py-2" data-testid="task-toolbar">
          {viewButtons && <div className="flex gap-1">{viewButtons}</div>}
          <h2 className="text-xs whitespace-nowrap max-md:sr-only">
            <span className="sr-only">任务列表</span>
            <span className="ml-1 font-normal text-muted-foreground tabular-nums">
              {visibleTasks.length} / {tasks.length}
            </span>
          </h2>
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
            <label className="relative min-w-40 flex-1 max-md:basis-full">
              <span className="sr-only">搜索仓库、Issue 号、Loop 或标题</span>
              <Search
                className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground"
                aria-hidden
              />
              <Input
                ref={input}
                type="search"
                onKeyDown={(event) => {
                  if (event.key === "Escape" && !event.nativeEvent.isComposing) {
                    event.stopPropagation();
                    setQuery("");
                  }
                  if (event.key === "Enter" && !event.nativeEvent.isComposing && visibleTasks[0])
                    onSelect(visibleTasks[0]);
                }}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索任务、仓库或标签"
                title="搜索任务、仓库、执行器或标签"
                className="h-8 w-full bg-background pl-8 text-sm"
                data-testid="runtime-task-search"
              />
            </label>
            <TaskViews
              view={{
                presentation: { layout, widths, adaptive, split: compact, paneWidth },
                query,
                status: statusFilter,
                origin: originFilter,
                sort: sortState,
              }}
              restore={(v) => {
                setQuery(v.query);
                setOriginFilter(v.origin);
                setStatusFilter(v.status);
                setSortState(v.sort);
                const style = v.presentation;
                if (
                  style &&
                  Array.isArray(style.layout) &&
                  style.widths &&
                  typeof style.split === "boolean" &&
                  typeof style.adaptive === "boolean" &&
                  Number.isFinite(style.paneWidth)
                ) {
                  save(style.layout);
                  saveWidths(style.widths);
                  toggle(style.adaptive);
                  restorePane?.(style.split, style.paneWidth);
                }
              }}
            />
            <TaskShortcuts />
            {!compact && (
              <button
                className="hidden rounded-md border px-2 py-1.5 text-xs aria-pressed:bg-muted md:block"
                aria-pressed={adaptive}
                onClick={() => toggle(!adaptive)}
              >
                自适应
              </button>
            )}
            {!compact && (
              <RuntimeColumnSettings
                layout={layout}
                save={(next) => {
                  toggle(false);
                  save(next);
                }}
                onResetLayout={resetTaskLayout}
              />
            )}
            <label className="flex items-center gap-1 text-xs text-muted-foreground">
              <span className="hidden @[58rem]:inline">排序</span>
              <NativeSelect
                aria-label="任务排序字段"
                value={sortState.field}
                onChange={(event) => updateSort(event.target.value as typeof sortState.field)}
                className="h-8 w-24 text-xs"
                data-testid="runtime-task-sort-field"
              >
                <option value="status">状态</option>
                <option value="origin">来源</option>
                <option value="title">标题</option>
                <option value="time">最近时间</option>
              </NativeSelect>
              <button
                type="button"
                aria-label="切换排序方向"
                data-testid="runtime-task-sort-direction"
                onClick={() => updateSort(sortState.field)}
                className="h-8 rounded-md border px-2"
              >
                {sortState.direction === "asc" ? "升序" : "降序"}
              </button>
            </label>
          </div>
        </div>
        {hasFilters && (
          <div className="flex flex-wrap items-center gap-2 border-b px-3 py-2 text-xs text-muted-foreground">
            {terms.map((term) => (
              <button
                className="rounded bg-muted px-2 py-1"
                key={term}
                onClick={() => {
                  setQuery(terms.filter((word) => word !== term).join(" "));
                  input.current?.focus();
                }}
              >
                {term} ×
              </button>
            ))}
            {statusFilter !== "active" && (
              <button onClick={() => setStatusFilter("active")}>
                {statusFilter === "all" ? "全部" : STATUS_PRESENTATION[statusFilter]?.label} ×
              </button>
            )}
            {originFilter !== "all" && (
              <button onClick={() => setOriginFilter("all")}>{originFilter} ×</button>
            )}
            <button
              className="ml-auto text-primary"
              onClick={() => {
                setQuery("");
                setOriginFilter("all");
                setStatusFilter("active");
                input.current?.focus();
              }}
            >
              清空筛选
            </button>
          </div>
        )}
        <div
          className={
            compact
              ? "grid h-[calc(100dvh-12rem)] min-h-96 overflow-hidden rounded-b-lg border border-t-0"
              : undefined
          }
          style={
            compact
              ? { gridTemplateColumns: "minmax(310px," + paneWidth + "%) 7px minmax(0,1fr)" }
              : undefined
          }
        >
          <div
            ref={container}
            className={compact ? "min-w-0 overflow-auto bg-muted/25" : "overflow-x-auto"}
            data-testid="runtime-task-table-scroll"
          >
            {compact ? (
              <div className="sticky top-0 z-10 grid grid-cols-2 gap-3 border-b bg-card px-3 py-1">
                {filterHeaders.status}
                {filterHeaders.origin}
              </div>
            ) : (
              <>
                <button
                  type="button"
                  onClick={resetWidths}
                  className={cn(
                    "hidden px-3 py-1 text-xs text-muted-foreground",
                    Object.keys(widths).length > 0 && "md:block",
                  )}
                >
                  恢复默认列宽
                </button>

                <div
                  className="task-grid-head grid items-center gap-2 border-b border-border bg-muted/40 px-3 py-1 text-xs text-muted-foreground"
                  style={{ gridTemplateColumns: tableColumns, minWidth: tableMinWidth }}
                  data-testid="runtime-task-table-head"
                >
                  {groups.map((group, index) => (
                    <div
                      key={columnKeys[index]}
                      className="relative min-w-0 pr-1"
                      data-fields={group.join(" ")}
                    >
                      {group.map((field) => (
                        <div key={field} className={filterHeaders[field] ? undefined : "max-md:hidden"}>
                          {filterHeaders[field] ?? FIELD_LABELS[field]}
                        </div>
                      ))}
                      <span
                        role="separator"
                        aria-orientation="vertical"
                        aria-label={`调整${group.map((field) => FIELD_LABELS[field]).join("、")}列宽`}
                        aria-valuemin={64}
                        aria-valuemax={1600}
                        aria-valuenow={Math.round(tableColumnWidths[index])}
                        title="拖动或使用左右方向键调整列宽；双击恢复默认"
                        tabIndex={0}
                        onPointerDown={(event) => startResize(event, columnKeys[index])}
                        onKeyDown={(event) => {
                          if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                            event.preventDefault();
                            changeWidth(
                              columnKeys[index],
                              event.currentTarget.parentElement!.getBoundingClientRect().width +
                                (event.key === "ArrowRight" ? 16 : -16),
                            );
                          }
                        }}
                        onDoubleClick={resetWidths}
                        className="absolute top-0 -right-1 h-full w-2 cursor-col-resize touch-none border-r border-border hover:border-primary focus:border-primary"
                      />
                    </div>
                  ))}
                </div>
              </>
            )}
            {syncStatus === "pending_first_sync" ? (
              <p className="text-xs text-amber-700 dark:text-amber-300" data-testid="runtime-degraded">
                尚未获得可用的首次监控快照，任务列表还不能反映真实运行；请到「仓库监控」查看同步状态。
              </p>
            ) : null}
            {unavailableSourceMessages.length > 0 ? (
              <p className="text-xs text-amber-700 dark:text-amber-300" data-testid="runtime-source-partial">
                看板数据不完整：{unavailableSourceMessages.join("；")}
              </p>
            ) : null}
            {missingRepoIds.length > 0 ? (
              <p className="text-xs text-slate-500" data-testid="runtime-missing-repos">
                尚无监控快照的仓库：{missingRepoIds.join("、")}。
              </p>
            ) : null}

            {visibleTasks.length === 0 ? (
              <div className="p-6 text-center text-sm text-muted-foreground" data-testid="runtime-task-empty">
                {tasks.length === 0
                  ? syncStatus === "pending_first_sync"
                    ? "等待首次同步后显示任务。"
                    : "当前没有已注册仓库的运行任务。"
                  : statusFilter === "active" && !query.trim()
                    ? "当前没有活动任务；可切换「全部」「已完成」或「已关闭」查看历史。"
                    : "没有符合筛选条件的任务。"}
                <FilterRecovery
                  terms={terms}
                  tasks={tasks}
                  matched={statusMatchedTasks}
                  status={statusFilter}
                  origin={originFilter}
                  change={(patch) => {
                    if (patch.query !== undefined) setQuery(patch.query);
                    if (patch.allStatuses) setStatusFilter("all");
                    if (patch.allOrigins) setOriginFilter("all");
                    input.current?.focus();
                  }}
                />
              </div>
            ) : (
              <ul
                className="task-grid-body min-h-0 divide-y divide-border overflow-y-auto"
                style={{ minWidth: compact ? 0 : tableMinWidth }}
              >
                {visibleTasks.map((task, index) =>
                  compact ? (
                    <li key={runtimeTaskKey(task)}>
                      {headings.has(index) && (
                        <div className="flex gap-2 border-b bg-muted/60 px-5 py-2 text-xs text-muted-foreground">
                          {headings.get(index)}
                        </div>
                      )}
                      <TaskPreview
                        showStatus={sortState.field !== "status"}
                        task={task}
                        query={query}
                        identity={runtimeTaskKey(task)}
                        current={runtimeTaskKey(task) === selectedKey}
                        onSelect={() => onSelect(task)}
                      />
                    </li>
                  ) : (
                    <RuntimeTaskRow
                      query={query}
                      key={runtimeTaskKey(task)}
                      task={task}
                      selected={runtimeTaskKey(task) === selectedKey}
                      onSelect={onSelect}
                      groups={groups}
                      tableColumns={tableColumns}
                      relatedTasks={tasks}
                    />
                  ),
                )}
              </ul>
            )}
          </div>
          {children}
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
  query,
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
  query: string;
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
  const recovery = recoverySummary(task);
  const taskSummary = isQueuedRuntimeTask(task)
    ? isDependencyWaitingRuntimeTask(task)
      ? "本轮尚未开始，等待上游依赖满足。"
      : "本轮尚未开始，等待 Runner 领取任务。"
    : task.status === "blocked"
      ? task.blocking_reason?.trim() || task.status_reason || "查看阻塞原因"
      : task.status === "failed"
        ? recovery
          ? recoveryHeadline(recovery)
          : task.failure_reason || task.last_error_summary || task.status_reason || "查看失败原因"
        : task.status_reason || "查看任务详情";
  const redundantSummary =
    !query &&
    (taskSummary.startsWith("当前监控标签") ||
      (task.status === "completed" && taskSummary === "运行账本终态：completed"));
  const observedAt = runtimeTaskTime(task);
  const observedAtLabel = observedAt ? formatLocalDateTime(observedAt) : null;
  const showRunInfo = !isQueuedRuntimeTask(task);
  const phase = showRunInfo
    ? (task.pipeline_stage ?? (task.status === "failed" ? task.failure_stage : null))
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
        <MatchedText text={originLabel} query={query} />
      </span>
    ),
    title: (
      <button
        type="button"
        data-task-key={runtimeTaskKey(task)}
        aria-current={selected ? "true" : undefined}
        onClick={() => onSelect(task)}
        className="block w-full min-w-0 text-left"
      >
        <span
          className="block truncate text-[11px] leading-4 font-semibold text-muted-foreground"
          title={identity}
        >
          <MatchedText text={identity} query={query} />
          {task.head_sha && redundantSummary && (
            <span aria-hidden="true" className="ml-2 hidden font-mono font-normal md:inline">
              {task.head_sha.slice(0, 8)}
            </span>
          )}
        </span>
        <strong
          className="block text-sm leading-5 font-medium break-words text-foreground md:line-clamp-2"
          title={task.issue_title ?? undefined}
        >
          <MatchedText query={query} text={task.issue_title ?? "（账本未记录标题）"} />
        </strong>
        <span
          className={cn(
            "block text-[11px] leading-4 break-words text-muted-foreground md:truncate",
            redundantSummary && "md:sr-only",
          )}
          title={taskSummary}
        >
          <MatchedText text={taskSummary} query={query} />{" "}
          {task.head_sha && <MatchedText text={task.head_sha.slice(0, 10)} query={query} />}
        </span>
        {task.dependency_issues?.length ? (
          <span className="block text-xs text-primary md:[&>span]:truncate">
            依赖：
            {task.dependency_issues.map((number) => `#${number}`).join("、")}
            <RuntimeTaskDependencyPolicy task={task} />
          </span>
        ) : null}
      </button>
    ),
    phase: (
      <span className="min-w-0 text-xs text-muted-foreground" data-testid="runtime-task-row-phase">
        {phase ? (
          <Badge variant="review" title={`最近阶段：${runtimePhaseLabel(phase)}`}>
            {runtimePhaseLabel(phase)}
          </Badge>
        ) : (
          "—"
        )}
      </span>
    ),
    outcome: (
      <span className="min-w-0 text-xs text-muted-foreground" data-testid="runtime-task-row-outcome">
        {showRunInfo && task.last_outcome ? (OUTCOME_LABELS[task.last_outcome] ?? task.last_outcome) : "—"}
      </span>
    ),
    machine: !showRunInfo ? (
      "本轮未开始"
    ) : task.executor_host ? (
      <RuntimeTaskExecutor task={task} className="block max-w-full truncate rounded-md" />
    ) : (
      <>
        <span className="md:sr-only">执行机器：</span>未知
      </>
    ),
    agent: showRunInfo ? (
      <>
        <span className="md:sr-only">最近执行：</span>
        <MatchedText text={task.agent ?? "未知"} query={query} />
      </>
    ) : (
      "—"
    ),
    duration:
      showRunInfo && task.duration_seconds != null ? <RuntimeTaskDuration task={task} compact /> : "—",
    started:
      showRunInfo && task.started_at ? (
        <span title={formatLocalDateTime(task.started_at)} className="block truncate tabular-nums">
          <span className="md:sr-only">开始：</span>
          {formatLocalDateTime(task.started_at).slice(5, 16)}
        </span>
      ) : (
        "—"
      ),
    labels: <TaskLabels task={task} query={query} />,
    links: (
      <div
        className="flex min-w-0 flex-wrap items-center gap-1 text-[11px] [&>span>a]:px-1.5 [&>span>button]:px-1"
        data-testid="runtime-task-links"
      >
        <RuntimeTaskDependencies task={task} tasks={relatedTasks} showPolicy={false} />
        {task.published_prd_url ? (
          <ExternalLinkPill
            href={task.published_prd_url}
            label="已发布 PRD"
            tone="issue"
            linkTestId="runtime-task-published-prd"
            copyTestId="runtime-task-published-prd-copy"
            description="入队时固定的需求版本"
          />
        ) : null}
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
            className="inline-flex size-6 items-center justify-center rounded-md border border-amber-200 bg-amber-50 text-amber-700 hover:bg-amber-100 dark:border-amber-900 dark:bg-amber-950/50 dark:text-amber-300 dark:hover:bg-amber-900"
            title="查看该任务的交付证据"
            data-testid="runtime-task-evidence-page"
          >
            <FileCheck2 size={14} aria-hidden />
            <span className="sr-only">查看证据</span>
          </button>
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
  };
  return (
    <li className={cn("relative", selected ? "bg-primary/5" : "hover:bg-muted/40")}>
      <div
        data-testid={`runtime-task-row-${task.repo_id}-${task.issue_number}`}
        onClick={(event) => {
          if (!(event.target as Element).closest("button, a")) onSelect(task);
        }}
      >
        <div
          data-testid="runtime-task-row-metadata"
          style={{ gridTemplateColumns: tableColumns }}
          className="task-row-grid grid min-w-0 items-center gap-2 px-3 py-1.5 text-sm"
        >
          {groups.map((group) => (
            <div key={group.join("+")} className="flex min-w-0 flex-col items-start gap-0.5 max-md:contents">
              {group.map((field) => (
                <div
                  key={field}
                  data-field={field}
                  className={cn(
                    "w-full min-w-0 text-xs text-muted-foreground",
                    field === "agent" && "md:truncate",
                  )}
                  title={field === "agent" && showRunInfo ? (task.agent ?? undefined) : undefined}
                >
                  {cells[field]}
                </div>
              ))}
            </div>
          ))}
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
              <span className="font-medium text-slate-900 dark:text-slate-100">{identity} 证据视频</span>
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

/**
 * 本地证据视频的播放地址。
 *
 * 路径由后端按 registry 登记的仓库根目录解析，前端只传身份参数，因此不能借这个
 * 端点读任意文件。
 *
 * @param task - 当前任务行。
 * @returns 可直接交给 <video src> 的同源地址。
 */
export function evidenceVideoUrl(task: RuntimeTaskEntry): string {
  const params = new URLSearchParams({
    repo_id: task.repo_id,
    issue: String(task.issue_number),
  });
  if (task.prd_path) params.set("prd_path", task.prd_path);
  return `/api/v1/agent-runner/console/runtime/evidence/video?${params.toString()}`;
}

/** 共享运行耗时口径，区分历史运行和当前轮次。 */
export function RuntimeTaskDuration({
  task,
  historical = false,
  compact = false,
}: {
  task: RuntimeTaskEntry;
  historical?: boolean;
  compact?: boolean;
}) {
  if (!historical && isQueuedRuntimeTask(task)) return null;
  if (task.duration_seconds === null) return null;
  const label = task.finished_at ? "上次运行耗时" : task.status === "running" ? "本轮耗时" : "记录耗时";
  return (
    <span title={label}>
      <span className={compact ? "md:sr-only" : undefined}>{label}：</span>
      {formatLifecycleDuration(task.duration_seconds)}
    </span>
  );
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
          ? "mt-1 line-clamp-2 block max-w-full text-xs break-words text-amber-800 dark:text-amber-300"
          : "block rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-sm break-words whitespace-pre-wrap text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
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
