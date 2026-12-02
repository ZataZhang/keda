"use client"

import { ConsolePage, ConsolePageHeader, ConsoleToolbar } from "@/components/layout/console-page";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { IssueDetail } from "@/components/agent-runner/issue-detail";
import { ConsoleIssueDetail } from "@/components/agent-runner/console-issue-detail";
import type { IssueLabelsChangedInfo } from "@/components/agent-runner/issue-label-editor";
import { MonitorSettingsPanel } from "@/components/agent-runner/monitor-settings-panel";
import { DashboardSyncControl } from "@/components/dashboard/dashboard-sync-control";
import { RepositoryOverview } from "@/components/agent-runner/repository-overview";
import type { IssueScope } from "@/components/agent-runner/repository-overview";
import { RunnerStatusBar } from "@/components/agent-runner/runner-status-bar";
import { ConsoleLoopsPanel } from "@/components/dashboard/console-loops-panel";
import { RuntimeTaskDetail } from "@/components/dashboard/runtime-task-detail";
import { RuntimeTaskList } from "@/components/dashboard/runtime-task-list";
import {
  RuntimeRequestErrorNotice,
  type RuntimeBoardLoadError,
} from "@/components/dashboard/runtime-request-error";
import { ApiRequestError } from "@/lib/api/client";
import { formatLocalDateTime } from "@/lib/utils";
import { confirmAction } from "@/lib/confirm-action";
import {
  fetchIssueDetail,
  fetchMonitorIssueRevision,
  fetchOverviewJobsByRepo,
  fetchOverviewSnapshots,
  pollOverviewJob,
} from "@/lib/api/agentRunner";
import {
  executeIssueAction,
  executeRepositoryAction,
  fetchAllRepositoryIssues,
  fetchCompletionStats,
  fetchDesktopCompanionStatus,
  fetchMonitorSettings,
  fetchRuntimeTasks,
  openDesktopCompanionWindow,
} from "@/lib/api/console";
import type {
  ConsoleIssueEntry,
  DesktopCompanionState,
  IssueMonitoringSnapshot,
  MonitorSnapshotsResponse,
  RepositoryCompletionStats,
  RepositoryMonitoringOverview,
  RuntimeTaskEntry,
  RuntimeTaskSummary,
  UnreachableRepository,
} from "@/lib/api/types";

/** 轻量轮询本地快照的间隔：纯本地读，后台同步完成后界面自动跟上。 */
const POLL_INTERVAL_MS = 15_000;
const ISSUE_REVISION_POLL_MS = 3_000;

type LoadState =
  | { kind: "loading" }
  | {
      kind: "ready";
      repos: RepoSlot[];
      scannedAt: string;
      syncStatus: MonitorSnapshotsResponse["sync_status"];
      unreachable: UnreachableRepository[];
    }
  | { kind: "error"; message: string };

type RefreshState =
  | { kind: "idle" }
  | { kind: "syncing"; jobId: string; startedAt: number; scope: "all" | string };

/** Display state for a per-repository card refresh button. */
type RepoRefreshState =
  | { kind: "idle" }
  | { kind: "loading"; startedAt: number }
  | { kind: "ready" }
  | { kind: "error"; message: string };

const STUCK_THRESHOLD_SECONDS = 120;

/** Per-repository slot — one card on the dashboard. */
type RepoSlot =
  /** 当前启用但本地还没有快照：显示"尚未同步"占位卡，等待后端首扫。 */
  | { kind: "missing"; repoId: string }
  | { kind: "ready"; repository: RepositoryMonitoringOverview };

/** Concurrency-limited async helper: at most `limit` tasks run concurrently. */
async function runWithLimit<T>(
  items: T[],
  limit: number,
  worker: (item: T) => Promise<void>,
): Promise<void> {
  let index = 0;
  const launch = async () => {
    while (index < items.length) {
      const current = index++;
      await worker(items[current]);
    }
  };
  const launchers = Array.from({ length: Math.min(limit, items.length) }, () => launch());
  await Promise.all(launchers);
}

/** Repository id for a slot — missing slots carry the id without a payload. */
function getRepoIdFromSlot(slot: RepoSlot): string {
  if (slot.kind === "ready") return slot.repository.repo_id;
  return slot.repoId;
}

/** 把控制台请求错误分成连接失败、HTTP 错误和未分类错误。 */
function classifyConsoleRequestError(error: unknown): RuntimeBoardLoadError {
  if (error instanceof ApiRequestError) {
    return error.status === undefined
      ? { kind: "connection", detail: error.message }
      : { kind: "http", status: error.status, detail: error.message };
  }
  return {
    kind: "unknown",
    detail: error instanceof Error ? error.message : String(error),
  };
}

/** 将控制台请求错误转成带操作语境的提示，保留底层错误供排查。 */
function describeConsoleRequestFailure(error: unknown, operation: string): string {
  const requestError = classifyConsoleRequestError(error);
  if (requestError.kind === "connection") {
    return `${operation}没有收到本机 Console 的响应。请确认 Console 仍在运行后重试。`;
  }
  if (requestError.kind === "http") {
    return `${operation}失败（HTTP ${requestError.status}）：${requestError.detail}`;
  }
  return `${operation}失败：${requestError.detail || "未知错误"}`;
}

