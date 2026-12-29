// Agent Runner Operations Console API wrapper.
//
// This module is the only place the console pages talk to
// `/api/v1/agent-runner/console/*` and `/api/v1/agent-runner/repositories*`.
// All write operations map to backend whitelisted actions; the frontend
// never sends raw shell commands.

import { del, get, patch, post, put, ApiRequestError } from "./client";
import type {
  AuditEntry,
  AgentPerformanceStats,
  BatchAddRepositoriesResult,
  ConsoleActionResult,
  ConsoleContext,
  ConsoleCreatedIssue,
  ConsoleIssueEntry,
  ConsoleLoopDetail,
  ConsoleLoopEntry,
  ConsoleLoopMemory,
  ConsoleLoopRunResult,
  DailyRunTrendEntry,
  DesktopCompanionState,
  DirectoryBrowseResult,
  DiscoveredRepositoryEntry,
  EvaluationJudgePreview,
  EvaluationPresetOptions,
  EvaluationPresetSnapshot,
  EvaluationRun,
  EvaluationRunDetail,
  EvaluationSuiteEntry,
  IssueCostStats,
  IssueLabelSnapshot,
  IssueLogChunk,
  LaunchOptionsView,
  MonitorSettings,
  ModelPricingSettings,
  ModelTokenPricing,
  PrdLifecycleStats,
  ProcessLogChunk,
  RegistryRepositoryEntry,
  RepositoryCompletionStats,
  RunnerProcessKind,
  RunnerProcessRecord,
  RuntimeTaskSummary,
  RunAttemptDetailEntry,
  RunInvocationDetailEntry,
  RunRecordEntry,
} from "./types";

const BASE_PATH = "/v1/agent-runner";

// ── 托管进程 ────────────────────────────────────────────────────────────────

/** 读取 Console 托管进程列表。 */
export async function fetchProcesses(): Promise<RunnerProcessRecord[]> {
  const response = await get<{ processes: RunnerProcessRecord[] }>(
    `${BASE_PATH}/console/processes`,
  );
  return response.processes;
}

/** 按指定仓库和启动参数创建托管进程。 */
export async function startProcess(params: {
  repo_id: string;
  kind: RunnerProcessKind;
}): Promise<RunnerProcessRecord> {
  return post<RunnerProcessRecord>(`${BASE_PATH}/console/processes`, params);
}

/** 请求停止指定托管进程。 */
export async function stopProcess(
  processId: string,
): Promise<RunnerProcessRecord> {
  return post<RunnerProcessRecord>(
    `${BASE_PATH}/console/processes/${processId}/stop`,
  );
}

/** 读取指定进程的日志片段。 */
export async function fetchProcessLog(
  processId: string,
  offset: number,
): Promise<ProcessLogChunk> {
  return get<ProcessLogChunk>(
    `${BASE_PATH}/console/processes/${processId}/logs?offset=${offset}`,
  );
}

// ── Issue 实时输出 ──────────────────────────────────────────────────────────

/**
 * 按仓库 + Issue 号续读该 Issue 的 Agent 可见输出。
 *
 * 与托管进程日志端点刻意分开：Issue 日志不属于托管进程 registry，读取范围
 * 被限制在该注册仓库的固定日志子树内，不接受客户端传入的文件路径。
 *
 * @param params.repoId - 已注册仓库 ID。
 * @param params.issueNumber - Issue 编号（正整数）。
 * @param params.offset - 字节偏移；``0`` 表示从头读。
 * @param params.attemptId - 显式指定的尝试；省略表示读最新尝试。
 * @param params.tail - 为真时忽略 ``offset``，返回末尾窗口并对齐
 *   ``next_offset`` 到文件末尾（用于「先尾部后增量」的首次拉取）。
 * @returns 带尝试标识与续读偏移的日志块。
 */
export async function fetchIssueLog(params: {
  repoId: string;
  issueNumber: number;
  offset?: number;
  attemptId?: string | null;
  tail?: boolean;
}): Promise<IssueLogChunk> {
  const searchParams = new URLSearchParams();
  if (params.offset !== undefined) {
    searchParams.set("offset", String(params.offset));
  }
  if (params.attemptId) {
    searchParams.set("attempt_id", params.attemptId);
  }
  if (params.tail) {
    searchParams.set("tail", "true");
  }
  const query = searchParams.toString();
  return get<IssueLogChunk>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(params.repoId)}` +
      `/issues/${params.issueNumber}/logs${query ? `?${query}` : ""}`,
  );
}

// ── 白名单动作 ──────────────────────────────────────────────────────────────

/** 发起仓库级操作并返回处理结果。 */
export async function executeRepositoryAction(
  repoId: string,
  action: "run_once",
): Promise<ConsoleActionResult> {
  return post<ConsoleActionResult>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/actions`,
    { action },
  );
}

