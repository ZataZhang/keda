"use client";

// 模型评测页：校准候选、重复执行与可复现基线观察。
//
// 关键红线（与后端一致）：创建 run 只做校验与快照冻结；启动执行不触发评审；
// 评审 payload 必须先预览、后显式授权；失败/拒绝/未授权状态原样展示，
// 不折算为 0 分。

import {
  ConsolePage,
  ConsolePageHeader,
  ConsoleToolbar,
  ConsoleSectionTabs,
  consoleTabClassName,
} from "@/components/layout/console-page";
import { MemoryEvaluationPanel } from "@/components/workflows/memory-panel";
import { BudgetEditor, EvaluationPrices, emptyBudget } from "@/components/evaluations/evaluation-cost";
import { ModelPricingEditor } from "@/components/agent-runner/model-pricing-editor";
import { fetchModelPricingSettings } from "@/lib/api/console";
import type { ModelTokenPricing } from "@/lib/api/types";
import { NativeSelect } from "@/components/ui/native-select";
import { useCallback, useRef, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { useConsoleFilters } from "@/lib/console-filters";
import { HistoryTable } from "@/components/evaluations/history-table";
import { EvaluationAnalysis } from "@/components/evaluations/evaluation-analysis";
import { AblationReport } from "@/components/evaluations/ablation-report";
import {
  evaluationRepo,
  EvaluationComparison,
  EvaluationLibrary,
} from "@/components/evaluations/evaluation-library";
import { Input } from "@/components/ui/input";
import { includesTerms } from "@/lib/console-search";
import { ConsentPreviewDialog } from "@/components/evaluations/consent-preview-dialog";
import { RunDetailPanel } from "@/components/evaluations/run-detail-panel";
import { RUN_STATUS_META } from "@/components/evaluations/evaluation-format";
import { confirmAction } from "@/lib/confirm-action";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Skeleton } from "@/components/ui/skeleton";
import {
  cancelEvaluationRun,
  createEvaluationRun,
  deleteEvaluationRun,
  fetchEvaluationPresetOptions,
  fetchEvaluationRunDetail,
  fetchEvaluationRuns,
  fetchEvaluationSuites,
  startEvaluationRun,
} from "@/lib/api/console";
import type {
  EvaluationPresetOptions,
  EvaluationRun,
  EvaluationRunDetail,
  EvaluationSuiteEntry,
} from "@/lib/api/types";
import { formatLocalDateTime } from "@/lib/utils";

/** 活跃状态需要持续轮询刷新（awaiting_judge_consent 等授权期间也要跟踪后端变化）。 */
const POLLING_STATUSES = new Set(["queued", "running", "awaiting_judge_consent", "judging"]);

/** 后端保留的校准候选名；其他以 @ 开头的预设仍是普通 Agent 预设。 */
const CALIBRATION_PRESET_NAMES = new Set(["@noop", "@gold"]);

