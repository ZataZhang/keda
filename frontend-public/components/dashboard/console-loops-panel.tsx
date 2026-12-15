"use client";

// Agent Runner 管理终端的「定时任务（Loops）」面板：
// 展示本机已注册的全部 `kc loop` 条目（含未到点、被 skip_when 跳过或已暂停的任务），
// 并提供按状态筛选、搜索、暂停/恢复与立即触发操作。

import { useCallback, useEffect, useMemo, useState } from "react";
import { Pause, Play, RefreshCw, Search, ChevronRight } from "lucide-react";
import { toast } from "sonner";

import { ConsoleToolbar } from "@/components/layout/console-page";
import { LoopDetailSheet, mergeHint } from "./loop-detail-sheet";
import { LoopMemoryControl } from "@/components/dashboard/loop-memory-sheet";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchConsoleLoops, runConsoleLoopNow, setConsoleLoopEnabled } from "@/lib/api/console";
import type { ConsoleLoopEntry, ConsoleLoopRunResult } from "@/lib/api/types";
import { formatLocalDateTime } from "@/lib/utils";

/** 只翻译可以直接判断的固定计划，复杂表达式保留原文。 */
function scheduleLabel(loop: ConsoleLoopEntry) {
  if (loop.schedule_kind === "interval") {
    const interval = /^(\d+)([smhd])$/.exec(loop.schedule_expression);
    if (interval) {
      const units: Record<string, string> = {
        s: "秒",
        m: "分钟",
        h: "小时",
        d: "天",
      };
      return `每 ${interval[1]} ${units[interval[2]]}`;
    }
  }
  if (loop.schedule_kind === "cron") {
    const fixed = /^([0-5]?\d) ([01]?\d|2[0-3]) \* \* (\*|[0-7])$/.exec(loop.schedule_expression);
    if (fixed) {
      const period = fixed[3] === "*" ? "每天" : "每周" + "日一二三四五六日"[Number(fixed[3])];
      return period + " " + fixed[2].padStart(2, "0") + ":" + fixed[1].padStart(2, "0");
    }
  }
  return loop.schedule_expression;
}

/** 跳过条件与执行错误分开显示，原始诊断保留在展开区。 */
function skipLabel(reason: string) {
  const issue = /^previous Issue #(\d+) is still open/.exec(reason);
  if (issue) return "等待 Issue #" + issue[1] + " 关闭";
  if (reason.startsWith("skip_when ")) return "满足跳过条件";
  return "上次跳过";
}

const loopColumns =
  "grid min-w-0 grid-cols-2 items-center gap-x-3 gap-y-2 px-2 @[47rem]:grid-cols-[minmax(0,1fr)_8rem_10rem_15rem]";