/** 发起单个 Issue 的操作并返回处理结果。 */
export async function executeIssueAction(
  repoId: string,
  issueNumber: number,
  action:
    | "retry_failed"
    | "retry_failed_with_executor"
    | "blocked_continue"
    | "recover_failed_publish",
  retry?: { lifecycleStage: string; executor: string },
): Promise<ConsoleActionResult> {
  return post<ConsoleActionResult>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/issues/${issueNumber}/actions`,
    {
      action,
      lifecycle_stage: retry?.lifecycleStage,
      executor: retry?.executor,
    },
  );
}

/** 一次接管请求的分类结果，界面据此呈递处理中 / 已交班 / 冲突 / 失败。 */
export type VerifierTakeoverAttempt =
  | { kind: "requested"; outcome: string }
  | { kind: "handed_over"; outcome: string }
  | { kind: "conflict"; outcome: string; message: string }
  | { kind: "failed"; message: string };

/**
 * 按当前 run id 与 HEAD SHA 精确请求接管该 Issue 正在运行的独立 verifier。
 *
 * 请求只登记取消意图：后端 CAS 成功后返回 202（进程尚未确认停止），
 * 已交班返回 200，运行身份或 HEAD 不符返回 409。payload 原样携带 UI 从详情
 * 读到的 run_id / head_sha，绝不自行构造。
 *
 * @param repoId - 目标仓库 id。
 * @param issueNumber - 目标 Issue 编号。
 * @param binding - 当前 verifier 的 run id 与 PR HEAD SHA。
 * @returns 分类后的接管结果。
 */
export async function takeOverVerifier(
  repoId: string,
  issueNumber: number,
  binding: { runId: string; headSha: string },
): Promise<VerifierTakeoverAttempt> {
  try {
    const result = await post<ConsoleActionResult>(
      `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/issues/${issueNumber}/actions`,
      {
        action: "take_over_verifier",
        run_id: binding.runId,
        head_sha: binding.headSha,
      },
    );
    const outcome = result.takeover_outcome ?? "";
    if (result.takeover_http_status === 200) {
      return { kind: "handed_over", outcome };
    }
    return { kind: "requested", outcome };
  } catch (error) {
    if (error instanceof ApiRequestError) {
      const message = error.message ?? "";
      // 409 仍然带回完整的 ConsoleActionResult 正文：从结构化字段读分类，
      // 不去解析人读的审计 detail 文案（措辞变了界面就静默降级）。
      const rejected = error.payload as ConsoleActionResult | undefined;
      const outcome = rejected?.takeover_outcome ?? "";
      if (error.status === 409) {
        return { kind: "conflict", outcome, message };
      }
      return { kind: "failed", message };
    }
    return { kind: "failed", message: String(error) };
  }
}

// ── Issue 全量视图 / 标签编辑 / 一句话建 Issue ──────────────────────────────

/**
 * 列举仓库 Issue（默认不过滤标签），每条标注是否已被监控收录。
 *
 * @param repoId - 已注册且启用的仓库 ID。
 * @param params.state - `open` / `closed` / `all`，默认 `open`。
 * @param params.label - 可选标签过滤；省略即返回全部。
 * @param params.limit - 返回条数上限（后端收敛到 1–500）。
 * @returns 全量 Issue 行列表。
 */
export async function fetchAllRepositoryIssues(
  repoId: string,
  params: { state?: string; label?: string; limit?: number } = {},
): Promise<ConsoleIssueEntry[]> {
  const searchParams = new URLSearchParams();
  if (params.state) {
    searchParams.set("state", params.state);
  }
  if (params.label) {
    searchParams.set("label", params.label);
  }
  if (params.limit !== undefined) {
    searchParams.set("limit", String(params.limit));
  }
  const query = searchParams.toString();
  const response = await get<{ issues: ConsoleIssueEntry[] }>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/issues${query ? `?${query}` : ""}`,
  );
  return response.issues;
}

