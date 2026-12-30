"use client"

import { ConsolePage, ConsolePageHeader, ConsoleToolbar, consoleTabClassName } from "@/components/layout/console-page";
import { Suspense,useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import {IssueActionBar,RepoCard,MonitorList,LoadingSkeleton,getRepoIdFromSlot,type RepoSlot,type RepoRefreshState} from "@/components/dashboard/repository-monitor";
import {runWithLimit} from "@/lib/run-with-limit";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

import { Skeleton } from "@/components/ui/skeleton";
import { IssueDetail } from "@/components/agent-runner/issue-detail";
import { ConsoleIssueDetail } from "@/components/agent-runner/console-issue-detail";
import type { IssueLabelsChangedInfo } from "@/components/agent-runner/issue-label-editor";
import { MonitorSettingsPanel } from "@/components/agent-runner/monitor-settings-panel";
import { DashboardSyncControl } from "@/components/dashboard/dashboard-sync-control";
import type { IssueScope } from "@/components/agent-runner/repository-overview";
import { RunnerStatusBar } from "@/components/agent-runner/runner-status-bar";
import { ConsoleLoopsPanel } from "@/components/dashboard/console-loops-panel";
import { RuntimeTaskDetail } from "@/components/dashboard/runtime-task-detail";
import { TaskJump } from "@/components/dashboard/task-jump";
import { TaskWorkspace } from "@/components/dashboard/task-workspace";
import {
  RuntimeRequestErrorNotice, classifyConsoleRequestError, describeConsoleRequestFailure,
  type RuntimeBoardLoadError,
} from "@/components/dashboard/runtime-request-error";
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
  MonitorSettings,
  RepositoryCompletionStats,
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

/** 任务工作台与仓库监控共用本机状态和操作入口。 */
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
  const [runtimeError, setRuntimeError] = useState<(RuntimeBoardLoadError & { syncedTaskKey?: string }) | null>(null);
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

  const issuePane = useRef<HTMLDivElement>(null);
  const monitorStart = useRef<HTMLDivElement>(null);
  /** 单栏窗口选中后直接定位详情，避免在仓库列表下方寻找。 */
  function revealIssue() {
    if (window.matchMedia("(max-width: 1279px)").matches) {
      requestAnimationFrame(() => {
        issuePane.current?.focus({ preventScroll: true });
        issuePane.current?.scrollIntoView({ block: "start" });
      });
    }
  }

  const refreshAbortRef = useRef<AbortController | null>(null);
  const runtimeReadId = useRef(0);

  /**
   * 读运行看板摘要：只走已注册仓库的 Console 观测路径，不掺托管进程日志。
   *
   * 失败只影响这块面板，仓库监控视图继续可用。
   */
  const loadRuntimeSummary = useCallback(async (signal?: AbortSignal, refreshEvidence = true, syncedTaskKey?: string) => {
    // 轮询和多个单条同步共享摘要，迟到的旧响应不能覆盖新数据或错误。
    const readId = ++runtimeReadId.current;
    try {
      const summary = await fetchRuntimeTasks(refreshEvidence);
      if (signal?.aborted || readId !== runtimeReadId.current) return;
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
      return true;
    } catch (error: unknown) {
      if (signal?.aborted || readId !== runtimeReadId.current) return;
      setRuntimeError({ ...classifyConsoleRequestError(error), syncedTaskKey });
      return false;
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

  const [githubBudget, setGithubBudget] = useState<MonitorSettings["github_budget"]>();
  // 只读本机账本，刷新额度时不向 GitHub 发起探测。
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const refreshSettings = async () => {
      try {
        const loaded = await fetchMonitorSettings();
        if (stopped) return;
        setGithubBudget(loaded.github_budget);
        setSyncIntervalMinutes(Math.round(loaded.sync_interval_seconds / 60));
        setSyncEnabled(loaded.sync_enabled);
      } catch {
        if (!stopped) setGithubBudget(undefined);
      } finally {
        if (!stopped) timer = setTimeout(refreshSettings, 60_000);
      }
    };
    void refreshSettings();
    return () => { stopped = true; clearTimeout(timer); };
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

  useEffect(() => {
    const refresh = () => { void loadRuntimeSummary(); };
    window.addEventListener("kc:recovery-refresh", refresh);
    return () => window.removeEventListener("kc:recovery-refresh", refresh);
  }, [loadRuntimeSummary]);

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
    async (repoId: string, action: "run_once") => {
      const verb = "跑一轮";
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

  /** 确认后对选中的 Issue 发起恢复操作。 */
  async function handleIssueAction(
    action: "retry_failed" | "blocked_continue" | "recover_failed_publish",
    task?: RuntimeTaskEntry,
  ) {
    const repoId = task?.repo_id ?? selectedIssueRepoId;
    const number = task?.issue_number ?? selectedIssue?.number;
    if (!number || !repoId) return;
    const verb =
      action === "retry_failed"
        ? "重试"
        : action === "blocked_continue"
          ? "继续"
          : "恢复任务";
    const confirmed = await confirmAction(
      `确认对 ${repoId}#${number} 执行「${verb}」？` +
        (action === "recover_failed_publish" ? "将核对认领和进度，可能重新排队、推送提交或继续 PR 监督。" : ""),
    );
    if (!confirmed) return;
    setActionPending(true);
    try {
      const result = await executeIssueAction(
        repoId,
        number,
        action,
      );
      toast.success(result.detail);
      if (task) await loadRuntimeSummary(undefined, false, task.task_key);
      else await handleRefreshRepo(repoId);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `${verb}失败。`);
    } finally {
      setActionPending(false);
    }
  }

  /** 确认在指定阶段更换执行器并续跑。 */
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

  const desktopControls=(
          <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-2 text-muted-foreground">
            <Button
              size="sm"
              variant="ghost"
              className="text-xs"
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
            <span className="sr-only" data-testid="dashboard-menubar-hint">
              macOS 菜单栏 / Windows 托盘模式请先启动 KedaCode，再点击对应图标。
            </span>
            {companionState ? (
              <span
                className={companionState.status === "idle" ? "sr-only" : "text-xs text-muted-foreground"}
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

  );
  return (
    <ConsolePage className="runtime-console gap-2">
      <Suspense><TaskJump summary={runtimeSummary} choose={setSelectedTask} setView={setView}/></Suspense>
      <div className="board-heading flex flex-wrap items-start gap-x-3 gap-y-2">
        <ConsolePageHeader title="任务中心" />
        <RunnerStatusBar />
        {Object.entries(githubBudget ?? {}).map(([resource, budget]) => (
          <span key={resource} className={budget.reason ? "text-sm text-destructive" : "text-xs tabular-nums text-muted-foreground"}>
            GitHub {resource === "rest" ? "REST" : "GraphQL"}
            {budget.remaining != null && budget.limit != null && ` · 上次采样剩余 ${budget.remaining}/${budget.limit}`}
            {budget.reason === "reserve" && " · 为在途任务保留额度，暂停轮询"}
            {budget.reason === "exhausted" && " · 触发限流，暂停请求"}
            {budget.resume_at && ` · 预计 ${formatLocalDateTime(budget.resume_at)} 恢复`}
          </span>
        ))}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-3">
          <span
            className="text-xs tabular-nums text-muted-foreground"
            data-testid="dashboard-last-sync"
          >
            {state.kind === "ready" && state.scannedAt
              ? `上次同步 ${formatLocalDateTime(state.scannedAt)}`
              : "尚未同步"}
            {syncIntervalMinutes === null
              ? ""
              : ` · 每 ${syncIntervalMinutes} 分钟同步`}
          </span>
          <div className="ml-auto">
            <DashboardSyncControl
              nextRefreshAt={nextAutoSyncAt}
              refreshStartedAt={refreshStartedAt}
              settingsOpen={settingsOpen}
              onRefresh={() => void handleRefreshAll()}
              onToggleSettings={() => setSettingsOpen((open) => !open)}
            />
          </div>
        </div>
      </div>
      <ConsoleToolbar className="border-b border-border" aria-label="看板视图与同步操作">
          <div
            className="flex items-center gap-1"
            role="group"
            aria-label="看板视图切换"
          >
            <button
              type="button"
              className={consoleTabClassName(view === "runtime")}
              data-testid="dashboard-view-runtime"
              onClick={() => setView("runtime")}
            >
              值守看板
            </button>
            <button
              type="button"
              className={consoleTabClassName(view === "monitor")}
              data-testid="dashboard-view-monitor"
              onClick={() => setView("monitor")}
            >
              仓库监控
            </button>
            <button
              type="button"
              className={consoleTabClassName(view === "loops")}
              data-testid="dashboard-view-loops"
              onClick={() => setView("loops")}
            >
              定时任务
            </button>
          </div>
          {view === "runtime" && desktopControls}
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


      {view === "runtime" ? (
        <div className="space-y-3">
          {runtimeError ? (
            <RuntimeRequestErrorNotice
              error={runtimeError}
              generatedAt={runtimeSummary?.generated_at ?? null}
              retryPending={runtimeRetryPending}
              onRetry={handleRetryRuntimeSummary}
            />
          ) : null}

          {runtimeSummary ? (
            <TaskWorkspace
              summary={runtimeSummary}
              selected={selectedTask}
              choose={setSelectedTask}
              summaryFailureKey={runtimeError?.syncedTaskKey}
              onIssueSynced={(key) => loadRuntimeSummary(undefined, false, key)}
            >
              {selectedTask && (
                    <RuntimeTaskDetail
                      key={selectedTask.task_key}
                      task={selectedTask}
                      onRecover={() => void handleIssueAction("recover_failed_publish", selectedTask)}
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
              )}
            </TaskWorkspace>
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
          <div ref={monitorStart} tabIndex={-1} className="flex flex-wrap items-center gap-x-5 gap-y-1 py-2 text-xs text-muted-foreground tabular-nums">
            <span>已同步仓库 <strong className="text-foreground">{readySlots.length} / {state.repos.length}</strong></span>
            <span>活跃 Issue <strong className="text-foreground">{totalIssues}</strong></span>
            <span>异常 <strong className={totalAnomalies ? "text-amber-700 dark:text-amber-400" : "text-foreground"}>{totalAnomalies}</strong></span>
          </div>
          <MonitorList
            slots={state.repos}
            selectedRepoId={selectedIssueRepoId}
            renderRepo={(slot) => {
              const id = getRepoIdFromSlot(slot);
              return (
                <RepoCard
                  key={id}
                  slot={slot}
                  stats={statsByRepoId[id]}
                  selectedIssueNumber={selectedIssueRepoId === id ? selectedIssueNumber : null}
                  onSelectIssue={(repoId, issue) => {
                    setSelectedRepoId(repoId);
                    setSelectedEntry(null);
                    setSelectedIssueNumber(issue.number);
                    revealIssue();
                  }}
                  onRefresh={(id) => void handleRefreshRepo(id)}
                  repoRefreshState={repoRefresh[id]}
                  issueScope={repoScope[id] ?? "monitoring"}
                  onScopeChange={(id, scope) => void handleScopeChange(id, scope)}
                  allIssues={allIssuesByRepo[id] ?? null}
                  onSelectConsoleIssue={(id, entry) => { handleSelectConsoleIssue(id, entry); revealIssue(); }}
                  onRepoAction={(id, action) => void handleRepoAction(id, action)}
                  repoActionPendingKey={repoActionPending}
                />
              );
            }}
          >
            <div ref={issuePane} tabIndex={-1} className="min-w-0 scroll-mt-3 xl:sticky xl:top-4 xl:max-h-[calc(100dvh-2rem)] xl:self-start xl:overflow-auto">
              <div className="mb-2 flex items-center gap-2 text-xs text-muted-foreground">
                <Button className="xl:hidden" size="sm" variant="ghost" onClick={() => { monitorStart.current?.focus(); monitorStart.current?.scrollIntoView({block:"start"}); }}>↑ 返回仓库列表</Button>
                {selectedIssueRepoId && selectedIssueNumber && <span className="truncate">{selectedIssueRepoId} #{selectedIssueNumber}</span>}
              </div>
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
                      点击 Issue 标题查看事件时间线和异常。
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
          </MonitorList>
        </>
      ) : null}
    </ConsolePage>
  );
}