/** 对齐任务名、计划和下次执行时间，展开后可核对原始配置。 */
function LoopRow({ loop, actions }: { loop: ConsoleLoopEntry; actions: React.ReactNode }) {
  const [expanded, setExpanded] = useState(false);
  const next = formatLocalDateTime(loop.next_fire_at);
  return (
    <li data-testid={`loop-row-${loop.id}`} className="min-w-0 py-3 hover:bg-muted/25">
      <div className={loopColumns}>
        <LoopDetailSheet loop={loop}>
          <button
            type="button"
            data-testid={`loop-detail-open-${loop.id}`}
            className="group col-span-2 flex min-w-0 items-start gap-1.5 text-left @[47rem]:col-span-1"
          >
            <ChevronRight className="mt-0.5 size-4 shrink-0 text-muted-foreground group-hover:text-primary" />
            <span className="grid min-w-0 gap-1">
              <span className="text-sm font-semibold break-words group-hover:text-primary">
                {loop.id} <span className="text-xs font-normal text-primary">详情</span>
              </span>
              <span className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
                <span className="inline-flex items-center gap-1">
                  <span
                    className={`size-1.5 rounded-full ${loop.enabled ? "bg-emerald-600" : "bg-muted-foreground"}`}
                  />
                  {loop.enabled ? "启用中" : "已暂停"}
                </span>
                <span className="break-all">{loop.repo_id}</span>
              </span>
            </span>
          </button>
        </LoopDetailSheet>
        <div className="min-w-0 text-sm break-words tabular-nums">
          <div>{scheduleLabel(loop)}</div>
          <div className="mt-1 text-xs text-muted-foreground">{loop.timezone_name || "未指定时区"}</div>
        </div>
        <div className="min-w-0 text-xs tabular-nums">
          <span className="text-muted-foreground @[47rem]:sr-only">下次触发 </span>
          <span className="font-medium">{loop.enabled ? next : "已暂停"}</span>
          <div className="mt-1 text-muted-foreground">累计 {loop.fire_count} 次</div>
        </div>
        <div className="col-span-2 flex flex-wrap items-center justify-end gap-1 @[47rem]:col-span-1">
          {actions}
        </div>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 pr-2 pl-8 text-xs text-muted-foreground">
        {mergeHint(loop.labels) && (
          <span
            className="rounded bg-primary/10 px-1.5 py-0.5 text-primary"
            title="任务注册标签，合并仍须满足检查和审批条件"
          >
            {mergeHint(loop.labels)}
          </span>
        )}
        <span className="break-all">执行器 {loop.agent}</span>
        <span className="tabular-nums">
          {loop.last_fire_at ? "上次触发 " + formatLocalDateTime(loop.last_fire_at) : "尚未触发"}
        </span>
        {loop.last_skip_reason && (
          <button
            className="text-amber-700 hover:underline dark:text-amber-400"
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            {skipLabel(loop.last_skip_reason)}
          </button>
        )}
        {loop.last_error && (
          <button
            className="max-w-full truncate text-destructive hover:underline"
            aria-expanded={expanded}
            onClick={() => setExpanded(!expanded)}
          >
            最近错误 · {loop.last_error}
          </button>
        )}
      </div>
      {expanded && (
        <div className="mt-3 space-y-2 rounded-md bg-muted/60 px-3 py-2 text-xs break-words text-muted-foreground sm:ml-8">
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <span>
              计划{" "}
              <code>
                {loop.schedule_kind}:{loop.schedule_expression}
              </code>
            </span>
            <span>产出 {loop.output}</span>
            <span>推进 {loop.managed_by}</span>
            {!loop.enabled && loop.next_fire_at && <span>原定触发 {next}</span>}
          </div>
          {!!loop.labels.length && <p>标签 {loop.labels.join(" · ")}</p>}
          {loop.skip_when && (
            <p>
              跳过条件 <code>{loop.skip_when}</code>
            </p>
          )}
          {loop.last_skip_reason && (
            <p data-testid={`loop-skip-reason-${loop.id}`}>最近跳过原因 · {loop.last_skip_reason}</p>
          )}
          {loop.last_error && (
            <p className="text-destructive" data-testid={`loop-error-${loop.id}`}>
              {loop.last_error}
            </p>
          )}
        </div>
      )}
    </li>
  );
}

type LoopFilter = "all" | "enabled" | "paused";

interface ConsoleLoopsPanelProps {
  /** 手动触发某个定时任务后通知父级刷新值守看板。 */
  onLoopFired?: () => void;
}

/** 格式化单次手动触发回执为简明中文提示。 */
function formatLoopRunFeedback(runResult: ConsoleLoopRunResult): string {
  if (runResult.status === "fired") {
    const issuePart = runResult.issue_number ? `（Issue #${runResult.issue_number}）` : "";
    return `定时任务「${runResult.loop_id}」已触发${issuePart}`;
  }
  if (runResult.status === "skipped_active") {
    return `定时任务「${runResult.loop_id}」已暂停造票：${runResult.skipped_reason ?? "上一轮任务仍未关闭"}`;
  }
  if (runResult.status === "skipped_condition" || runResult.status === "skipped_duplicate") {
    return `定时任务「${runResult.loop_id}」已跳过：${runResult.skipped_reason ?? runResult.status}`;
  }
  return `定时任务「${runResult.loop_id}」已完成（${runResult.status}）`;
}

/**
 * 渲染已注册定时循环任务（Loop）的列表与管理操作。
 *
 * @param props - 触发回调。
 * @returns 定时任务面板。
 */