/**
 * 读取 Issue 当前标签与允许通过网页增删的标准标签集合。
 *
 * @param repoId - 仓库 ID。
 * @param issueNumber - Issue 编号。
 * @returns 标签快照（`allowed_labels` 即 `kc labels sync` 同源集合）。
 */
export async function fetchIssueLabels(
  repoId: string,
  issueNumber: number,
): Promise<IssueLabelSnapshot> {
  return get<IssueLabelSnapshot>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/issues/${issueNumber}/labels`,
  );
}

/**
 * 在已同步标准标签集内增删标签；写回后响应为 GitHub fresh read 结果。
 *
 * @param repoId - 仓库 ID。
 * @param issueNumber - Issue 编号。
 * @param payload.add - 要添加的标签名（集合外将被后端拒绝）。
 * @param payload.remove - 要移除的标签名（集合外同样被拒绝）。
 * @returns 写入后的最新标签快照。
 */
export async function updateIssueLabels(
  repoId: string,
  issueNumber: number,
  payload: {
    add: string[];
    remove: string[];
    expected_workflow_labels?: string[];
  },
): Promise<IssueLabelSnapshot> {
  return put<IssueLabelSnapshot>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/issues/${issueNumber}/labels`,
    payload,
  );
}

/**
 * 用一句话需求创建 GitHub Issue（等价 CLI `kc issue create --from-prompt`）。
 *
 * @param repoId - 目标仓库 ID。
 * @param payload.prompt_text - 需求原文。
 * @param payload.issue_type - Issue 类型（如 `feature` / `bug`），默认 `feature`。
 * @returns 新 Issue 的编号与地址；建完停在未入队态。
 */
export async function createIssueFromPrompt(
  repoId: string,
  payload: { prompt_text: string; issue_type?: string; workflow_id?: string | null },
): Promise<ConsoleCreatedIssue> {
  return post<ConsoleCreatedIssue>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/issues`,
    payload,
  );
}

/**
 * 读取启动高级选项的候选清单（agent 名单与已定义模型预设名）。
 *
 * @param repoId - 仓库 ID。
 * @returns 选项 sheet 的下拉数据。
 */
export async function fetchLaunchOptions(
  repoId: string,
): Promise<LaunchOptionsView> {
  return get<LaunchOptionsView>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/launch-options`,
  );
}

// ── 统计 / 历史 / 审计 ──────────────────────────────────────────────────────

/** 查询任务完成统计。 */
export async function fetchCompletionStats(): Promise<
  RepositoryCompletionStats[]
> {
  const response = await get<{ repositories: RepositoryCompletionStats[] }>(
    `${BASE_PATH}/console/stats/overview`,
  );
  return response.repositories;
}

/**
 * 读取 GitHub 当前 Issue 状态及指定 UTC 日期区间内的本机执行费用账本。
 *
 * @param params.repoId - 仓库标识；省略表示全部仓库。
 * @param params.startDate - UTC 日期区间起点（包含）。
 * @param params.endDate - UTC 日期区间终点（包含）。
 * @param params.includeGitHub - 设为 false 时只读取本机账本。
 * @returns 当前状态与期间执行记录按仓库和 Issue 合并后的统计。
 */
export async function fetchIssueCostStats(params: {
  repoId?: string;
  includeGitHub?: boolean;
  startDate: string;
  endDate: string;
}): Promise<IssueCostStats> {
  const searchParams = new URLSearchParams({
    start_date: params.startDate,
    end_date: params.endDate,
  });
  if (params.repoId) {
    searchParams.set("repo_id", params.repoId);
  }
  if (params.includeGitHub === false) {
    searchParams.set("include_github", "false");
  }
  return get<IssueCostStats>(
    `${BASE_PATH}/console/stats/issues?${searchParams.toString()}`,
  );
}

/** 读取指定范围内的运行历史趋势。 */
export async function fetchRunHistoryTrend(params: {
  repoId?: string;
  days?: number;
}): Promise<DailyRunTrendEntry[]> {
  const searchParams = new URLSearchParams();
  if (params.repoId) {
    searchParams.set("repo_id", params.repoId);
  }
  searchParams.set("days", String(params.days ?? 30));
  const response = await get<{ trend: DailyRunTrendEntry[] }>(
    `${BASE_PATH}/console/stats/history?${searchParams.toString()}`,
  );
  return response.trend;
}