/** 评测页：suite/预设选择、run 列表与详情、外发授权入口。 */
export default function EvaluationsPage() {
  const [budget, setBudget] = useState(emptyBudget);
  const [prices, setPrices] = useState<ModelTokenPricing[]>([]);
  useEffect(() => {
    fetchModelPricingSettings()
      .then((settings) => setPrices(settings.models))
      .catch(() => toast.error("无法加载模型价格"));
  }, []);
  const [suites, setSuites] = useState<EvaluationSuiteEntry[] | null>(null);
  const [presetOptions, setPresetOptions] = useState<EvaluationPresetOptions | null>(null);
  const [runs, setRuns] = useState<EvaluationRun[] | null>(null);
  const { read, update } = useConsoleFilters();
  const requestedSection = read("section");
  const historyLink = ["run", "suite", "sample", "analysis", "history", "version", "preset", "date"].some(
    read
  );
  const section = ["library", "history", "experiment", "create", "prices", "memory"].includes(requestedSection)
    ? requestedSection
    : read("ablation") === "1"
      ? "experiment"
      : historyLink && !read("library")
        ? "history"
        : "library";
  const navigate = (target: string, filters: Record<string, string> = {}) => {
    update({ ...filters, section: target, ablation: "" }, true);
    document.getElementById("evaluation-top")?.scrollIntoView({ block: "start" });
  };
  const request = useRef(0);
  const analysis = read("analysis") === "1";
  const [initialRun, selectInitial] = useState<string | null>(null);
  const resetHistory = {
    version: "",
    suite: "",
    sample: "",
    history: "",
    date: "",
    preset: "",
    run: "",
  };

  const [detail, setDetail] = useState<EvaluationRunDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [consentOpen, setConsentOpen] = useState(false);
  // 详情加载中 = 已选择 run 但尚未拿到该 run 的明细（避免 effect 内同步 setState）。

  const historyQuery = read("history"),
    historySuite = read("suite"),
    sample = read("sample"),
    date = read("date"),
    preset = read("preset");
  const visibleRuns = (runs ?? []).filter(
    (run) =>
      (!historySuite || run.suite_id === historySuite) &&
      (!read("version") || run.suite_version === read("version")) &&
      (!read("repo") ||
        evaluationRepo(
          suites?.find((s) => s.suite_id === run.suite_id)?.repo_path ?? run.repo_path,
          suites ?? []
        ) === read("repo")) &&
      (!sample || run.case_ids.includes(sample)) &&
      (!date || formatLocalDateTime(run.created_at).startsWith(date)) &&
      (!preset || run.execution_preset_snapshots.some((p) => p.preset_name === preset)) &&
      includesTerms(historyQuery, [
        run.suite_id,
        run.suite_version,
        ...run.case_ids.filter((id) =>
          suites?.some(
            (s) =>
              s.suite_id === run.suite_id && s.cases?.some((c) => c.case_id === id && c.split !== "holdout")
          )
        ),
        formatLocalDateTime(run.created_at),
        RUN_STATUS_META[run.status]?.label,
        run.run_id,
        run.status,
        ...run.execution_preset_snapshots.map((p) => p.preset_name),
      ])
  );
  const selectedRunId =
    section === "history"
      ? (visibleRuns.find((run) => run.run_id === (read("run") || initialRun))?.run_id ?? null)
      : null;
  const detailLoading = selectedRunId !== null && detail?.run.run_id !== selectedRunId;
  const [suiteId, setSuiteId] = useState("");
  const [executionPresetNames, setExecutionPresetNames] = useState<string[]>([]);
  const [judgePresetNames, setJudgePresetNames] = useState<string[]>([]);
  const [repeats, setRepeats] = useState(1);
  const [includeHoldout, setIncludeHoldout] = useState(false);

  // ── 数据加载 ────────────────────────────────────────────────────────────

  useEffect(() => {
    fetchEvaluationSuites()
      .then(setSuites)
      .catch((error: unknown) => {
        toast.error(error instanceof Error ? error.message : "无法加载评测集清单。");
        setSuites([]);
      });
    fetchEvaluationPresetOptions()
      .then((options) => {
        setPresetOptions(options);
        // 默认评审预设只预选「目录在场且凭据可用」的项：不可用预设的勾选框是
        // 禁用的，全量预选会留下一个既无法提交也无法取消的死锁选项。
        const selectableJudges = new Set(
          options.judge_presets.filter((preset) => preset.available).map((preset) => preset.name)
        );
        setJudgePresetNames(options.default_judge_presets.filter((name) => selectableJudges.has(name)));
      })
      .catch((error: unknown) => {
        toast.error(error instanceof Error ? error.message : "无法加载评测预设目录。");
        setPresetOptions({
          execution_presets: [],
          judge_presets: [],
          default_judge_presets: [],
          max_concurrency: 1,
          agent_timeout_seconds: 0,
          judge_timeout_seconds: 0,
        });
      });
  }, []);

  const refreshRuns = useCallback((): Promise<EvaluationRun[]> => {
    return fetchEvaluationRuns()
      .then((nextRuns) => {
        setRuns(nextRuns);
        return nextRuns;
      })
      .catch((error: unknown) => {
        toast.error(error instanceof Error ? error.message : "无法加载评测 run 列表。");
        return [] as EvaluationRun[];
      });
  }, []);

  useEffect(() => {
    refreshRuns().then((nextRuns) => {
      if (nextRuns.length > 0) {
        selectInitial((current) => current ?? nextRuns[0].run_id);
      }
    });
  }, [refreshRuns]);

  const loadDetail = useCallback((runId: string) => {
    const ticket = ++request.current;
    fetchEvaluationRunDetail(runId)
      .then((nextDetail) => {
        // 只接受仍与当前选择一致的响应，避免快速切换 run 时的乱序覆盖。
        if (ticket === request.current && nextDetail.run.run_id === runId) {
          setDetail(nextDetail);
        }
      })
      .catch((error: unknown) => {
        if (ticket === request.current)
          toast.error(error instanceof Error ? error.message : "无法加载 run 详情。");
      });
  }, []);

  useEffect(() => {
    if (selectedRunId) {
      loadDetail(selectedRunId);
    }
  }, [selectedRunId, loadDetail]);

  // 活跃 run 轮询：列表与详情一起刷新，状态收敛后自动停止。
  useEffect(() => {
    const hasActive = (runs ?? []).some((run) => POLLING_STATUSES.has(run.status));
    if (!hasActive) {
      return;
    }
    const timer = window.setInterval(() => {
      void refreshRuns();
      if (selectedRunId) {
        loadDetail(selectedRunId);
      }
    }, 5000);
    return () => {
      window.clearInterval(timer);
    };
  }, [runs, selectedRunId, refreshRuns, loadDetail]);

  // ── 动作 ────────────────────────────────────────────────────────────────

  const validSuites = useMemo(() => (suites ?? []).filter((entry) => entry.valid), [suites]);
  const selectedSuite = validSuites.find((entry) => entry.suite_id === suiteId);
  const isCalibrationRun = executionPresetNames.some((name) => CALIBRATION_PRESET_NAMES.has(name));
  const publicCases = selectedSuite?.cases?.filter((entry) => entry.split !== "holdout") ?? [];
  const selectedCaseCount = (selectedSuite?.cases ?? []).filter(
    (evaluationCase) => isCalibrationRun || includeHoldout || evaluationCase.split !== "holdout"
  ).length;
  const estimatedCandidateExecutions = selectedCaseCount * executionPresetNames.length * repeats;
  const executionLimit = isCalibrationRun ? 144 : 48;

  const toggle = (list: string[], name: string): string[] =>
    list.includes(name) ? list.filter((item) => item !== name) : [...list, name];

  /** 更新候选选择；校准模式始终成对选择并排除真实 Agent。 */
  const toggleExecutionPreset = (presetName: string) => {
    const calibrationPresetNames = [...CALIBRATION_PRESET_NAMES];
    const nextPresetNames = CALIBRATION_PRESET_NAMES.has(presetName)
      ? executionPresetNames.includes(presetName)
        ? executionPresetNames.filter((name) => !calibrationPresetNames.includes(name))
        : [...calibrationPresetNames]
      : toggle(
          executionPresetNames.filter((name) => !calibrationPresetNames.includes(name)),
          presetName
        );
    setExecutionPresetNames(nextPresetNames);
    if (calibrationPresetNames.some((name) => nextPresetNames.includes(name))) {
      setJudgePresetNames([]);
      setRepeats((currentRepeats) => Math.max(3, currentRepeats));
    }
  };

  const create = async () => {
    if (!suiteId || executionPresetNames.length === 0) {
      toast.error("请选择评测集并至少勾选一个执行预设。");
      return;
    }
    setBusy(true);
    try {
      const run = await createEvaluationRun({
        suite_id: suiteId,
        budget: !isCalibrationRun && Object.values(budget).some(Boolean) ? budget : undefined,
        execution_presets: executionPresetNames,
        judge_presets: isCalibrationRun ? [] : judgePresetNames,
        repeats,
        include_holdout: includeHoldout || isCalibrationRun,
      });
      toast.success(
        `run ${run.run_id} 已创建，预计执行 ${run.estimated_candidate_executions ?? estimatedCandidateExecutions} 次（尚未启动）。`
      );
      await refreshRuns();
      navigate("history", { ...resetHistory, repo: "", run: run.run_id });
    } catch (error: unknown) {
      toast.error(error instanceof Error ? error.message : "创建评测 run 失败。");
    } finally {
      setBusy(false);
    }
  };

  // detailRunId 显式传入而非读闭包：删除当前选中 run 时，闭包里的 selectedRunId
  // 仍是删除前的值，照它刷新会对已消失的 run 发一次注定 404 的详情请求。
  const runAction = async (
    action: () => Promise<unknown>,
    successText: string,
    detailRunId: string | null = selectedRunId
  ) => {
    setBusy(true);
    try {
      await action();
      toast.success(successText);
    } catch (error: unknown) {
      toast.error(error instanceof Error ? error.message : "操作失败（状态可能已变化）。");
    } finally {
      setBusy(false);
      await refreshRuns();
      if (detailRunId) {
        loadDetail(detailRunId);
      }
    }
  };

  const removeRun = async (runId: string) => {
    // 删除不可逆（DB 行 + 本机产物），先确认再动手。
    const confirmed = await confirmAction(`确认删除 run ${runId}？其 DB 记录与本机暂存产物将一并清除。`);
    if (!confirmed) {
      return;
    }
    if (selectedRunId === runId) {
      request.current++;
      selectInitial(null);
      update({ run: "" });
      // 详情面板也要一起清空：否则页面上会继续显示一条已不存在的 run。
      setDetail(null);
    }
    await runAction(
      () => deleteEvaluationRun(runId),
      `run ${runId} 已删除。`,
      selectedRunId === runId ? null : selectedRunId
    );
  };

  // ── 渲染 ────────────────────────────────────────────────────────────────

  return (
    <EvaluationPrices.Provider value={prices}>
      <ConsolePage>
        <ConsoleToolbar id="evaluation-top" className="scroll-mt-6 items-start justify-between">
          <ConsolePageHeader title="模型评测" />
          <Button
            variant="outline"
            size="sm"
            aria-pressed={section === "create"}
            onClick={() => navigate("create")}
          >
            手动创建
          </Button>
        </ConsoleToolbar>
        <ConsoleSectionTabs aria-label="评测视图" className="pt-0">
          {[
            ["library", "数据集", suites && validSuites.length],
            ["history", "运行历史", runs?.length],
            ["experiment", "对照实验", null],
            ["memory", "记忆评测", null],
            ["prices", "模型价格", prices.length],
          ].map(([key, title, total]) => (
            <button
              key={key}
              aria-current={section === key ? "page" : undefined}
              className={consoleTabClassName(section === key)}
              onClick={() => navigate(String(key))}
            >
              {title}
              {total != null && (
                <span aria-hidden className="ml-1.5 text-xs tabular-nums opacity-75">
                  {total}
                </span>
              )}
            </button>
          ))}
        </ConsoleSectionTabs>
        {section === "library" && !suites && <Skeleton className="h-48" />}
        {section === "library" && suites && (
          <EvaluationLibrary
            suites={validSuites}
            planners={presetOptions?.judge_presets.filter((p) => p.available).map((p) => p.name) ?? []}
            onPrepared={(id) => {
              void refreshRuns();
              navigate("history", { ...resetHistory, repo: "", run: id });
            }}
            runs={runs ?? []}
            onHistory={(id, sample) => {
              navigate("history", {
                ...resetHistory,
                suite: id,
                sample: sample ?? "",
              });
            }}
            onChoose={(id) => {
              setSuiteId(id);
              navigate("create");
            }}
          />
        )}
        {section === "prices" && (
          <ModelPricingEditor
            onSaved={setPrices}
            suggested={[
              ...(presetOptions?.execution_presets ?? []),
              ...(presetOptions?.judge_presets ?? []),
              ...(runs ?? []).flatMap((run) => [
                ...run.execution_preset_snapshots,
                ...run.judge_preset_snapshots,
              ]),
            ].flatMap((preset) => (preset.model ? [preset.model] : []))}
          />
        )}
        {section === "memory" && <MemoryEvaluationPanel />}
        <AblationReport active={section === "experiment"} />
        {section === "history" && (
          <>
            <ConsoleToolbar id="evaluation-history">
              <Input
                className="min-w-44 flex-1"
                type="search"
                aria-label="搜索评测历史"
                placeholder="搜索运行、数据集、版本或执行预设"
                value={historyQuery}
                onChange={(e) => update({ history: e.target.value })}
              />
              <Input
                className="w-auto"
                aria-label="运行日期"
                type="date"
                value={date}
                onChange={(event) => update({ date: event.target.value })}
              />
              <NativeSelect
                aria-label="历史题库版本"
                value={read("version")}
                onChange={(e) => update({ version: e.target.value }, true)}
              >
                <option value="">全部版本</option>
                {Array.from(
                  new Set(
                    runs
                      ?.filter((r) => !historySuite || r.suite_id === historySuite)
                      .map((r) => r.suite_version)
                  )
                ).map((version) => (
                  <option key={version} value={version}>
                    v{version}
                  </option>
                ))}
              </NativeSelect>
              <NativeSelect
                aria-label="历史执行预设"
                value={preset}
                onChange={(event) => update({ preset: event.target.value })}
              >
                <option value="">全部预设</option>
                {Array.from(
                  new Set(runs?.flatMap((run) => run.execution_preset_snapshots.map((p) => p.preset_name)))
                ).map((name) => (
                  <option key={name}>{name}</option>
                ))}
              </NativeSelect>
              {(historySuite || read("version") || date || preset || historyQuery || read("repo")) && (
                <Button variant="outline" onClick={() => update({ ...resetHistory, repo: "" })}>
                  {[historySuite, sample, read("repo")].filter(Boolean).join(" · ") || "清空筛选"} ×
                </Button>
              )}
              <Button
                variant="outline"
                aria-expanded={analysis}
                onClick={() => update({ analysis: analysis ? "" : "1" }, true)}
              >
                表现分析
              </Button>
            </ConsoleToolbar>
            {analysis && (
              <EvaluationAnalysis
                runs={visibleRuns}
                suites={validSuites}
                sample={sample}
                preset={preset}
                onSelect={(id) => {
                  update({ run: id }, true);
                  document.getElementById("run-selection")?.scrollIntoView();
                }}
              />
            )}
            <Card className="gap-4">
              <CardContent>
                {runs === null ? (
                  <Skeleton className="h-24" />
                ) : visibleRuns.length === 0 ? (
                  <p className="text-sm text-muted-foreground">
                    {runs.length ? "没有匹配的运行。" : "还没有评测记录。"}
                  </p>
                ) : (
                  <HistoryTable runs={visibleRuns} selectedRunId={selectedRunId} />
                )}
              </CardContent>
            </Card>

            <div id="run-selection" className="-mb-4 scroll-mt-14" />
            {detail && detail.run.run_id === selectedRunId && (
              <Button
                variant="outline"
                className="self-end"
                onClick={() => {
                  const run = detail.run;
                  const names = run.execution_preset_snapshots.map((p) => p.preset_name),
                    judges = run.judge_preset_snapshots.map((p) => p.preset_name);
                  if (
                    !validSuites.some((s) => s.suite_id === run.suite_id) ||
                    !names.every((name) => presetOptions?.execution_presets.some((p) => p.name === name)) ||
                    !judges.every((name) =>
                      presetOptions?.judge_presets.some((p) => p.name === name && p.available)
                    )
                  )
                    return toast.error("数据集或预设已不可用，请手动选择。");
                  setSuiteId(run.suite_id);
                  setExecutionPresetNames(names);
                  setJudgePresetNames(judges);
                  setRepeats(run.repeats);
                  setIncludeHoldout(false);
                  toast.info("已带入当前版本和预设。普通评测默认排除留出题，校准会包含留出题。");
                  navigate("create");
                }}
              >
                复用配置
              </Button>
            )}
            {detail && detail.run.run_id === selectedRunId && (
              <EvaluationComparison key={selectedRunId} detail={detail} />
            )}
            {selectedRunId ? (
              <RunDetailPanel
                key={selectedRunId}
                detail={detail}
                loading={detailLoading}
                busy={busy}
                onRetryCase={async (candidate) => {
                  const run = detail?.run;
                  if (!run || run.run_id !== selectedRunId) return;
                  const suite = validSuites.find((s) => s.suite_id === run.suite_id);
                  if (!suite?.cases?.some((c) => c.case_id === candidate.case_id && c.split !== "holdout"))
                    return toast.error("仅支持当前题库中的公开开发题。");
                  if (
                    !(await confirmAction(
                      `按当前题库 ${run.suite_id} v${suite.version} 和当前预设 ${candidate.execution_preset_id} 创建 ${candidate.case_id} 的一次待执行记录？不会自动启动或评审。`
                    ))
                  )
                    return;
                  setBusy(true);
                  try {
                    const created = await createEvaluationRun({
                      suite_id: run.suite_id,
                      case_id: candidate.case_id,
                      execution_presets: [candidate.execution_preset_id],
                      judge_presets: [],
                      repeats: 1,
                      include_holdout: false,
                    });
                    await refreshRuns();
                    navigate("history", {
                      ...resetHistory,
                      repo: "",
                      analysis: "",
                      run: created.run_id,
                    });
                    toast.success("已创建单题待执行记录");
                  } catch (error) {
                    toast.error(error instanceof Error ? error.message : "单题创建失败");
                  } finally {
                    setBusy(false);
                  }
                }}
                onStart={() => void runAction(() => startEvaluationRun(selectedRunId), "候选执行已启动。")}
                onCancel={() => void runAction(() => cancelEvaluationRun(selectedRunId), "run 已取消。")}
                onDelete={() => void removeRun(selectedRunId)}
                onOpenConsent={() => setConsentOpen(true)}
                onRefresh={() => {
                  void refreshRuns();
                  loadDetail(selectedRunId);
                }}
              />
            ) : null}
          </>
        )}
        {section === "create" && (
          <Card id="manual-evaluation" className="gap-4">
            <CardHeader>
              <CardTitle className="text-sm">新建评测</CardTitle>
              <CardDescription>
                创建时只校验配置并冻结快照。启动后执行候选任务，外发评审需要另行预览并授权。
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <ConsoleToolbar>
                <label className="text-sm font-medium" htmlFor="evaluation-suite-select">
                  评测集
                </label>
                <NativeSelect
                  id="evaluation-suite-select"
                  className="min-w-56"
                  value={suiteId}
                  onChange={(event) => setSuiteId(event.target.value)}
                >
                  <option value="">选择 suite…</option>
                  {validSuites.map((entry) => (
                    <option key={entry.suite_id} value={entry.suite_id}>
                      {entry.suite_id} · v{entry.version} · {entry.cases?.length ?? 0} cases
                    </option>
                  ))}
                </NativeSelect>
                {suites === null ? <Skeleton className="h-5 w-24" /> : null}
                {suites !== null && validSuites.length === 0 ? (
                  <Badge variant="warning">
                    registry 内没有校验通过的 suite（检查 tasks/evaluation-suites/）
                  </Badge>
                ) : null}
              </ConsoleToolbar>
              {selectedSuite ? (
                <div className="rounded-lg bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
                  <p className="font-medium text-foreground">
                    {selectedSuite.title} · 仓库 {selectedSuite.repo_path} · 基线 {selectedSuite.base_ref} ·
                    内容 hash <code>{selectedSuite.content_hash?.slice(0, 12)}…</code>
                    {selectedSuite.calibration?.required ? (
                      <span className="ml-2 font-medium text-foreground">
                        · {selectedSuite.calibration.calibrated_count}/{selectedSuite.calibration.case_count}{" "}
                        已校准
                      </span>
                    ) : null}
                    {selectedSuite.calibration?.required ? (
                      <span className="mt-2 block">
                        {selectedSuite.calibration.cases
                          .filter((status) => publicCases.some((entry) => entry.case_id === status.case_id))
                          .map(
                            (caseStatus) =>
                              `${caseStatus.case_id}：${caseStatus.calibrated ? "校准通过" : "未校准"}`
                          )
                          .join("；")}
                      </span>
                    ) : null}
                    {selectedSuite.calibration?.required ? (
                      <span className="mt-1 block" data-testid="evaluation-suite-calibration-summary">
                        校准状态：{selectedSuite.calibration.calibrated_count}/
                        {selectedSuite.calibration.case_count} 已校准
                      </span>
                    ) : null}
                  </p>
                  <p className="mt-2 whitespace-pre-wrap">
                    {selectedSuite.description || "暂无测试集说明。"}
                  </p>
                  <section className="mt-3 space-y-2" aria-label="评测样本明细">
                    <h3 className="font-semibold text-foreground">样本明细（{publicCases.length}）</h3>
                    {publicCases.map((evaluationCase) => (
                      <article
                        key={evaluationCase.case_id}
                        className="rounded-md border bg-background p-3 text-foreground"
                      >
                        <h4 className="font-semibold">
                          {evaluationCase.case_id}{" "}
                          <span className="font-normal text-muted-foreground">
                            · {evaluationCase.split ?? "dev"}
                          </span>
                        </h4>
                        <p className="mt-1">
                          判分：<code>{evaluationCase.check_recipe}</code>
                        </p>
                        <p className="mt-1">来源：{evaluationCase.source || "未记录"}</p>
                        <p className="mt-1 whitespace-pre-wrap">
                          意义：{evaluationCase.rationale || "未记录"}
                        </p>
                        <details className="mt-2">
                          <summary className="cursor-pointer">查看题目</summary>
                          <p className="mt-1 whitespace-pre-wrap">{evaluationCase.prompt}</p>
                        </details>
                      </article>
                    ))}
                  </section>
                  {(suites ?? [])
                    .filter((entry) => !entry.valid)
                    .map((entry) => (
                      <p key={entry.file} className="mt-1 text-red-700 dark:text-red-400">
                        {entry.file} 校验失败：{entry.errors.join("；")}
                      </p>
                    ))}
                </div>
              ) : null}

              <div className="grid gap-4 lg:grid-cols-2">
                <div>
                  <p className="mb-2 text-sm font-medium">
                    执行预设（候选，勾选 {executionPresetNames.length} 个）
                  </p>
                  {presetOptions === null ? (
                    <Skeleton className="h-20" />
                  ) : presetOptions.execution_presets.length === 0 ? (
                    <p className="text-xs text-muted-foreground">
                      未定义 [agent_runner.presets.*]，先在 config.toml 声明执行预设。
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {presetOptions.execution_presets.map((preset) => (
                        <li key={preset.name} className="flex items-start gap-2 text-sm">
                          <Checkbox
                            className="mt-0.5"
                            checked={executionPresetNames.includes(preset.name)}
                            onCheckedChange={() => toggleExecutionPreset(preset.name)}
                            aria-label={`执行预设 ${preset.name}`}
                          />
                          <span>
                            {preset.name}
                            {preset.kind === "calibration" ? (
                              <Badge variant="supervising" className="ml-2 text-[10px]">
                                校准用 · 不调用模型
                              </Badge>
                            ) : null}
                            <span className="block text-xs text-muted-foreground">
                              {preset.kind === "calibration"
                                ? "不改动 / 应用原始修复"
                                : `agent ${preset.agent ?? "?"} · model ${preset.model ?? "跟随默认"}`}
                              {preset.reasoning_effort ? ` · effort ${preset.reasoning_effort}` : ""}
                              {preset.kind !== "calibration" &&
                              !prices.some((price) => price.model_id === preset.model)
                                ? " · 未配置价格"
                                : ""}
                            </span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                <div>
                  <p className="mb-2 text-sm font-medium">
                    评审预设（judge，勾选 {judgePresetNames.length} 个）
                  </p>
                  {presetOptions === null ? (
                    <Skeleton className="h-20" />
                  ) : presetOptions.judge_presets.length === 0 ? (
                    <p className="text-xs text-muted-foreground">
                      未定义任何预设（[agent_runner.presets.*]）；本轮只做 确定性检查对照。
                    </p>
                  ) : (
                    <ul className="space-y-2">
                      {presetOptions.judge_presets.map((preset) => (
                        <li key={preset.name} className="flex items-start gap-2 text-sm">
                          <Checkbox
                            className="mt-0.5"
                            checked={judgePresetNames.includes(preset.name)}
                            disabled={!preset.available || isCalibrationRun}
                            onCheckedChange={() =>
                              setJudgePresetNames((current) => toggle(current, preset.name))
                            }
                            aria-label={`评审预设 ${preset.name}`}
                          />
                          <span>
                            {preset.name}
                            {!preset.available ? (
                              <Badge variant="warning" className="ml-2 text-[10px]">
                                不可用
                              </Badge>
                            ) : null}
                            <span className="block text-xs text-muted-foreground">
                              {preset.agent}
                              {preset.model ? ` · ${preset.model}` : ""}
                              {preset.reasoning_effort ? ` · ${preset.reasoning_effort}` : ""}
                              {preset.reason ? ` · ${preset.reason}` : ""}
                            </span>
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>

              {!isCalibrationRun && (
                <BudgetEditor
                  plan={{
                    rounds: selectedCaseCount * repeats,
                    executors:
                      presetOptions?.execution_presets
                        .filter((p) => executionPresetNames.includes(p.name))
                        .map((p) => ({ model: p.model, preset_name: p.name })) ?? [],
                    judges:
                      presetOptions?.judge_presets
                        .filter((p) => judgePresetNames.includes(p.name))
                        .map((p) => ({ model: p.model, preset_name: p.name })) ?? [],
                  }}
                  budget={budget}
                  change={setBudget}
                />
              )}
              <div className="flex flex-wrap items-center gap-4">
                <label className="flex items-center gap-2 text-sm" htmlFor="evaluation-repeats">
                  重复次数
                  <NativeSelect
                    id="evaluation-repeats"
                    className="h-8 min-w-20"
                    value={repeats}
                    onChange={(event) => setRepeats(Number(event.target.value))}
                  >
                    {[1, 2, 3, 4, 5]
                      .filter((count) => !isCalibrationRun || count >= 3)
                      .map((count) => (
                        <option key={count} value={count}>
                          {count}
                        </option>
                      ))}
                  </NativeSelect>
                </label>
                <label className="flex items-center gap-2 text-sm">
                  <Checkbox
                    checked={includeHoldout || isCalibrationRun}
                    disabled={isCalibrationRun}
                    onCheckedChange={(checked) => setIncludeHoldout(checked === true)}
                    aria-label="包含留出集"
                  />
                  包含留出集
                </label>
                {isCalibrationRun && (
                  <span className="text-xs text-muted-foreground">校准自动包含开发集与留出集</span>
                )}
                <p className="text-xs text-muted-foreground">
                  预计候选执行 {estimatedCandidateExecutions} 次（上限 {executionLimit}）；agent 超时{" "}
                  {presetOptions?.agent_timeout_seconds ?? "—"}s，评审超时{" "}
                  {presetOptions?.judge_timeout_seconds ?? "—"}s。
                </p>
                <Button
                  data-testid="evaluation-create"
                  disabled={
                    busy ||
                    !suiteId ||
                    executionPresetNames.length === 0 ||
                    (isCalibrationRun &&
                      (!executionPresetNames.includes("@noop") || !executionPresetNames.includes("@gold")))
                  }
                  onClick={() => void create()}
                >
                  创建 run
                </Button>
              </div>
            </CardContent>
          </Card>
        )}

        <ConsentPreviewDialog
          runId={selectedRunId}
          open={consentOpen}
          onOpenChange={setConsentOpen}
          onDecided={() => {
            void refreshRuns();
            if (selectedRunId) {
              loadDetail(selectedRunId);
            }
          }}
        />
      </ConsolePage>
    </EvaluationPrices.Provider>
  );
}
