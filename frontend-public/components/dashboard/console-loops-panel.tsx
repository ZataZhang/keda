"use client";

// Agent Runner 管理终端的「定时任务（Loops）」面板：
// 展示本机已注册的全部 `kc loop` 条目（含未到点、被 skip_when 跳过或已暂停的任务），
// 并提供按状态筛选、搜索、暂停/恢复与立即触发操作。

import { useCallback, useEffect, useMemo, useState } from "react";
import { Pause, Play, RefreshCw } from "lucide-react";
import { toast } from "sonner";

import { ConsoleToolbar } from "@/components/layout/console-page";
import { LoopMemoryControl } from "@/components/dashboard/loop-memory-sheet";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  fetchConsoleLoops,
  runConsoleLoopNow,
  setConsoleLoopEnabled,
} from "@/lib/api/console";
import type { ConsoleLoopEntry, ConsoleLoopRunResult } from "@/lib/api/types";
import { formatLocalDateTime } from "@/lib/utils";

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

  const enabledCount = useMemo(
    () => loops.filter((loopEntry) => loopEntry.enabled).length,
    [loops],
  );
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
        prevLoops.map((existingLoop) =>
          existingLoop.id === updatedLoop.id ? updatedLoop : existingLoop,
        ),
      );
      toast.success(
        nextEnabled
          ? `已恢复定时任务「${updatedLoop.id}」`
          : `已暂停定时任务「${updatedLoop.id}」`,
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
          prevLoops.map((existingLoop) =>
            existingLoop.id === outcome.loop.id ? outcome.loop : existingLoop,
          ),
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
    [onLoopFired],
  );

  return (
    <div className="flex min-h-0 flex-col gap-3" data-testid="console-loops-panel">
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
          <label className="flex items-center gap-2 text-xs text-slate-500">
            <span className="sr-only">搜索定时任务 ID、仓库或执行器</span>
            <Input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索 Loop / 仓库 / 执行器"
              className="h-8 w-56"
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
        <ul className="flex min-h-0 flex-col gap-2" data-testid="loops-list">
          {visibleLoops.map((loopEntry) => {
            const togglePending = pendingActionKey === `toggle:${loopEntry.id}`;
            const runPending = pendingActionKey === `run:${loopEntry.id}`;
            const anyPending = pendingActionKey !== null;
            const scheduleText = `${loopEntry.schedule_kind}:${loopEntry.schedule_expression}`;
            return (
              <li
                key={loopEntry.id}
                className="rounded-md border border-slate-200 px-3 py-2.5 text-sm dark:border-slate-800"
                data-testid={`loop-row-${loopEntry.id}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant={loopEntry.enabled ? "ready" : "blocked"}>
                        {loopEntry.enabled ? "启用中" : "已暂停"}
                      </Badge>
                      <Badge variant="supervising">{loopEntry.repo_id}</Badge>
                      <span className="font-medium text-slate-900 dark:text-slate-100">
                        {loopEntry.id}
                      </span>
                      <span className="font-mono text-xs text-slate-600 dark:text-slate-300">
                        {scheduleText}
                        {loopEntry.timezone_name ? ` (${loopEntry.timezone_name})` : ""}
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
                      <span className="font-mono">
                        下次触发：{loopEntry.next_fire_at ? formatLocalDateTime(loopEntry.next_fire_at) : "—"}
                      </span>
                      <span className="font-mono">
                        上次触发：{loopEntry.last_fire_at ? formatLocalDateTime(loopEntry.last_fire_at) : "尚未触发"}
                      </span>
                      <span className="font-mono">累计：{loopEntry.fire_count} 次</span>
                      <span>执行器：{loopEntry.agent}</span>
                      <span>产出：{loopEntry.output}</span>
                      <span>推进：{loopEntry.managed_by}</span>
                      {loopEntry.labels.length > 0 ? (
                        <span>标签：{loopEntry.labels.join(" ")}</span>
                      ) : null}
                    </div>
                    {loopEntry.last_skip_reason ? (
                      <p
                        className="text-xs text-amber-700 dark:text-amber-300"
                        data-testid={`loop-skip-reason-${loopEntry.id}`}
                      >
                        最近未造票：{loopEntry.last_skip_reason}
                      </p>
                    ) : null}
                    {loopEntry.last_error ? (
                      <p
                        className="text-xs text-red-700 dark:text-red-300"
                        data-testid={`loop-error-${loopEntry.id}`}
                      >
                        最近错误：{loopEntry.last_error}
                      </p>
                    ) : null}
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    <LoopMemoryControl loop={loopEntry} />
                    <Button
                      size="sm"
                      variant="outline"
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
                      variant="outline"
                      disabled={anyPending}
                      onClick={() => void handleRunNow(loopEntry)}
                      data-testid={`loop-run-${loopEntry.id}`}
                    >
                      <Play size={12} aria-hidden />
                      {runPending ? "触发中…" : "立即触发"}
                    </Button>
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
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
      className={`inline-flex h-8 items-center gap-1 rounded-md border px-2.5 text-xs transition-colors ${
        active
          ? "border-primary bg-primary text-primary-foreground"
          : "border-border text-muted-foreground hover:bg-muted hover:text-foreground"
      }`}
      data-testid={testId}
    >
      {label} <span className="tabular-nums">{count}</span>
    </button>
  );
}