/** 为统计读接口组装共享仓库筛选及日期窗口查询参数。 */
function buildStatsSearchParams(params: {
  repoId?: string;
  days?: number;
  startDate?: string;
  endDate?: string;
}): URLSearchParams {
  const searchParams = new URLSearchParams();
  if (params.repoId) {
    searchParams.set("repo_id", params.repoId);
  }
  if (params.startDate && params.endDate) {
    searchParams.set("start_date", params.startDate);
    searchParams.set("end_date", params.endDate);
  } else {
    searchParams.set("days", String(params.days ?? 30));
  }
  return searchParams;
}

/**
 * 读取按 Agent / preset attempt 和最终任务结果汇总的执行表现。
 *
 * @param params.repoId - 仓库标识；省略表示全部仓库。
 * @param params.days - 统计窗口天数，默认 30。
 * @returns 后端已聚合的执行表现数据。
 */
export async function fetchAgentPerformanceStats(params: {
  repoId?: string;
  days?: number;
  startDate?: string;
  endDate?: string;
}): Promise<AgentPerformanceStats> {
  const searchParams = buildStatsSearchParams(params);
  return get<AgentPerformanceStats>(
    `${BASE_PATH}/console/stats/agent-performance?${searchParams.toString()}`,
  );
}

/**
 * 读取 PRD 维度的端到端统计（含均值 / 中位数 / P90 / 阶段瓶颈与 PRD 明细）。
 *
 * 与 `fetchRunHistoryTrend`（单次 runner 调用口径）刻意分开；本接口直接返回
 * 统计对象本身，不带 `{ trend }` 之类的外层包裹。
 *
 * @param params.repoId - 仓库标识；省略表示全部仓库。
 * @param params.days - 时间窗口天数（7/30/90），默认 30。
 * @returns 仓库级 PRD 生命周期统计。
 */
export async function fetchPrdLifecycleStats(params: {
  repoId?: string;
  days?: number;
  startDate?: string;
  endDate?: string;
}): Promise<PrdLifecycleStats> {
  const searchParams = buildStatsSearchParams(params);
  return get<PrdLifecycleStats>(
    `${BASE_PATH}/console/stats/prd-lifecycle?${searchParams.toString()}`,
  );
}

/**
 * 读取本机 console 保存的模型 token 价格。
 *
 * @returns 按 USD / 百万 token 计价的模型清单。
 */
export async function fetchModelPricingSettings(): Promise<ModelPricingSettings> {
  return get<ModelPricingSettings>(`${BASE_PATH}/console/model-pricing`);
}

/**
 * 保存完整的本机模型 token 价格清单。
 *
 * @param models - 按 USD / 百万 token 计价的模型清单。
 * @returns 保存后的清单与更新时间。
 */
export async function saveModelPricingSettings(
  models: ModelTokenPricing[],
): Promise<ModelPricingSettings> {
  return put<ModelPricingSettings>(`${BASE_PATH}/console/model-pricing`, {
    models,
  });
}

/** 按查询条件获取最近运行。 */
export async function fetchRecentRuns(params: {
  repoId?: string;
  limit?: number;
}): Promise<RunRecordEntry[]> {
  const searchParams = new URLSearchParams();
  if (params.repoId) {
    searchParams.set("repo_id", params.repoId);
  }
  searchParams.set("limit", String(params.limit ?? 50));
  const response = await get<{ runs: RunRecordEntry[] }>(
    `${BASE_PATH}/console/runs?${searchParams.toString()}`,
  );
  return response.runs;
}

/** 主运行与明确关联的子运行所记录的节点尝试。 */
export type WorkflowStep = {
  run_id: string;
  workflow_id: string;
  run_started_at: string;
  node_id: string;
  execution_id: string;
  name: string;
  activation_index: number;
  attempt_id?: string | null;
  attempt_index: number | null;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
  state: string;
  result: string | null;
  reason: string | null;
};

type RunExecutionDetails = {
  attempts: RunAttemptDetailEntry[];
  invocations: RunInvocationDetailEntry[];
  workflow_steps?: WorkflowStep[] | null;
};

/**
 * 读取所选运行记录时间窗口内持久化的 Agent 尝试。
 *
 * @param params.repoId - 仓库标识。
 * @param params.issueNumber - Issue 编号。
 * @param params.startedAt - ISO-8601 运行开始时间。
 * @param params.finishedAt - ISO-8601 运行结束时间，省略时查到服务端当前时刻。
 * @param params.recordId - 区分起止时间相同的运行记录主键。
 * @param params.invocationRunId - 生命周期或运行汇总确认的调用会话 ID。
 * @returns 所选运行窗口内的尝试详情。
 */
