import { matchesText as matches } from "./shared";
import { EvaluationAnalysis } from "./evaluation-analysis";
import { useTableView } from "./table-view";
import { MeasuredComparison, groups } from "./measured-comparison";
import { capability, RepoScope, RepositoryGroups, repoName, scopeKey } from "./evaluation-repos";
import React, { useState } from "react";
import { BookOpen, Check, Copy, ChevronRight } from "lucide-react";
import { Panel, Finder } from "./shared";

const { suites, records } = __EVALUATION_ARCHIVE__;
// 同一份实跑文档中，端口复用的两轮结果位于汇总表之前，按原文保留各组耗时。
const port = {
  date: "2026-11-27",
  suite: "keda-behavior-v2",
  version: "v1.2.1",
  caseId: "console-port-reuse",
  preset: "codex-luna-max",
};
const history = [
  ...records,
  {
    ...port,
    variant: "新提示",
    scores: ["3/4 · 238.16s", "3/4 · 402.73s", "3/4 · 968.55s"],
    notes: "新提示端到端实跑。三组都未通过活动通配地址监听器检查。",
  },
  {
    ...port,
    variant: "原始运行",
    scores: ["3/4 · 557.46s", "3/4 · 693.99s", "4/4 · 1184.43s"],
    notes: "原始运行。开启审查组在审查前通过 3/4，修复后通过 4/4。",
  },
];

const related = (suite, id) => history.filter((row) => row.suite === suite && (!id || row.caseId === id));

function AgentBrief({ suite, question }) {
  const [state, set] = useState("");
  const text =
    (suite.repo ? "请在 " + suite.repo + " 仓库中为 " : "此样例未绑定仓库，请先确认目标仓库，再为 ") +
    suite.id +
    " v" +
    suite.version +
    " 的公开开发题 " +
    question.id +
    " 准备评测。核对版本、基线与校准状态，列出候选预设、重复次数和预计开销。仅创建待执行记录，缺少必要参数时先询问。不要启动执行或外发评审。";
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      set("ok");
      setTimeout(() => set(""), 1500);
    } catch {
      set("manual");
    }
  }
  return (
    <>
      <button onClick={copy}>
        {state === "ok" ? <Check /> : <Copy />}
        {state === "ok" ? "已复制" : "复制给 Agent"}
      </button>
      {state === "manual" && (
        <textarea aria-label="给 Agent 的评测请求" readOnly onFocus={(e) => e.target.select()} value={text} />
      )}
    </>
  );
}

function MeasuredResult({ record }) {
  return (
    <section className="measurement">
      <div>
        <b>{record.preset}</b>
        <span>
          {record.date} · {record.version}
        </span>
      </div>
      {record.scores.map((score, i) => {
        const [passed, elapsed, tokens] = score.split(" · ");
        return (
          <div key={groups[i]}>
            <span>{groups[i]}</span>
            <span>{passed}</span>
            <code>{elapsed || "—"}</code>
            <code>{tokens || "—"}</code>
          </div>
        );
      })}
      <p>{record.notes}</p>
    </section>
  );
}

function CaseDetails({ selection, close }) {
  const { suite, question, record } = selection;
  const rows = record ? [record] : related(suite.id, question.id);
  return (
    <Panel title={record ? "实测记录" : "样本明细"} close={close}>
      <div className="sample-info">
        <h2>{question?.id ?? record.caseId}</h2>
        {question ? (
          <>
            <p>
              {repoName(suite.repo)} · {suite.id} · 当前 v{suite.version} · {capability(question)}
            </p>
            <details open={!record && !selection.historyOnly}>
              <summary>当前题面与判分方式</summary>
              <p>{question.prompt}</p>
              <p>
                判分　{question.recipe}　·　基线{" "}
                <code title={question.base}>{question.base?.slice(0, 10)}</code>
              </p>
              <AgentBrief suite={suite} question={question} />
            </details>
          </>
        ) : (
          <p>当前公开题库未收录此题。</p>
        )}
        {rows.length ? (
          <>
            <strong>历史实测 · {rows.length} 条</strong>
            <p>依次为通过项、耗时、输出 Token。横线表示未记录。历史版本与当前题面可能不同。</p>
            {rows.map((entry, i) => (
              <MeasuredResult key={i} record={entry} />
            ))}
          </>
        ) : (
          <p>仓库文档暂无这道题的实测记录。</p>
        )}
      </div>
    </Panel>
  );
}

function Score({ score }) {
  const [passed, elapsed] = score.split(" · ");
  const [n, total] = passed.split("/");
  return (
    <div className="archive-score">
      <b className={total ? (n === total ? "s3" : "s1") : ""}>{passed}</b>
      <small>{elapsed}</small>
    </div>
  );
}