export function ConsoleLoopsPanel({ onLoopFired }: ConsoleLoopsPanelProps) {
  const [loops, setLoops] = useState<ConsoleLoopEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<LoopFilter>("all");
  const [query, setQuery] = useState("");
  const [pendingActionKey, setPendingActionKey] = useState<string | null>(null);

  const handleRefresh = useCallback(async () => {
    setLoading(true);
    try {
      const registeredLoops = await fetchConsoleLoops();
      setLoops(registeredLoops);
      setErrorMessage(null);
    } catch (error: unknown) {
      setErrorMessage(error instanceof Error ? error.message : String(error));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchConsoleLoops()
      .then((registeredLoops) => {
        if (cancelled) return;
        setLoops(registeredLoops);
        setErrorMessage(null);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setErrorMessage(error instanceof Error ? error.message : String(error));
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const enabledCount = useMemo(() => loops.filter((loopEntry) => loopEntry.enabled).length, [loops]);
  const pausedCount = loops.length - enabledCount;

  const visibleLoops = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return loops.filter((loopEntry) => {
      if (statusFilter === "enabled" && !loopEntry.enabled) {
        return false;
      }
      if (statusFilter === "paused" && loopEntry.enabled) {
        return false;
      }
      if (!needle) {
        return true;
      }
      const haystack = [
        loopEntry.id,
        loopEntry.repo_id,
        loopEntry.agent,
        loopEntry.schedule_expression,
        loopEntry.managed_by,
        loopEntry.last_skip_reason,
        loopEntry.last_error,
        scheduleLabel(loopEntry),
        mergeHint(loopEntry.labels),
        ...loopEntry.labels,
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [loops, statusFilter, query]);

  const handleToggleEnabled = useCallback(async (loopEntry: ConsoleLoopEntry) => {
    const nextEnabled = !loopEntry.enabled;
    setPendingActionKey(`toggle:${loopEntry.id}`);
    try {
      const updatedLoop = await setConsoleLoopEnabled(loopEntry.id, nextEnabled);
      setLoops((prevLoops) =>
        prevLoops.map((existingLoop) => (existingLoop.id === updatedLoop.id ? updatedLoop : existingLoop))
      );
      toast.success(
        nextEnabled ? `已恢复定时任务「${updatedLoop.id}」` : `已暂停定时任务「${updatedLoop.id}」`
      );
    } catch (error: unknown) {
      const detail = error instanceof Error ? error.message : String(error);
      toast.error(`切换定时任务状态失败：${detail}`);
    } finally {
      setPendingActionKey(null);
    }
  }, []);

  const handleRunNow = useCallback(
    async (loopEntry: ConsoleLoopEntry) => {
      setPendingActionKey(`run:${loopEntry.id}`);
      try {
        const outcome = await runConsoleLoopNow(loopEntry.id);
        setLoops((prevLoops) =>
          prevLoops.map((existingLoop) => (existingLoop.id === outcome.loop.id ? outcome.loop : existingLoop))
        );
        toast.success(formatLoopRunFeedback(outcome.result));
        if (outcome.result.status === "fired") {
          onLoopFired?.();
        }
      } catch (error: unknown) {
        const detail = error instanceof Error ? error.message : String(error);
        toast.error(`触发定时任务失败：${detail}`);
      } finally {
        setPendingActionKey(null);
      }
    },
    [onLoopFired]
  );

  return (
    <div className="@container flex min-h-0 min-w-0 flex-col gap-3 pt-1" data-testid="console-loops-panel">
      <ConsoleToolbar aria-label="定时任务筛选与刷新">
        <div className="flex flex-wrap items-center gap-1" role="group" aria-label="按启用状态筛选定时任务">
          <LoopFilterChip
            active={statusFilter === "all"}
            label="全部"
            count={loops.length}
            onClick={() => setStatusFilter("all")}
            testId="loops-filter-all"
          />
          <LoopFilterChip
            active={statusFilter === "enabled"}
            label="启用中"
            count={enabledCount}
            onClick={() => setStatusFilter("enabled")}
            testId="loops-filter-enabled"
          />
          <LoopFilterChip
            active={statusFilter === "paused"}
            label="已暂停"
            count={pausedCount}
            onClick={() => setStatusFilter("paused")}
            testId="loops-filter-paused"
          />
        </div>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          <label className="relative min-w-0 flex-1 text-xs text-muted-foreground">
            <span className="sr-only">搜索定时任务 ID、仓库或执行器</span>
            <Search className="absolute top-2 left-2 size-4" aria-hidden />
            <Input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索 Loop / 仓库 / 执行器"
              className="h-8 w-full pl-8 sm:w-64"
              data-testid="loops-search-input"
            />
          </label>
          <Button
            size="sm"
            variant="outline"
            disabled={loading}
            onClick={() => void handleRefresh()}
            data-testid="loops-refresh-button"
          >
            <RefreshCw size={13} aria-hidden className={loading ? "animate-spin" : undefined} />
            刷新
          </Button>
        </div>
      </ConsoleToolbar>

      {errorMessage ? (
        <div
          className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300"
          data-testid="loops-error-banner"
        >
          读取定时任务列表失败：{errorMessage}
        </div>
      ) : null}

      {loading && loops.length === 0 ? (
        <div className="space-y-2" data-testid="loops-loading">
          <Skeleton className="h-20 w-full rounded-md" />
          <Skeleton className="h-20 w-full rounded-md" />
        </div>
      ) : visibleLoops.length === 0 ? (
        <div
          className="rounded-md border border-dashed border-slate-200 p-6 text-center text-sm text-slate-500 dark:border-slate-800"
          data-testid="loops-empty"
        >
          {loops.length === 0
            ? "当前尚未注册任何定时任务；可通过 `kc loop create` 添加。"
            : "没有符合筛选条件的定时任务。"}
        </div>
      ) : (
        <div className="min-w-0">
          <div
            aria-hidden
            className={
              loopColumns + " hidden border-y bg-muted/50 py-2 text-xs text-muted-foreground @[47rem]:grid"
            }
          >
            <span className="pl-5">任务 / 仓库</span>
            <span>执行计划</span>
            <span>下次触发 · 本地时间</span>
            <span className="pr-2 text-right">操作</span>
          </div>
          <ul className="min-w-0 divide-y border-b" data-testid="loops-list">
            {visibleLoops.map((loopEntry) => {
              const togglePending = pendingActionKey === `toggle:${loopEntry.id}`;
              const runPending = pendingActionKey === `run:${loopEntry.id}`;
              const anyPending = pendingActionKey !== null;
              return (
                <LoopRow
                  key={loopEntry.id}
                  loop={loopEntry}
                  actions={
                    <>
                      <LoopMemoryControl loop={loopEntry} />
                      <Button
                        size="sm"
                        variant="ghost"
                        className="px-2 text-xs"
                        disabled={anyPending}
                        onClick={() => void handleToggleEnabled(loopEntry)}
                        data-testid={`loop-toggle-${loopEntry.id}`}
                      >
                        {loopEntry.enabled ? (
                          <>
                            <Pause size={12} aria-hidden />
                            {togglePending ? "暂停中…" : "暂停"}
                          </>
                        ) : (
                          <>
                            <Play size={12} aria-hidden />
                            {togglePending ? "恢复中…" : "恢复"}
                          </>
                        )}
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="px-2 text-xs"
                        disabled={anyPending}
                        onClick={() => void handleRunNow(loopEntry)}
                        data-testid={`loop-run-${loopEntry.id}`}
                      >
                        <Play size={12} aria-hidden />
                        {runPending ? "触发中…" : "立即触发"}
                      </Button>
                    </>
                  }
                />
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}

/** 定时任务状态筛选胶囊。 */
function LoopFilterChip({
  active,
  label,
  count,
  onClick,
  testId,
}: {
  active: boolean;
  label: string;
  count: number;
  onClick: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`inline-flex h-8 items-center gap-1 rounded-md px-2.5 text-xs transition-colors ${
        active
          ? "bg-muted font-medium text-foreground"
          : "border-border text-muted-foreground hover:bg-muted hover:text-foreground"
      }`}
      data-testid={testId}
    >
      {label} <span className="tabular-nums">{count}</span>
    </button>
  );
}