export async function fetchRunExecutionDetails(params: {
  repoId: string;
  issueNumber: number;
  startedAt: string;
  finishedAt?: string;
  recordId?: number | null;
  invocationRunId?: string | null;
  signal?: AbortSignal;
}): Promise<RunExecutionDetails> {
  const searchParams = new URLSearchParams({
    repo_id: params.repoId,
    issue_number: String(params.issueNumber),
    started_at: params.startedAt,
  });
  if (params.recordId != null) {
    searchParams.set("record_id", String(params.recordId));
  }
  if (params.invocationRunId) {
    searchParams.set("invocation_run_id", params.invocationRunId);
  }
  if (params.finishedAt !== undefined) {
    searchParams.set("finished_at", params.finishedAt);
  }
  return get<RunExecutionDetails>(
    `${BASE_PATH}/console/runs/attempts?${searchParams.toString()}`,
    { signal: params.signal },
  );
}

// ── 统一运行时看板与桌面 companion ──────────────────────────────────────────

/** 读取看板任务摘要（只来自已注册仓库的 Console 观测路径）。 */
export async function fetchRuntimeTasks(refreshEvidence = true): Promise<RuntimeTaskSummary> {
  const query = refreshEvidence ? "" : "?refresh_evidence=false";
  return get<RuntimeTaskSummary>(`${BASE_PATH}/console/runtime/tasks${query}`);
}

/** 读取桌面 companion 状态；helper 与网页看板共用这个只读探针。 */
export async function fetchDesktopCompanionStatus(): Promise<DesktopCompanionState> {
  return get<DesktopCompanionState>(
    `${BASE_PATH}/console/desktop-companion/status`,
  );
}

/**
 * 请求开启或聚焦桌面小窗。
 *
 * 后端只接受与当前本机 Console 同源的请求，跨源调用会拿到 403。
 */
export async function openDesktopCompanionWindow(): Promise<DesktopCompanionState> {
  return post<DesktopCompanionState>(
    `${BASE_PATH}/console/desktop-companion/window`,
    {},
  );
}

/** 请求桌面小窗自行关窗退出（不做进程强杀）。 */
export async function closeDesktopCompanionWindow(): Promise<DesktopCompanionState> {
  return post<DesktopCompanionState>(
    `${BASE_PATH}/console/desktop-companion/window/close`,
    {},
  );
}

/** 按数量上限读取最近的审计记录。 */
export async function fetchAuditLog(limit = 100): Promise<AuditEntry[]> {
  const response = await get<{ audits: AuditEntry[] }>(
    `${BASE_PATH}/console/audit?limit=${limit}`,
  );
  return response.audits;
}

// ── 监控同步设置 ────────────────────────────────────────────────────────────

/** Read the global background sync settings (falls back to the static default). */
export async function fetchMonitorSettings(): Promise<MonitorSettings> {
  return get<MonitorSettings>(`${BASE_PATH}/console/monitor/settings`);
}

/**
 * Save the global background sync settings.
 *
 * @param params - Sync switch and interval in seconds (backend accepts 60–3600).
 */
export async function updateMonitorSettings(params: {
  sync_enabled: boolean;
  sync_interval_seconds: number;
}): Promise<MonitorSettings> {
  return patch<MonitorSettings>(`${BASE_PATH}/console/monitor/settings`, params);
}

// ── 仓库 registry 管理 ──────────────────────────────────────────────────────

/**
 * 读取 console 进程 cwd 匹配到的 registry 仓库。
 *
 * 面板首屏默认仓库的事实来源：在哪个仓库目录敲 `iar console` 就优先选中哪个
 * 仓库。cwd 匹配不上是正常状态，由返回值的 `status` 表达而非报错。
 */
export async function fetchConsoleContext(): Promise<ConsoleContext> {
  return get<ConsoleContext>(`${BASE_PATH}/console/context`);
}

/** 读取已接入仓库及其启用状态。 */
export async function fetchRegistryRepositories(): Promise<
  RegistryRepositoryEntry[]
> {
  const response = await get<{ repositories: RegistryRepositoryEntry[] }>(
    `${BASE_PATH}/repositories`,
  );
  return response.repositories;
}