export function EvaluationLibrary({ route }) {
  const { page, params, update, change } = route;
  const {
    evScope: scope = "",
    evTag: tag = "",
    evSuite: active,
    evQ: query = "",
    evTerm: term = "",
    evPreset: preset = "",
  } = params;
  const grouped = params.eval === "repos" || params.evGrouped === "1";
  const tested = params.evTested === "1";
  const subset = params.evSet ? { id: params.evSet, ids: (params.evCases ?? "").split(",") } : null;
  const [selection, show] = useState(null);
  const setTag = (evTag) => update({ evTag });
  const pick = (evSuite) => update({ evSuite });
  const grouping = (enabled) => ({ eval: "", evGrouped: enabled ? "1" : "" });
  const scoped = suites.filter((s) => !scope || scopeKey(s.repo) === scope);
  const filtering = Boolean(query.trim() || tested || tag);
  const catalog = scoped
    .map((suite) => ({
      ...suite,
      visible: suite.cases.filter(
        (q) =>
          matches(
            query,
            suite.title,
            suite.id,
            q.id,
            q.prompt,
            q.recipe,
            capability(q),
            repoName(suite.repo),
          ) &&
          (!tag || capability(q) === tag) &&
          (!tested || related(suite.id, q.id).length),
      ),
    }))
    .filter((s) => s.visible.length || (!tested && !tag && matches(query, s.title, s.id, repoName(s.repo))));
  const suite = catalog.find((s) => s.id === active) ?? catalog[0];
  const rows = history.filter(
    (r) =>
      (!subset || (r.suite === subset.id && subset.ids.includes(r.caseId))) &&
      (!scope || scoped.some((s) => s.id === r.suite)) &&
      (!preset || r.preset === preset) &&
      matches(term, r.caseId, r.preset, r.suite, r.version, r.date, r.notes, r.variant),
  );
  const covered = (target) => target.visible.reduce((n, q) => n + related(target.id, q.id).length, 0);
  const countFor = (q) => related(suite.id, q.id).length;
  const samples = useTableView("samples", ["样本", "能力标签", "判分方式", "历史实测"], 0, {
    实测最多: (a, b) => countFor(b) - countFor(a),
    样本编号: (a, b) => a.id.localeCompare(b.id),
  });
  const archive = useTableView("archive", ["日期", "题目 / 数据集", "执行预设", ...groups], 1, {
    日期最新: (a, b) => b.date.localeCompare(a.date),
    日期最早: (a, b) => a.date.localeCompare(b.date),
    按题目: (a, b) => a.caseId.localeCompare(b.caseId),
    按预设: (a, b) => a.preset.localeCompare(b.preset),
  });
  function openHistory(target) {
    change("实测历史", {
      evSet: target.id,
      evCases: target.visible.map((q) => q.id).join(","),
      evTerm: "",
      evPreset: "",
    });
  }
  const clearSubset = { evSet: "", evCases: "" };
  function reset() {
    update({ evScope: "", evTag: "", evQ: "", evTested: "", ...clearSubset });
  }
  function changeScope(evScope) {
    const incompatible =
      evScope && subset && !suites.some((s) => s.id === subset.id && scopeKey(s.repo) === evScope);
    update({ evScope, ...(incompatible ? clearSubset : {}) });
  }
  const scopeSelect = <RepoScope suites={suites} scope={scope} change={changeScope} />;
  function openRecord(record) {
    const original = suites.find((s) => s.id === record.suite);
    show({ suite: original, question: original?.cases.find((q) => q.id === record.caseId), record });
  }
  return (
    <>
      {page === "数据集" ? (
        <>
          <div className="bar library-toolbar">
            <div className="catalog-mode">
              {["按数据集", "按仓库"].map((label, i) => (
                <button
                  key={label}
                  aria-pressed={grouped === !!i}
                  onClick={() => update(grouping(!!i), true)}
                >
                  {label}
                </button>
              ))}
            </div>
            {scopeSelect}
            <select aria-label="能力标签" value={tag} onChange={(e) => setTag(e.target.value)}>
              <option value="">全部能力</option>
              {[...new Set(suites.flatMap((s) => s.cases.map(capability)))].map((label) => (
                <option key={label}>{label}</option>
              ))}
            </select>
            <Finder
              value={query}
              change={(evQ) => update({ evQ })}
              placeholder="搜索数据集、样本编号或题面"
            />
            <label>
              <input
                type="checkbox"
                checked={tested}
                onChange={(e) => update({ evTested: e.target.checked ? "1" : "" })}
              />
              仅看有实测的题目
            </label>
            {(filtering || scope) && (
              <button className="link" onClick={reset}>
                清空筛选
              </button>
            )}
          </div>
          {!suite ? (
            <div className="bar">
              <p>没有匹配的数据集</p>
            </div>
          ) : grouped ? (
            <RepositoryGroups
              catalog={catalog}
              filtering={filtering}
              covered={covered}
              openHistory={openHistory}
              open={(id, label) => {
                update({ ...grouping(false), evSuite: id, evTag: label || tag }, true);
              }}
            />
          ) : (
            <div className="catalog">
              <div className="suite-index">
                <small>
                  {catalog.length} 个数据集 · {catalog.reduce((n, s) => n + s.visible.length, 0)} 道
                  {filtering ? "匹配题" : "开发题"}
                </small>
                {catalog.map((s) => (
                  <button key={s.id} aria-pressed={suite.id === s.id} onClick={() => pick(s.id)}>
                    <BookOpen />
                    <strong>{s.id}</strong>
                    <ChevronRight />
                    <small>
                      {repoName(s.repo)} · {s.visible.length} {filtering ? "匹配" : "开发"}
                      {s.hidden && !filtering ? " · " + s.hidden + " 留出" : ""}
                    </small>
                  </button>
                ))}
              </div>
              <select
                aria-label="选择数据集"
                className="suite-picker"
                value={suite.id}
                onChange={(e) => pick(e.target.value)}
              >
                {catalog.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.id} · v{s.version}
                  </option>
                ))}
              </select>
              <section>
                <div className="bar">
                  <strong>{suite.title}</strong>
                  {samples.control}
                  {covered(suite) > 0 && (
                    <button className="link" onClick={() => openHistory(suite)}>
                      查看 {covered(suite)} 条实测 <ChevronRight />
                    </button>
                  )}
                </div>
                <p>
                  {repoName(suite.repo)} · v{suite.version} · {suite.cases.length} 道开发题 · {suite.hidden}{" "}
                  道留出题
                  {covered(suite) > 0 &&
                    " · 有历史实测 " +
                      suite.visible.filter(countFor).length +
                      "/" +
                      suite.visible.length +
                      " 题"}
                  {filtering && " · 匹配 " + suite.visible.length + " 题"}
                </p>
                {suite.visible.length ? (
                  samples.render(suite.visible, (q) => {
                    const count = countFor(q);
                    return [
                      <button className="link sample-title" onClick={() => show({ suite, question: q })}>
                        <strong>{q.id}</strong>
                        <small>{q.prompt.split(/[。；\n]/)[0]}</small>
                      </button>,
                      <button className="link topic" onClick={() => setTag(tag ? "" : capability(q))}>
                        {capability(q)}
                      </button>,
                      <code>{q.recipe}</code>,
                      count ? (
                        <button
                          className="link"
                          onClick={() => show({ suite, question: q, historyOnly: true })}
                        >
                          {count} 条 <ChevronRight />
                        </button>
                      ) : (
                        "—"
                      ),
                    ];
                  })
                ) : (
                  <p>该数据集仅含留出题，不展示题面。</p>
                )}
                <p>来源　tasks/evaluation-suites/{suite.file}</p>
              </section>
            </div>
          )}
        </>
      ) : (
        <>
          <div className="bar">
            {scopeSelect}
            <Finder
              value={term}
              change={(evTerm) => update({ evTerm })}
              placeholder="搜索题目、版本、日期或结论"
            />
            <select
              aria-label="实测预设"
              value={preset}
              onChange={(e) => update({ evPreset: e.target.value })}
            >
              <option value="">全部预设</option>
              {[...new Set(history.map((r) => r.preset))].map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
            {subset && (
              <button onClick={() => update(clearSubset)} aria-label="移除样本范围">
                {subset.id} · {subset.ids.length} 题 ×
              </button>
            )}
            <span>{rows.length} 条实测</span>
            {page === "实测历史" && (
              <>
                {archive.control}
                <MeasuredComparison rows={rows} route={route} />
              </>
            )}
            {(term || preset || scope) && (
              <button
                onClick={() => {
                  update({ evScope: "", evTerm: "", evPreset: "", evDay: "", evShared: "", ...clearSubset });
                }}
              >
                清空筛选
              </button>
            )}
          </div>
          {page === "表现分析" ? (
            <EvaluationAnalysis rows={rows} route={route} />
          ) : (
            <>
              {" "}
              <p>仓库文档摘录 · 每列显示通过项 / 总项和执行耗时。点击题目查看输出 Token 和实测结论。</p>
              {archive.render(rows, (r) => [
                r.date,
                <button className="link sample-title" onClick={() => openRecord(r)}>
                  <strong>
                    {r.caseId}
                    {r.variant && " · " + r.variant}
                  </strong>
                  <small>
                    {r.suite} · {r.version}
                  </small>
                </button>,
                r.preset,
                ...r.scores.map((score) => <Score score={score} />),
              ])}
            </>
          )}
          <p>来源　docs/dev/evaluation-ablation.md · 未连接本机运行账本。</p>
        </>
      )}
      {selection && <CaseDetails selection={selection} close={() => show(null)} />}
    </>
  );
}