export default function DashboardPage() {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [selectedIssueNumber, setSelectedIssueNumber] = useState<number | null>(
    null,
  );
  const [selectedIssue, setSelectedIssue] =
    useState<IssueMonitoringSnapshot | null>(null);
  const [issueLabelRefreshVersion, setIssueLabelRefreshVersion] = useState(0);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [completionStats, setCompletionStats] = useState<
    RepositoryCompletionStats[]
  >([]);
  const [actionPending, setActionPending] = useState(false);
  const [refreshState, setRefreshState] = useState<RefreshState>({ kind: "idle" });
  const [repoRefresh, setRepoRefresh] = useState<Record<string, RepoRefreshState>>({});
  const [settingsOpen, setSettingsOpen] = useState(false);
  // 当前生效的全局同步间隔与开关：表头的间隔文案/倒计时都跟着它们走。
  const [syncIntervalMinutes, setSyncIntervalMinutes] = useState<number | null>(
    null,
  );
  const [syncEnabled, setSyncEnabled] = useState(false);
  // 「监控中 / 全部」范围切换与全量列表按仓库缓存（FR-4）。
  const [repoScope, setRepoScope] = useState<Record<string, IssueScope>>({});
  const [allIssuesByRepo, setAllIssuesByRepo] = useState<
    Record<string, ConsoleIssueEntry[] | undefined>
  >({});
  // 「全部」视图选中未监控 Issue 时的条目；与 selectedIssue 互斥。
  const [selectedEntry, setSelectedEntry] = useState<ConsoleIssueEntry | null>(
    null,
  );
  // 显式记录当前选中 Issue 所属仓库：未入队 Issue 无法从快照反查。
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  // 正在提交的仓库级一次性动作（"repoId:action"），用于按钮禁用。
  const [repoActionPending, setRepoActionPending] = useState<string | null>(
    null,
  );

  // 任务值守看板是默认页（FR-1）；原有仓库卡片视图保留在同一入口下，
  // 因为「跑一轮 / 复核一轮」这类仓库级动作仍挂在那里。
  const [view, setView] = useState<"runtime" | "monitor" | "loops">("runtime");
  const [runtimeSummary, setRuntimeSummary] = useState<RuntimeTaskSummary | null>(
    null,
  );
  const [runtimeError, setRuntimeError] = useState<RuntimeBoardLoadError | null>(null);
  const [runtimeRetryPending, setRuntimeRetryPending] = useState(false);
  const [selectedTask, setSelectedTask] = useState<RuntimeTaskEntry | null>(null);
  // 已提交的「切换执行器续跑」（task_key + 阶段 + 执行器）：动作成功后该 Issue
  // 已回到 ready 队列，但看板在下一次扫描前仍显示旧的失败态；没有这层记录时
  // 用户会以为没生效而重复点击，第二次必然撞上"只适用于失败 Issue"。
  const [executorSwitchQueued, setExecutorSwitchQueued] = useState<{
    taskKey: string;
    stage: string;
    executor: string;
  } | null>(null);
  const [companionState, setCompanionState] = useState<DesktopCompanionState | null>(
    null,
  );
  const [companionPending, setCompanionPending] = useState(false);
  const [companionError, setCompanionError] = useState<string | null>(null);

  const refreshAbortRef = useRef<AbortController | null>(null);

  /**
   * 读运行看板摘要：只走已注册仓库的 Console 观测路径，不掺托管进程日志。
   *
   * 失败只影响这块面板，仓库监控视图继续可用。
   */
  const loadRuntimeSummary = useCallback(async (signal?: AbortSignal, refreshEvidence = true) => {
    try {
      const summary = await fetchRuntimeTasks(refreshEvidence);
      if (signal?.aborted) return;
      setRuntimeSummary(summary);
      // 选中项跟着新一轮摘要刷新（按 task_key 对位）：否则右侧详情的状态 /
      // 阶段 / 耗时停在点击那一刻，与左侧列表的实时行不一致。
      setSelectedTask((prev) => {
        if (!prev) return prev;
        return summary.tasks.find((task) => task.task_key === prev.task_key) ?? prev;
      });
      // 已排队的续跑在任务离开 failed 后失效：那时它要么已被 Runner 认领，
      // 要么已经再次失败（可以重新选执行器），继续挡着按钮只会挡住第二次尝试。
      setExecutorSwitchQueued((prev) => {
        if (!prev) return prev;
        const refreshedTask = summary.tasks.find(
          (task) => task.task_key === prev.taskKey,
        );
        return refreshedTask && refreshedTask.status !== "failed" ? null : prev;
      });
      setRuntimeError(null);
    } catch (error: unknown) {
      if (signal?.aborted) return;
      setRuntimeError(classifyConsoleRequestError(error));
    }
  }, []);

  /** 用户主动重试摘要读取；后台轮询仍按自己的节奏继续。 */
  const handleRetryRuntimeSummary = useCallback(async () => {
    setRuntimeRetryPending(true);
    try {
      await loadRuntimeSummary();
    } finally {
      setRuntimeRetryPending(false);
    }
  }, [loadRuntimeSummary]);

  /** 开启或聚焦桌面小窗：动作结果由后端快照决定，前端不猜测窗口状态。 */
  const handleOpenCompanion = useCallback(async () => {
    setCompanionPending(true);
    setCompanionError(null);
    try {
      const snapshot = await openDesktopCompanionWindow();
      setCompanionState(snapshot);
    } catch (error: unknown) {
      setCompanionError(
        error instanceof Error ? error.message : "桌面小窗开启失败。",
      );
    } finally {
      setCompanionPending(false);
    }
  }, []);

  // 首屏读一次 companion 状态：未安装 / 平台不支持要在按钮旁说清楚，
  // 而不是等用户点了才知道。
  useEffect(() => {
    const controller = new AbortController();
    fetchDesktopCompanionStatus()
      .then((snapshot) => {
        if (controller.signal.aborted) return;
        setCompanionState(snapshot);
      })
      .catch(() => {
        // 状态探针失败不打扰：点击开窗时还会有反馈。
      });
    return () => {
      controller.abort();
    };
  }, []);

  // 读一次全局同步设置：表头要显示「每 N 分钟」，与设置面板里的选项同源。
  useEffect(() => {
    fetchMonitorSettings()
      .then((loaded) => {
        setSyncIntervalMinutes(Math.round(loaded.sync_interval_seconds / 60));
        setSyncEnabled(loaded.sync_enabled);
      })
      .catch(() => {
        // 读不到就不显示间隔，不猜默认值。
      });
  }, []);

  /**
   * 读本地快照并渲染。首屏与 15s 轮询都走这里——快照接口只查本地 SQLite,
   * 不扫描 GitHub,所以轮询成本约等于零。
   */
  const loadSnapshots = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await fetchOverviewSnapshots();
      if (signal?.aborted) return;
      const slots: RepoSlot[] = [
        ...response.repositories.map((entry) => ({
          kind: "ready" as const,
          repository: entry.overview,
        })),
        ...response.missing_repo_ids.map((repoId) => ({
          kind: "missing" as const,
          repoId,
        })),
      ];
      setState({
        kind: "ready",
        repos: slots,
        scannedAt: response.scanned_at ?? "",
        syncStatus: response.sync_status,
        unreachable: response.unreachable_repositories ?? [],
      });
    } catch (error: unknown) {
      if (signal?.aborted) return;
      setState((prev) =>
        // 已有数据时不因一次轮询失败把整页打成错误态。
        prev.kind === "ready"
          ? prev
          : {
              kind: "error",
              message:
                error instanceof Error ? error.message : "无法加载监控快照。",
            },
      );
    }
  }, []);

  /** 扫描落库后同时重读仓库快照与任务摘要，确保刷新结束时任务状态也已更新。 */
  const reloadMonitoringViews = useCallback(async (signal?: AbortSignal, refreshEvidence = true) => {
    await Promise.all([loadSnapshots(signal), loadRuntimeSummary(signal, refreshEvidence)]);
  }, [loadSnapshots, loadRuntimeSummary]);

  /** 首屏进入后自动选中第一个 issue，避免右侧详情空着。 */
  useEffect(() => {
    if (selectedIssueNumber !== null) return;
    if (state.kind !== "ready") return;
    for (const slot of state.repos) {
      if (slot.kind !== "ready") continue;
      const firstIssue = slot.repository.issues.find(Boolean);
      if (firstIssue) {
        setSelectedIssueNumber(firstIssue.number);
        setSelectedIssue(firstIssue);
        setSelectedRepoId(slot.repository.repo_id);
        break;
      }
    }
  }, [state, selectedIssueNumber]);

  const loadCompletionStats = useCallback(async (signal?: AbortSignal) => {
    try {
      const stats = await fetchCompletionStats();
      if (signal?.aborted) return;
      setCompletionStats(stats);
    } catch {
      // 失败不影响监控主视图。
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let revision: string | undefined;
    let lastReadAt = 0;
    let pending = false;

    const poll = async () => {
      if (document.hidden || controller.signal.aborted || pending) return;
      pending = true;
      try {
        const nextRevision = await fetchMonitorIssueRevision(controller.signal).catch(
          () => undefined,
        );
        if (controller.signal.aborted) return;
        const periodicReadDue = Date.now() - lastReadAt >= POLL_INTERVAL_MS;
        if (periodicReadDue || nextRevision !== revision) {
          await reloadMonitoringViews(controller.signal, nextRevision === revision || revision === undefined);
          lastReadAt = Date.now();
          revision = nextRevision;
        }
      } finally {
        pending = false;
      }
    };

    void loadCompletionStats(controller.signal);
    void poll();
    const timer = window.setInterval(() => void poll(), ISSUE_REVISION_POLL_MS);
    document.addEventListener("visibilitychange", poll);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [loadCompletionStats, reloadMonitoringViews]);

  // 详情加载逻辑（点 issue 时拉一次）。
  useEffect(() => {
    if (selectedIssueNumber === null) {
      setSelectedIssue(null);
      return;
    }
    if (state.kind !== "ready") {
      return;
    }
    const cached = state.repos
      .filter((slot): slot is Extract<RepoSlot, { kind: "ready" }> => slot.kind === "ready")
      // 选中带仓库上下文，只在本仓库快照内找：跨仓库 Issue 编号会撞号，
      // 全局 flatMap 先命中别的仓库会把详情绑到错误的仓库上。
      .filter(
        (slot) =>
          selectedRepoId === null || getRepoIdFromSlot(slot) === selectedRepoId,
      )
      .flatMap((slot) => slot.repository.issues)
      .find((issue) => issue.number === selectedIssueNumber);
    if (cached) {
      setSelectedIssue(cached);
      setDetailError(null);
      // 快照已收录（例如刚通过标签面板打上 agent/ready）：升级回完整详情，
      // 丢掉旧的全量列表条目，避免轻量面板停在过期标签/未入队态。
      setSelectedEntry((prev) =>
        prev && prev.number === selectedIssueNumber ? null : prev,
      );
      return;
    }
    // 「全部」视图选中的未监控 Issue：监控详情端点解析不到，走轻量面板。
    if (selectedEntry && selectedEntry.number === selectedIssueNumber) {
      setSelectedIssue(null);
      setDetailError(null);
      return;
    }
    let cancelled = false;
    setDetailError(null);
    // 带仓库作用域查详情：Issue 编号跨仓库会撞号，不限定的话后端会返回「第一个带该
    // 编号的仓库」的快照，面板就可能显示另一个仓库的 PR / worktree / 异常，而标签与
    // 动作却发往点击的那个仓库。
    fetchIssueDetail(selectedIssueNumber, { repoId: selectedRepoId })
      .then((detail) => {
        if (cancelled) return;
        setSelectedIssue(detail);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setDetailError(
          error instanceof Error ? error.message : "无法加载 Issue 详情。",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [selectedIssueNumber, state, selectedEntry, selectedRepoId]);

  /** 远端同步：起后台 job 重扫并写回快照，期间保留旧数据供继续浏览。 */
  const handleRefreshAll = useCallback(async () => {
    if (refreshState.kind === "syncing") return;
    if (refreshAbortRef.current) refreshAbortRef.current.abort();
    const controller = new AbortController();
    refreshAbortRef.current = controller;
    const startedAt = Date.now();

    try {
      const handle = await fetchOverviewJobsByRepo();
      if (controller.signal.aborted) return;
      const repoIds = Object.keys(handle.jobs_by_repo);
      setRefreshState({
        kind: "syncing",
        jobId: repoIds.join(","),
        startedAt,
        scope: "all",
      });

      // 不清空 slot：刷新期间页面继续显示上一份快照，不阻塞浏览。
      const failures: string[] = [];
      await runWithLimit(repoIds, 3, async (repoId) => {
        if (controller.signal.aborted) return;
        const snapshot = await pollOverviewJob(
          handle.jobs_by_repo[repoId],
          { intervalMs: 5000, signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        if (snapshot.status !== "completed") {
          failures.push(`${repoId}: ${snapshot.error ?? "扫描失败"}`);
        }
      });
      if (controller.signal.aborted) return;

      // 刷新完成后重新读一次快照，让界面立即反映新数据。
      await reloadMonitoringViews(controller.signal);
      void loadCompletionStats(controller.signal);
      if (failures.length > 0) {
        toast.error(`部分仓库远端同步失败：${failures.join("；")}`);
      } else {
        const seconds = Math.round((Date.now() - startedAt) / 1000);
        toast.success(`监控数据已同步（${seconds}s）`);
      }
      setRefreshState({ kind: "idle" });
    } catch (error: unknown) {
      if (controller.signal.aborted) return;
      toast.error(describeConsoleRequestFailure(error, "远端同步"));
      setRefreshState({ kind: "idle" });
    }
  }, [refreshState, loadCompletionStats, reloadMonitoringViews]);

  useEffect(() => {
    return () => {
      refreshAbortRef.current?.abort();
    };
  }, []);

  /** 单仓库刷新:起独立 async job,完成后替换 slot。 */
  const handleRefreshRepo = useCallback(async (repoId: string) => {
    if (refreshAbortRef.current) {
      refreshAbortRef.current.abort();
    }
    const controller = new AbortController();
    refreshAbortRef.current = controller;
    const startedAt = Date.now();
    setRepoRefresh((prev) => ({
      ...prev,
      [repoId]: { kind: "loading", startedAt },
    }));
    try {
      // 单仓库也走 async job：后端扫描并写回快照，前端保留旧卡片不闪空。
      const handle = await fetchOverviewJobsByRepo();
      if (controller.signal.aborted) return;
      const jobId = handle.jobs_by_repo[repoId];
      if (!jobId) {
        throw new Error(`${repoId} 不在当前启用仓库列表中`);
      }
      const snapshot = await pollOverviewJob(jobId, {
        intervalMs: 5000,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      if (snapshot.status !== "completed") {
        throw new Error(snapshot.error ?? `${repoId} 失败`);
      }
      // 重新读快照：写入由后端完成，界面只负责呈现最新落库结果。
      await reloadMonitoringViews(controller.signal);
      if (controller.signal.aborted) return;
      const seconds = Math.round((Date.now() - startedAt) / 1000);
      setRepoRefresh((prev) => ({
        ...prev,
        [repoId]: { kind: "ready" },
      }));
      toast.success(`${repoId} 已同步（${seconds}s）`);
      window.setTimeout(() => {
        setRepoRefresh((prev) => {
          const next = { ...prev };
          delete next[repoId];
          return next;
        });
      }, 1500);
    } catch (error: unknown) {
      if (controller.signal.aborted) return;
      const message = describeConsoleRequestFailure(error, `${repoId} 同步`);
      setRepoRefresh((prev) => ({
        ...prev,
        [repoId]: { kind: "error", message },
      }));
      toast.error(message);
    }
  }, [reloadMonitoringViews]);

  /** 切换仓库 Issue 范围；首次切到「全部」时实时拉取 GitHub 全量列表。 */
  const handleScopeChange = useCallback(
    async (repoId: string, scope: IssueScope) => {
      setRepoScope((prev) => ({ ...prev, [repoId]: scope }));
      if (scope !== "all" || allIssuesByRepo[repoId]) return;
      try {
        const entries = await fetchAllRepositoryIssues(repoId);
        setAllIssuesByRepo((prev) => ({ ...prev, [repoId]: entries }));
      } catch (error: unknown) {
        // 拉取失败退回「监控中」并提示，避免「全部」页签停在空列表说谎。
        setRepoScope((prev) => ({ ...prev, [repoId]: "monitoring" }));
        toast.error(describeConsoleRequestFailure(error, "加载全量 Issue"));
      }
    },
    [allIssuesByRepo],
  );

  /** 「全部」列表行点击：监控收录的走原快照面板，未收录的走轻量面板。 */
  const handleSelectConsoleIssue = useCallback(
    (repoId: string, entry: ConsoleIssueEntry) => {
      setSelectedRepoId(repoId);
      setSelectedIssueNumber(entry.number);
      const hasSnapshot =
        state.kind === "ready" &&
        state.repos.some(
          (slot) =>
            slot.kind === "ready" &&
            slot.repository.repo_id === repoId &&
            slot.repository.issues.some((issue) => issue.number === entry.number),
        );
      setSelectedEntry(hasSnapshot ? null : entry);
    },
    [state],
  );

  // 「全部」缓存的引用镜像：供稳定回调读取最新缓存而不引入重渲染依赖。
  const allIssuesByRepoRef = useRef(allIssuesByRepo);
  allIssuesByRepoRef.current = allIssuesByRepo;

  /**
   * 标签面板的 fresh read 汇报（FR-5 一致性）：把最新标签写回轻量详情条目与
   * 「全部」缓存行；写入操作（source=write）后再静默重取该仓库全量列表，
   * 让 monitored 标注也由后端 fresh read 校准（前端不重演监控口径）。
   */
  const handleIssueLabelsChanged = useCallback(
    (info: IssueLabelsChangedInfo) => {
      setSelectedEntry((prev) =>
        prev && prev.number === info.issueNumber
          ? { ...prev, labels: info.labels }
          : prev,
      );
      setAllIssuesByRepo((prev) => {
        const cached = prev[info.repoId];
        if (!cached) return prev;
        return {
          ...prev,
          [info.repoId]: cached.map((entry) =>
            entry.number === info.issueNumber
              ? { ...entry, labels: info.labels }
              : entry,
          ),
        };
      });
      if (info.source !== "write") return;
      if (!allIssuesByRepoRef.current[info.repoId]) return;
      void fetchAllRepositoryIssues(info.repoId)
        .then((entries) => {
          setAllIssuesByRepo((prev) =>
            prev[info.repoId] ? { ...prev, [info.repoId]: entries } : prev,
          );
        })
        .catch(() => {
          // 校准失败不打断操作：缓存行已按写回结果补丁，下一次切换会重新拉取。
        });
    },
    [],
  );

  /** 仓库级一次性动作（FR-1）：起非驻留托管进程，进度与停止去进程页。 */
  const handleRepoAction = useCallback(
    async (repoId: string, action: "run_once" | "review_once") => {
      const verb = action === "run_once" ? "跑一轮" : "复核一轮";
      const confirmed = await confirmAction(
        `确认对 ${repoId}「${verb}」？将启动一个一次性托管进程。`,
      );
      if (!confirmed) return;
      setRepoActionPending(`${repoId}:${action}`);
      try {
        const result = await executeRepositoryAction(repoId, action);
        toast.success(`${verb}已启动：${result.detail}（可在进程页查看与停止）`);
      } catch (error: unknown) {
        toast.error(error instanceof Error ? error.message : `${verb}失败。`);
      } finally {
        setRepoActionPending(null);
      }
    },
    [],
  );

  const readySlots = useMemo(() => {
    if (state.kind !== "ready") return [] as Extract<RepoSlot, { kind: "ready" }>[];
    return state.repos.filter(
      (slot): slot is Extract<RepoSlot, { kind: "ready" }> =>
        slot.kind === "ready",
    );
  }, [state]);

  const totalIssues = useMemo(() => {
    return readySlots.reduce((acc, slot) => acc + slot.repository.issues.length, 0);
  }, [readySlots]);

  const totalAnomalies = useMemo(() => {
    return readySlots.reduce((acc, slot) => acc + slot.repository.anomaly_count, 0);
  }, [readySlots]);

  const selectedIssueRepoId = useMemo(() => {
    if (selectedRepoId) return selectedRepoId;
    if (state.kind !== "ready" || selectedIssueNumber === null) {
      return null;
    }
    for (const slot of readySlots) {
      if (slot.repository.issues.some((issue) => issue.number === selectedIssueNumber)) {
        return slot.repository.repo_id;
      }
    }
    return readySlots[0]?.repository.repo_id ?? null;
  }, [selectedRepoId, state, selectedIssueNumber, readySlots]);

  /** 接管确认后重扫所属仓库，让列表和 Issue 详情同步显示 agent/review。 */
  const handleTakeoverSettled = useCallback(async () => {
    if (selectedIssueRepoId) {
      await handleRefreshRepo(selectedIssueRepoId);
    } else {
      await loadSnapshots();
    }
    setIssueLabelRefreshVersion((version) => version + 1);
  }, [handleRefreshRepo, loadSnapshots, selectedIssueRepoId]);

  const statsByRepoId = useMemo(() => {
    const lookup: Record<string, RepositoryCompletionStats> = {};
    for (const entry of completionStats) {
      lookup[entry.repo_id] = entry;
    }
    return lookup;
  }, [completionStats]);

  async function handleIssueAction(
    action: "retry_failed" | "blocked_continue" | "recover_failed_publish",
  ) {
    if (!selectedIssue || !selectedIssueRepoId) return;
    const verb =
      action === "retry_failed"
        ? "重试"
        : action === "blocked_continue"
          ? "继续"
          : "恢复发布";
    const confirmed = await confirmAction(
      `确认对 Issue #${selectedIssue.number} 执行「${verb}」？`,
    );
    if (!confirmed) return;
    setActionPending(true);
    try {
      const result = await executeIssueAction(
        selectedIssueRepoId,
        selectedIssue.number,
        action,
      );
      toast.success(result.detail);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `${verb}失败。`);
    } finally {
      setActionPending(false);
    }
  }

  async function handleRuntimeRetryWithExecutor(
    task: RuntimeTaskEntry,
    lifecycleStage: string,
    executor: string,
  ) {
    const confirmed = await confirmAction(
      `确认对 ${task.repo_display_name ?? task.repo_id}#${task.issue_number} 在 ${lifecycleStage} 阶段切换到 ${executor} 并续跑？`,
    );
    if (!confirmed) return;
    setActionPending(true);
    try {
      const result = await executeIssueAction(
        task.repo_id,
        task.issue_number,
        "retry_failed_with_executor",
        { lifecycleStage, executor },
      );
      toast.success(result.detail);
      setExecutorSwitchQueued({
        taskKey: task.task_key,
        stage: lifecycleStage,
        executor,
      });
      await loadRuntimeSummary();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "切换执行器续跑失败。");
    } finally {
      setActionPending(false);
    }
  }

  const isRefreshingAll =
    refreshState.kind === "syncing" && refreshState.scope === "all";
  const refreshStartedAt =
    refreshState.kind === "syncing" && refreshState.scope === "all"
      ? refreshState.startedAt
      : null;
  // 下一次后台自动同步：上次同步时间 + 设置里的间隔。关闭自动同步或还没有
  // 可用快照时不给倒计时，避免显示一个不会发生的刷新。
  const nextAutoSyncAt =
    syncEnabled &&
    syncIntervalMinutes !== null &&
    state.kind === "ready" &&
    state.scannedAt
      ? new Date(state.scannedAt).getTime() + syncIntervalMinutes * 60_000
      : null;

  return (
    <ConsolePage>
      <ConsolePageHeader title="Agent Runner 管理终端" description="默认按任务值守看板列出各仓库 Issue 的真实生命周期（支持按 Loop 定时任务区分筛选）；切到「仓库监控」看队列与异常，切到「定时任务」集中查看和启停已注册的 kc loop。" />
      <ConsoleToolbar aria-label="看板视图与同步操作">
          <div
            className="flex items-center gap-1 rounded-md border border-slate-200 p-0.5 dark:border-slate-700"
            role="group"
            aria-label="看板视图切换"
          >
            <Button
              size="sm"
              variant={view === "runtime" ? "default" : "ghost"}
              className="h-7 px-2 text-xs"
              data-testid="dashboard-view-runtime"
              onClick={() => setView("runtime")}
            >
              值守看板
            </Button>
            <Button
              size="sm"
              variant={view === "monitor" ? "default" : "ghost"}
              className="h-7 px-2 text-xs"
              data-testid="dashboard-view-monitor"
              onClick={() => setView("monitor")}
            >
              仓库监控
            </Button>
            <Button
              size="sm"
              variant={view === "loops" ? "default" : "ghost"}
              className="h-7 px-2 text-xs"
              data-testid="dashboard-view-loops"
              onClick={() => setView("loops")}
            >
              定时任务
            </Button>
          </div>
          <span
            className="font-mono text-xs text-slate-500"
            data-testid="dashboard-last-sync"
          >
            {state.kind === "ready" && state.scannedAt
              ? `上次同步 ${formatLocalDateTime(state.scannedAt)}`
              : "尚未同步"}
            {syncIntervalMinutes === null
              ? ""
              : ` · 看板同步：每 ${syncIntervalMinutes} 分钟`}
          </span>
          <DashboardSyncControl
            nextRefreshAt={nextAutoSyncAt}
            refreshStartedAt={refreshStartedAt}
            settingsOpen={settingsOpen}
            onRefresh={() => void handleRefreshAll()}
            onToggleSettings={() => setSettingsOpen((open) => !open)}
          />
      </ConsoleToolbar>

      {settingsOpen ? (
        <MonitorSettingsPanel
          onClose={() => setSettingsOpen(false)}
          onSaved={(saved) => {
            setSyncIntervalMinutes(
              Math.round(saved.sync_interval_seconds / 60),
            );
            setSyncEnabled(saved.sync_enabled);
          }}
        />
      ) : null}

      <RunnerStatusBar />

      {view === "runtime" ? (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={companionPending}
              data-testid="dashboard-open-companion"
              onClick={() => void handleOpenCompanion()}
            >
              {companionPending
                ? "开启中…"
                : companionState?.window_exists
                  ? "聚焦独立窗口"
                  : "开启独立窗口"}
            </Button>
            <span className="text-xs text-slate-500" data-testid="dashboard-menubar-hint">
              macOS 菜单栏 / Windows 托盘模式请先启动 KedaCode，再点击对应图标。
            </span>
            {companionState ? (
              <span
                className="text-xs text-slate-500"
                data-testid="dashboard-companion-hint"
              >
                {companionState.hint}
              </span>
            ) : null}
            {companionState?.companion_url ? (
              <a
                className="font-mono text-[11px] text-slate-400 underline"
                href={companionState.companion_url}
                target="_blank"
                rel="noreferrer"
                data-testid="dashboard-companion-url"
              >
                {companionState.companion_url}
              </a>
            ) : null}
            {companionError ? (
              <span
                className="text-xs text-red-700 dark:text-red-300"
                data-testid="dashboard-companion-error"
              >
                {companionError}
              </span>
            ) : null}
          </div>

          {runtimeError ? (
            <RuntimeRequestErrorNotice
              error={runtimeError}
              generatedAt={runtimeSummary?.generated_at ?? null}
              retryPending={runtimeRetryPending}
              onRetry={handleRetryRuntimeSummary}
            />
          ) : null}

          {runtimeSummary ? (
            <>
            <RuntimeTaskList
              tasks={runtimeSummary.tasks}
              selectedKey={selectedTask?.task_key ?? null}
              onSelect={setSelectedTask}
              unavailableSources={runtimeSummary.unavailable_sources}
              syncStatus={runtimeSummary.sync_status}
              missingRepoIds={runtimeSummary.missing_repo_ids}
              truncated={runtimeSummary.truncated}
            />

            {/* 详情按需从右侧抽屉打开：长列表不再为它预留空白栏。 */}
            <Sheet
              open={selectedTask !== null}
              onOpenChange={(open) => {
                if (!open) {
                  setSelectedTask(null);
                }
              }}
            >
              <SheetContent
                side="right"
                className="w-[min(760px,96vw)] p-0 sm:max-w-[760px]"
                data-testid="runtime-task-detail-sheet"
              >
                <SheetHeader className="sr-only">
                  <SheetTitle>任务详情</SheetTitle>
                  <SheetDescription>任务状态、阶段说明与实时输出</SheetDescription>
                </SheetHeader>
                {selectedTask ? (
                  <div className="min-h-0 flex-1 overflow-y-auto p-4">
                    <RuntimeTaskDetail
                      key={selectedTask.task_key}
                      task={selectedTask}
                      onRetryWithExecutor={(stage, executor) =>
                        void handleRuntimeRetryWithExecutor(selectedTask, stage, executor)
                      }
                      retryPending={actionPending}
                      executorSwitchQueued={
                        executorSwitchQueued?.taskKey === selectedTask.task_key
                          ? executorSwitchQueued
                          : null
                      }
                    />
                  </div>
                ) : null}
              </SheetContent>
            </Sheet>
            </>
          ) : runtimeError ? null : (
            <Skeleton className="h-40" />
          )}
        </div>
      ) : null}

      {view === "loops" ? (
        <ConsoleLoopsPanel onLoopFired={() => void loadRuntimeSummary()} />
      ) : null}

      {view === "monitor" && state.kind === "loading" ? <LoadingSkeleton /> : null}

      {view === "monitor" && state.kind === "error" ? (
        <Card>
          <CardContent className="pt-6">
            <p className="text-sm text-red-700 dark:text-red-300">
              加载监控数据失败：{state.message}
            </p>
          </CardContent>
        </Card>
      ) : null}

      {view === "monitor" &&
      state.kind === "ready" &&
      state.syncStatus === "pending_first_sync" ? (
        <Card data-testid="dashboard-empty-state">
          <CardContent className="flex flex-wrap items-center gap-3 py-6">
            <span className="text-sm text-slate-600 dark:text-slate-300">
              ⏳ 尚未同步 — 正在后台执行首次扫描，完成后自动显示数据
            </span>
            <Button
              size="sm"
              variant="outline"
              className="ml-auto"
              disabled={isRefreshingAll}
              onClick={() => void handleRefreshAll()}
            >
              立即远端同步
            </Button>
          </CardContent>
        </Card>
      ) : null}

      {state.kind === "ready" && state.unreachable.length > 0 ? (
        <Card
          className="border-amber-300 dark:border-amber-700"
          data-testid="dashboard-unreachable-warning"
        >
          <CardContent className="pt-4">
            <p className="mb-1 text-sm font-medium text-amber-800 dark:text-amber-200">
              {state.unreachable.length} 个已注册仓库无法访问（已从监控中跳过）：
            </p>
            <ul className="space-y-0.5 text-xs text-amber-700 dark:text-amber-300">
              {state.unreachable.map((entry) => (
                <li key={entry.repo_id}>
                  <code>{entry.repo_id}</code>：{entry.configured_path} — {entry.error}
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      {view === "monitor" && state.kind === "ready" ? (
        <>
          <SummaryStrip
            repositoryCount={state.repos.length}
            loadedCount={readySlots.length}
            issueCount={totalIssues}
            anomalyCount={totalAnomalies}
            scannedAt={state.scannedAt}
          />
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <div className="space-y-4">
              {state.repos.map((slot, i) => (
                <RepoCard
                  key={i}
                  slot={slot}
                  stats={statsByRepoId[getRepoIdFromSlot(slot)]}
                  selectedIssueNumber={selectedIssueNumber}
                  onSelectIssue={(repoId, issue) => {
                    setSelectedRepoId(repoId);
                    setSelectedEntry(null);
                    setSelectedIssueNumber(issue.number);
                  }}
                  onRefresh={(id) => void handleRefreshRepo(id)}
                  repoRefreshState={repoRefresh[getRepoIdFromSlot(slot)]}
                  issueScope={repoScope[getRepoIdFromSlot(slot)] ?? "monitoring"}
                  onScopeChange={(id, scope) => void handleScopeChange(id, scope)}
                  allIssues={allIssuesByRepo[getRepoIdFromSlot(slot)] ?? null}
                  onSelectConsoleIssue={handleSelectConsoleIssue}
                  onRepoAction={(id, action) => void handleRepoAction(id, action)}
                  repoActionPendingKey={repoActionPending}
                />
              ))}
            </div>
            <div className="min-h-[24rem]">
              {selectedIssue ? (
                <div className="space-y-2">
                  <IssueActionBar
                    issue={selectedIssue}
                    pending={actionPending}
                    onAction={(action) => void handleIssueAction(action)}
                  />
                  <IssueDetail
                    issue={selectedIssue}
                    repoId={selectedIssueRepoId ?? undefined}
                    labelRefreshVersion={issueLabelRefreshVersion}
                    onLabelsChanged={handleIssueLabelsChanged}
                    onTakeoverSettled={handleTakeoverSettled}
                  />
                </div>
              ) : selectedEntry ? (
                <ConsoleIssueDetail
                  repoId={selectedIssueRepoId ?? ""}
                  entry={selectedEntry}
                  onLabelsChanged={handleIssueLabelsChanged}
                />
              ) : (
                <Card>
                  <CardHeader>
                    <CardTitle className="text-sm">Issue 详情</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm text-slate-500">
                      点击左侧 Issue 行查看事件时间线和异常。
                    </p>
                  </CardContent>
                </Card>
              )}
              {detailError ? (
                <p className="mt-2 text-xs text-amber-700 dark:text-amber-300">
                  详情加载失败：{detailError}
                </p>
              ) : null}
            </div>
          </div>
        </>
      ) : null}
    </ConsolePage>
  );
}

/** 渲染单仓库远端同步按钮及其运行状态。 */
function RepoRefreshButton({
  repoId,
  state,
  onRefresh,
}: {
  repoId: string;
  state: RepoRefreshState | undefined;
  onRefresh: (repoId: string) => void;
}) {
  const kind = state?.kind ?? "idle";
  if (kind === "loading") {
    return (
      <Button
        size="sm"
        variant="ghost"
        disabled
        data-testid={`dashboard-refresh-repo-${repoId}`}
      >
        同步中…
      </Button>
    );
  }
  if (kind === "error") {
    return (
      <Button
        size="sm"
        variant="outline"
        onClick={() => onRefresh(repoId)}
        data-testid={`dashboard-refresh-repo-${repoId}`}
      >
        重试
      </Button>
    );
  }
  return (
    <Button
      size="sm"
      variant="ghost"
      onClick={() => onRefresh(repoId)}
      data-testid={`dashboard-refresh-repo-${repoId}`}
    >
      {kind === "ready" ? "✓ 已同步" : "远端同步"}
    </Button>
  );
}

function IssueActionBar({
  issue,
  pending,
  onAction,
}: {
  issue: IssueMonitoringSnapshot;
  pending: boolean;
  onAction: (
    action: "retry_failed" | "blocked_continue" | "recover_failed_publish",
  ) => void;
}) {
  const isFailed = issue.primary_label.includes("failed");
  const isBlocked = issue.primary_label.includes("blocked");
  if (!isFailed && !isBlocked) return null;
  return (
    <div className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 dark:border-amber-800 dark:bg-amber-950">
      <span className="text-xs text-amber-800 dark:text-amber-200">
        {isFailed
          ? "该 Issue 处于 failed 状态，可重试（label 翻转回 ready）或恢复发布。"
          : "该 Issue 处于 blocked 状态，可继续（启动 blocked-continue 进程）。"}
      </span>
      <Button
        size="sm"
        variant="outline"
        className="ml-auto"
        disabled={pending}
        data-testid="issue-retry-failed"
        onClick={() => onAction(isFailed ? "retry_failed" : "blocked_continue")}
      >
        {pending ? "执行中…" : isFailed ? "重试" : "继续"}
      </Button>
      {isFailed ? (
        <Button
          size="sm"
          variant="outline"
          disabled={pending}
          data-testid="issue-recover-publish"
          onClick={() => onAction("recover_failed_publish")}
        >
          {pending ? "执行中…" : "恢复发布"}
        </Button>
      ) : null}
    </div>
  );
}

function CompletionSummaryStrip({
  stats,
}: {
  stats: RepositoryCompletionStats | undefined;
}) {
  if (!stats || stats.total_tracked === 0) return null;
  const percent =
    stats.completion_rate !== null
      ? `${Math.round(stats.completion_rate * 100)}%`
      : "—";
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
      <span className="font-medium text-slate-700 dark:text-slate-300">
        完成率 {percent}
      </span>
      <span>✓ {stats.completed}</span>
      <span className="text-red-600 dark:text-red-400">✗ {stats.failed}</span>
      <span className="text-amber-600 dark:text-amber-400">
        ⛔ {stats.blocked}
      </span>
      <span>进行中 {stats.open_in_pipeline}</span>
    </div>
  );
}

function RepoCard({
  slot,
  stats,
  selectedIssueNumber,
  onSelectIssue,
  onRefresh,
  repoRefreshState,
  issueScope,
  onScopeChange,
  allIssues,
  onSelectConsoleIssue,
  onRepoAction,
  repoActionPendingKey,
}: {
  slot: RepoSlot;
  stats: RepositoryCompletionStats | undefined;
  selectedIssueNumber: number | null;
  onSelectIssue: (repoId: string, issue: IssueMonitoringSnapshot) => void;
  onRefresh: (repoId: string) => void;
  repoRefreshState: RepoRefreshState | undefined;
  issueScope: IssueScope;
  onScopeChange: (repoId: string, scope: IssueScope) => void;
  allIssues: ConsoleIssueEntry[] | null;
  onSelectConsoleIssue: (repoId: string, entry: ConsoleIssueEntry) => void;
  onRepoAction: (repoId: string, action: "run_once" | "review_once") => void;
  repoActionPendingKey: string | null;
}) {
  const repoId = getRepoIdFromSlot(slot);
  // 同一仓库的「跑一轮 / 复核一轮」互斥：一次性进程启动期间禁止并发再发。
  const repoActionBusy = repoActionPendingKey?.startsWith(`${repoId}:`) ?? false;

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2 px-1">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className="font-mono text-xs text-slate-700 dark:text-slate-300"
            data-testid="dashboard-repo-header"
          >
            {repoId}
          </span>
          {slot.kind === "ready" ? (
            <CompletionSummaryStrip stats={stats} />
          ) : null}
        </div>
        <div className="flex items-center gap-1">
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2 text-xs"
            disabled={slot.kind !== "ready" || repoActionBusy}
            data-testid={`dashboard-run-once-${repoId}`}
            onClick={() => onRepoAction(repoId, "run_once")}
          >
            {repoActionPendingKey === `${repoId}:run_once` ? "启动中…" : "跑一轮"}
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="h-7 px-2 text-xs"
            disabled={slot.kind !== "ready" || repoActionBusy}
            data-testid={`dashboard-review-once-${repoId}`}
            onClick={() => onRepoAction(repoId, "review_once")}
          >
            {repoActionPendingKey === `${repoId}:review_once` ? "启动中…" : "复核一轮"}
          </Button>
          <RepoRefreshButton
            repoId={repoId}
            state={repoRefreshState}
            onRefresh={onRefresh}
          />
        </div>
      </div>
      {slot.kind === "ready" ? (
        <RepositoryOverview
          repository={slot.repository}
          onSelectIssue={(issue) => onSelectIssue(repoId, issue)}
          selectedIssueNumber={selectedIssueNumber}
          issueScope={issueScope}
          onScopeChange={(scope) => onScopeChange(repoId, scope)}
          allIssues={allIssues}
          onSelectConsoleIssue={(entry) => onSelectConsoleIssue(repoId, entry)}
        />
      ) : (
        <Card data-testid={`dashboard-repo-missing-${repoId}`}>
          <CardContent className="flex items-center gap-3 py-6">
            <Skeleton className="h-10 w-10 rounded-full" />
            <div className="flex-1 space-y-2">
              <Skeleton className="h-3 w-2/3" />
              <Skeleton className="h-3 w-1/2" />
            </div>
            <span className="text-xs text-slate-500">尚未同步，等待后台扫描…</span>
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function SummaryStrip({
  repositoryCount,
  loadedCount,
  issueCount,
  anomalyCount,
  scannedAt,
}: {
  repositoryCount: number;
  loadedCount: number;
  issueCount: number;
  anomalyCount: number;
  scannedAt: string;
}) {
  const allLoaded = loadedCount >= repositoryCount && repositoryCount > 0;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
      <Badge variant={allLoaded ? "ready" : "warning"}>
        仓库 {loadedCount}/{repositoryCount}
      </Badge>
      <Badge variant="default">活跃 Issue {issueCount}</Badge>
      <Badge
        variant={anomalyCount > 0 ? "warning" : "ready"}
        className="text-xs"
      >
        异常 {anomalyCount}
      </Badge>
      <span className="ml-auto font-mono text-[11px] text-slate-400">
        {scannedAt ? `scanned_at ${formatLocalDateTime(scannedAt)}` : "等待首批结果…"}
      </span>
    </div>
  );
}

function LoadingSkeleton() {
  const [elapsed, setElapsed] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => setElapsed((e) => e + 1), 1000);
    return () => clearInterval(timer);
  }, []);

  const remaining = Math.max(0, 15 - elapsed);
  const isStuck = elapsed > STUCK_THRESHOLD_SECONDS;

  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs text-slate-500">
          <span>正在扫描仓库状态，请稍候…</span>
          <span className="font-mono">
            {remaining > 0
              ? `预计还需 ${remaining} 秒`
              : isStuck
                ? "用时较长，可点击「立即远端同步」切换异步模式"
                : "即将完成，请稍候…"}
          </span>
        </div>
        <Skeleton className="h-64" />
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between text-xs text-slate-500">
          <span>加载 Issue 详情与事件时间线…</span>
          {isStuck ? (
            <span className="text-amber-600 dark:text-amber-400">
              首次加载 7 个仓库需要较长时间
            </span>
          ) : null}
        </div>
        <Skeleton className="h-64" />
      </div>
    </div>
  );
}