/** 向接入配置添加单个仓库。 */
export async function addRegistryRepository(params: {
  repo_id: string;
  path: string;
  display_name?: string;
}): Promise<RegistryRepositoryEntry> {
  return post<RegistryRepositoryEntry>(`${BASE_PATH}/repositories`, params);
}

/** 在指定目录中查找可接入的仓库。 */
export async function discoverRepositories(
  scanRoot: string,
): Promise<DiscoveredRepositoryEntry[]> {
  const response = await get<{ repositories: DiscoveredRepositoryEntry[] }>(
    `${BASE_PATH}/repositories/discover?scan_root=${encodeURIComponent(scanRoot)}`,
  );
  return response.repositories;
}

/**
 * 只读列举本机子目录，供「选取仓库路径」的选择器使用。
 *
 * 浏览器拿不到真实绝对路径，必须由本机后端列举。不传 path 时从用户主目录开始。
 *
 * @param path 要浏览的目录绝对路径；省略则从用户主目录开始。
 */
export async function browseDirectories(
  path?: string,
): Promise<DirectoryBrowseResult> {
  const query = path ? `?path=${encodeURIComponent(path)}` : "";
  return get<DirectoryBrowseResult>(`${BASE_PATH}/repositories/browse${query}`);
}

/** 将所选仓库批量写入接入配置。 */
export async function batchAddRepositories(
  repositories: DiscoveredRepositoryEntry[],
): Promise<BatchAddRepositoriesResult> {
  return post<BatchAddRepositoriesResult>(`${BASE_PATH}/repositories/batch`, {
    repositories,
  });
}

/** 设置已接入仓库是否启用。 */
export async function setRegistryRepositoryEnabled(
  repoId: string,
  enabled: boolean,
): Promise<void> {
  await patch(`${BASE_PATH}/repositories/${encodeURIComponent(repoId)}`, {
    enabled,
  });
}

/**
 * 移除一个仓库的注册：停掉其常驻进程并删除 registry 条目。
 *
 * 只移除注册，本地仓库目录不受影响。
 *
 * @param repoId 待移除的 registry 条目 ID。
 */
export async function removeRegistryRepository(repoId: string): Promise<void> {
  await del(`${BASE_PATH}/repositories/${encodeURIComponent(repoId)}`);
}

// ── 模型评测 ────────────────────────────────────────────────────────────────

/** 列出仓库 tasks/evaluation-suites/ 下的评测集及校验状态。 */
export async function fetchEvaluationSuites(): Promise<EvaluationSuiteEntry[]> {
  const response = await get<{ suites: EvaluationSuiteEntry[] }>(
    `${BASE_PATH}/console/evaluation/suites`,
  );
  return response.suites;
}

/** 读取执行预设与评审预设目录（评审可用性探针不发起网络调用）。 */
export function fetchEvaluationPresetOptions(): Promise<EvaluationPresetOptions> {
  return get<EvaluationPresetOptions>(`${BASE_PATH}/console/evaluation/presets`);
}

/** 按创建时间倒序列出全部评测 run。 */
export async function fetchEvaluationRuns(): Promise<EvaluationRun[]> {
  const response = await get<{ runs: EvaluationRun[] }>(
    `${BASE_PATH}/console/evaluation/runs`,
  );
  return response.runs;
}

/** 创建评测 run：校验并冻结快照，不启动任何执行。 */
export function createEvaluationRun(params: {
  suite_id: string;
  budget?: EvaluationPresetSnapshot["budget"];
  execution_presets: string[];
  judge_presets: string[];
  repeats: number;
  include_holdout: boolean;
  case_id?: string;
}): Promise<EvaluationRun> {
  return post<EvaluationRun>(`${BASE_PATH}/console/evaluation/runs`, params);
}

/** 读取 run 详情（候选结果 + 逐评审评分 + 派生汇总）。 */
export function fetchEvaluationRunDetail(
  runId: string,
): Promise<EvaluationRunDetail> {
  return get<EvaluationRunDetail>(
    `${BASE_PATH}/console/evaluation/runs/${encodeURIComponent(runId)}`,
  );
}

/** 显式启动候选执行；该动作绝不触发任何评审调用。 */
export function startEvaluationRun(runId: string): Promise<EvaluationRun> {
  return post<EvaluationRun>(
    `${BASE_PATH}/console/evaluation/runs/${encodeURIComponent(runId)}/start`,
  );
}

/** 取消 run（进入 judging 后不可撤回，后端返回 409）。 */
export function cancelEvaluationRun(runId: string): Promise<EvaluationRun> {
  return post<EvaluationRun>(
    `${BASE_PATH}/console/evaluation/runs/${encodeURIComponent(runId)}/cancel`,
  );
}

/** 删除 run：级联清除 DB 行与本机暂存 payload / worktree。 */
export function deleteEvaluationRun(runId: string): Promise<void> {
  return del(`${BASE_PATH}/console/evaluation/runs/${encodeURIComponent(runId)}`);
}

/** 读取待授权评审 payload 预览（manifest hash 一并返回）。 */
export function fetchEvaluationJudgePreview(
  runId: string,
): Promise<EvaluationJudgePreview> {
  return get<EvaluationJudgePreview>(
    `${BASE_PATH}/console/evaluation/runs/${encodeURIComponent(runId)}/judge-preview`,
  );
}

/**
 * 提交评审授权。
 *
 * manifest_hash 必须来自同一次预览；服务端会重新核对冻结值与当前暂存
 * 文件重算值，过期或不符一律 409 且不发起任何评审调用。
 */
export function submitEvaluationConsent(
  runId: string,
  params: { decision: "approve" | "deny"; manifest_hash: string },
): Promise<EvaluationRun> {
  return post<EvaluationRun>(
    `${BASE_PATH}/console/evaluation/runs/${encodeURIComponent(runId)}/judge-consent`,
    params,
  );
}

// ── 定时循环任务（Loop） ───────────────────────────────────────────────────

/** 列出本机已注册的全部定时循环任务。 */
export async function fetchConsoleLoops(): Promise<ConsoleLoopEntry[]> {
  const response = await get<{ loops: ConsoleLoopEntry[] }>(
    `${BASE_PATH}/console/loops`,
  );
  return response.loops;
}

/** 暂停或恢复指定的定时循环任务。 */
export async function setConsoleLoopEnabled(
  loopId: string,
  enabled: boolean,
): Promise<ConsoleLoopEntry> {
  const response = await patch<{ loop: ConsoleLoopEntry }>(
    `${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}`,
    { enabled },
  );
  return response.loop;
}

/** 立即手动触发一次指定定时循环任务。 */
export async function runConsoleLoopNow(
  loopId: string,
): Promise<{ result: ConsoleLoopRunResult; loop: ConsoleLoopEntry }> {
  return post<{ result: ConsoleLoopRunResult; loop: ConsoleLoopEntry }>(
    `${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}/run`,
  );
}

/** 读取指定 loop 的固定 SQLite memory revision。 */
export async function fetchConsoleLoopMemory(loopId: string): Promise<ConsoleLoopMemory> {
  return get<ConsoleLoopMemory>(
    `${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}/memory`,
  );
}

/** 更正或停用条目；revision 冲突由后端返回 409。 */
export async function patchConsoleLoopMemoryEntry(
  loopId: string,
  entryId: string,
  payload: { expected_revision: number; action: "update" | "disable"; text?: string },
): Promise<ConsoleLoopMemory> {
  return patch<ConsoleLoopMemory>(
    `${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}/memory/entries/${encodeURIComponent(entryId)}`,
    payload,
  );
}

/** 逻辑删除条目，并以 expected_revision 防止覆盖并发更正。 */
export async function deleteConsoleLoopMemoryEntry(
  loopId: string,
  entryId: string,
  expectedRevision: number,
): Promise<ConsoleLoopMemory> {
  await del<void>(
    `${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}/memory/entries/${encodeURIComponent(entryId)}?expected_revision=${expectedRevision}`,
  );
  return fetchConsoleLoopMemory(loopId);
}

/** 独立更改该 loop 的学习与记忆使用开关。 */
export async function patchConsoleLoopMemorySettings(
  loopId: string,
  payload: {
    expected_revision: number;
    learning_enabled?: boolean;
    use_enabled?: boolean;
  },
): Promise<ConsoleLoopMemory> {
  return patch<ConsoleLoopMemory>(
    `${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}/memory/settings`,
    payload,
  );
}

/** 请求一次禁工具的规划，不执行候选。 */
export function prepareEvaluation(params: {suite_id:string;case_id:string;planner:string;confirmed:true}):Promise<EvaluationRun>{
 return post(`${BASE_PATH}/console/evaluation/prepare`,params)
}

/** 查询命令行登记的对照实验。 */
export function listExperiments(): Promise<{experiments:{experiment_id:string;created_at:string;suite_id:string;preset:string}[]}>{
 return get(`${BASE_PATH}/console/evaluation/experiments`)
}

/** 读取一份脱敏的对照报告。 */
export function getExperiment(id:string):Promise<{plan:Record<string,unknown>;records:unknown[]}>{
 return get(`${BASE_PATH}/console/evaluation/experiments/${encodeURIComponent(id)}`)
}

/** 仅在打开详情时读取已注册任务的正文。 */
export function fetchConsoleLoopDetail(loopId: string): Promise<ConsoleLoopDetail> {
  return get<ConsoleLoopDetail>(`${BASE_PATH}/console/loops/${encodeURIComponent(loopId)}/detail`);
}

/** 按调用身份读取本机可见消息，不传递会话文件路径。 */
export function fetchInvocationContent(params: {
  repo_id: string;
  issue_number: number;
  invocation_id: string;
}) {
  return get<{
    notice?: string;
    prompt?: string;
    reply?: string;
    tool_count?: number;
    tools?: { name: string; arguments: string }[];
  }>(`${BASE_PATH}/console/runs/invocation-content`, { params });
}

export type IssueExecution = {
  failed_node: string | null;
  reused_commit: boolean;
  run_id: string;
  started_at: string;
  updated_at: string;
  state: string;
  workflow_id: string;
  invocations: RunInvocationDetailEntry[];
};

/** 获取同一仓库工单的全部本地执行轮次，节点明细按需加载。 */
export function fetchIssueExecutions(repoId: string, issueNumber: number, signal: AbortSignal) {
  const params = new URLSearchParams({ repo_id: repoId, issue_number: String(issueNumber) });
  return get<{ runs: IssueExecution[] }>(`${BASE_PATH}/console/runs/issue-history?${params}`, { signal });
}

/** 只读计划来自工作流记录，未核实的条目仅包含编号、原因和安全标志。 */
export type RecoveryPreviewPlan = {
  plan_id?: string;
  last_success?: { node: string; at: string; commit: string | null };
  issue_number: number;
  reason: string;
  safe: boolean;
  action?: string;
  impact?: string;
  skip_reason?: string;
  recorded_commit?: string;
  observed_commit?: string;
  remote_commit?: string;
  trusted_progress?: string;
  remaining_budget?: "unknown" | { used: number; limit: number; remaining: number };
};

/** 只读取明确选中的工单，拒绝将其他仓库的结果关联到当前任务。 */
export async function previewRecovery(repoId: string, issueNumbers: number[]) {
  const result = await post<{ repo_id: string; plans: RecoveryPreviewPlan[] }>(
    `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}/recovery-preview`,
    { issue_numbers: issueNumbers },
  );
  if (result.repo_id !== repoId) throw new Error("预览仓库不匹配");
  return result.plans;
}

type RecoveryReceipt = { status: "checked" | "conflict" | "unknown"; issue_number: number; plan_id: string; applied: boolean; detail: string };

/** 确认预览中的本地校验，响应必须逐项对应本次请求。 */
export async function applyRecovery(repoId: string, plans: RecoveryPreviewPlan[], single: boolean) {
  const root = `${BASE_PATH}/console/repositories/${encodeURIComponent(repoId)}`;
  const selection = plans.map(({ issue_number, plan_id }) => ({ issue_number, plan_id }));
  if (!selection.length || plans.some((plan) => !plan.safe || !plan.plan_id) || (single && selection.length !== 1))
    throw new Error("请重新预览");
  const result = single
    ? { repo_id: repoId, receipts: [await post<RecoveryReceipt>(`${root}/issues/${selection[0].issue_number}/actions`,
        { action: "apply_recovery_plan", plan_id: selection[0].plan_id })] }
    : await post<{repo_id: string; receipts: RecoveryReceipt[]}>(`${root}/recovery-apply`, { plans: selection });
  if (result.repo_id !== repoId || result.receipts.length !== selection.length ||
    result.receipts.some((row, i) => row.issue_number !== selection[i].issue_number || row.plan_id !== selection[i].plan_id))
    throw new Error("回执不匹配");
  return result.receipts;
}
