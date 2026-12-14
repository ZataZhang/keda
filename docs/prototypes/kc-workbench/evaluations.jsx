import { useEvaluationRoute } from "./evaluation-route";
import React, { useState } from "react";
import { CircleCheck, CircleAlert, RotateCcw, ArrowUpRight } from "lucide-react";
import { EvaluationLibrary } from "./evaluation-library";
import { Tabs, Grid, Panel, Finder, useConsole, usePageState } from "./shared";
import { estimate, money } from "./task-cost";
import { Button } from "@/components/ui/button";

const suites = {
  "runner-recovery": [
    { title: "恢复后停止重复检查", expected: "恢复后仅执行一次检查", observed: "恢复后再次执行了检查" },
    { title: "接管后停止写入", expected: "接管后无新增写入", observed: "接管后仍有一次状态写入" },
  ],
  delivery: [
    { title: "核对证据提交", expected: "证据版本与提交一致", observed: "证据仍指向上次提交" },
    { title: "识别过期证据", expected: "提交更新后要求重新校验", observed: "接受了旧版本的校验证据" },
  ],
};

/** 只计算示例用量。重跑沿用原候选、题目和价格，保留原运行结果。 */
function summarize(run) {
  const complete = run.status === "已完成";
  const results = run.candidates.map((agent) => {
    const cases = suites[run.suite].flatMap((question, index) => {
      if (run.only !== undefined && run.only !== index) return [];
      const missed =
        (agent === "Claude" && index === 1) || (agent === "Codex" && index === 0 && run.missedFirstCheck);
      const failed = complete && missed ? 1 : 0;
      const { cost } = estimate(
        { agent, total: (agent === "Claude" ? 74 : 86) + index * 24 + (run.extraSeconds ?? 0) },
        run.rates,
      );
      return [{ ...question, index, agent, failed, cost: cost * run.repeat }];
    });
    const total = cases.length * run.repeat;
    const failed = cases.reduce((acc, q) => acc + q.failed, 0);
    return {
      agent,
      cases,
      total,
      failed,
      passed: complete ? total - failed : 0,
      cost: cases.reduce((acc, q) => acc + q.cost, 0),
    };
  });
  const sum = (key) => results.reduce((acc, r) => acc + r[key], 0);
  return {
    ...run,
    results,
    complete,
    total: sum("total"),
    passed: sum("passed"),
    cost: sum("cost"),
    failed: sum("failed"),
  };
}

/** 只有相同条件的完整运行才可作为基线，价格变化单独提示。 */
function Comparison({ run, history, inspect }) {
  if (run.parent || !run.complete) return null;
  const previous = history.find(
    (r) =>
      r.id < run.id &&
      r.complete &&
      !r.parent &&
      r.suite === run.suite &&
      r.repeat === run.repeat &&
      r.judge === run.judge &&
      r.candidates.length === run.candidates.length &&
      r.candidates.every((a) => run.candidates.includes(a)),
  );
  if (!previous) return <p>暂无同配置的历史运行。</p>;
  const delta = run.passed - previous.passed;
  const changed = run.candidates.some((a) => run.rates[a].some((rate, i) => rate !== previous.rates[a][i]));
  const diff = run.cost - previous.cost;
  return (
    <div className="run-baseline">
      <button className="link" onClick={() => inspect(previous.id)}>
        对比 Run #{previous.id} ↗
      </button>
      <span>{delta === 0 ? "通过数持平" : "通过数 " + (delta > 0 ? "+" : "") + delta}</span>
      <span>
        {changed
          ? "单价已变，费用不可直接比较"
          : Math.abs(diff) < 0.0005
            ? "费用持平"
            : "费用 " + (diff > 0 ? "+" : "−") + money(Math.abs(diff))}
      </span>
    </div>
  );
}

function EvaluationPanel({ run, close, execute, retry }) {
  const [preview, review] = useState(false),
    [failures, filter] = useState(false);
  const cases = run.results.flatMap((r) => r.cases);
  return (
    <Panel title={"Run #" + run.id} close={close}>
      <h2>{run.suite}</h2>
      <p>
        {run.status} · {run.total} 次执行 · 估算 {money(run.cost)}
      </p>
      {run.parent && <p>重跑自 Run #{run.parent} · 沿用原运行配置</p>}
      <details className="run-config">
        <summary>创建时配置与单价</summary>
        <p>
          每题 {run.repeat} 次 · {run.judge ? "评审预设 " + run.names[run.judge] : "仅确定性检查"}
        </p>
        {run.candidates.map((a) => (
          <p key={a}>
            {run.names[a]}（{a}） · 输入 {money(run.rates[a][0])} / 输出 {money(run.rates[a][1])}
          </p>
        ))}
        <p>美元 / 百万 Token · 示例用量</p>
      </details>
      <div className="bar">
        <strong>逐题检查</strong>
        {run.failed > 0 && (
          <label>
            <input type="checkbox" checked={failures} onChange={(e) => filter(e.target.checked)} />
            仅看未通过
          </label>
        )}
      </div>
      {cases
        .filter((q) => !failures || q.failed)
        .map((q) => (
          <div className="check-case" key={q.agent + q.index}>
            <div>
              <strong>{q.title}</strong>
              <span className={run.complete ? (q.failed ? "s0" : "s3") : ""}>
                {run.complete ? run.repeat - q.failed + " / " + run.repeat + " 通过" : "待执行"}
              </span>
            </div>
            <p>
              {run.names[q.agent]} · {money(q.cost)}
            </p>
            {q.failed > 0 && (
              <>
                <p>预期　{q.expected}</p>
                <p className="s0">
                  第 {run.repeat} 次　{q.observed}
                </p>
                <button className="link" onClick={() => retry(q)}>
                  <RotateCcw />
                  重跑未通过项
                </button>
              </>
            )}
          </div>
        ))}
      {!run.complete ? (
        <button className="primary" onClick={execute}>
          模拟执行
        </button>
      ) : (
        run.judge && <button onClick={() => review(!preview)}>{preview ? "收起预览" : "预览评审内容"}</button>
      )}
      {preview && (
        <>
          <pre>
            {JSON.stringify(
              {
                judge: run.judge,
                suite: run.suite,
                cases: [...new Set(cases.map((q) => q.title))],
                candidates: run.candidates,
                repeat: run.repeat,
              },
              null,
              2,
            )}
          </pre>
          <p>仅展示示例字段，没有发送请求。</p>
        </>
      )}
    </Panel>
  );
}

export function Evaluations({ request }) {
  const { runs, setRuns, agents, rates, go } = useConsole();
  const route = useEvaluationRoute();
  const { page, change } = route;
  const [creating, compose] = useState(false);
  const [suite, select] = usePageState("eval.suite", "runner-recovery"),
    [candidates, setCandidates] = usePageState("eval.candidates", ["Codex"]),
    [repeat, count] = usePageState("eval.repeat", 2),
    [judge, choose] = usePageState("eval.judge", "Claude"),
    [selected, pick] = usePageState("eval.run", 17),
    [query, search] = usePageState("eval.query", ""),
    [status, filter] = usePageState("eval.status", "全部"),
    [opened, show] = useState(false);
  const history = runs.map(summarize);
  const run = history.find((r) => r.id === selected) ?? history[0];
  const plan = { suite, candidates, repeat, judge, rates, names: agents };
  const forecast = summarize(plan);
  const visible = history.filter(
    (r) =>
      (status === "全部" || r.status === status || (status === "有未通过项" && r.failed)) &&
      ["Run #" + r.id, r.suite, ...r.candidates, ...r.candidates.map((a) => r.names[a])]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  React.useEffect(() => {
    if (typeof request?.term === "number") inspect(request.term);
    else if (request?.term === "预设") {
      change("模拟记录");
      compose(true);
    } else if (request?.term) change(request.term);
  }, [request]);
  function inspect(id) {
    compose(false);
    change("模拟记录");
    pick(id);
    show(true);
  }
  function create(config) {
    const id = runs[0].id + 1;
    setRuns([{ ...config, id, status: "待执行" }, ...runs]);
    inspect(id);
    search("");
    filter("全部");
  }
  return (
    <>
      <div className="library-nav">
        <Tabs names={["数据集", "实测历史", "表现分析", "模拟记录"]} current={page} select={change} />
        <button onClick={() => compose(true)}>手动创建</button>
      </div>
      {creating && (
        <Panel title="手动创建示例评测" close={() => compose(false)}>
          <div className="manual-eval">
            <div className="bar">
              <strong>仅限模拟题库</strong>
              <button className="link" onClick={() => go("settings", "Agent 管理")}>
                管理预设 ↗
              </button>
            </div>
            <div className="eval-form">
              <label>
                评测集
                <select aria-label="评测集" value={suite} onChange={(e) => select(e.target.value)}>
                  {Object.keys(suites).map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </label>
              <label>
                重复次数
                <select aria-label="重复次数" value={repeat} onChange={(e) => count(+e.target.value)}>
                  {[1, 2, 3, 5].map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
            </div>
            <div className="bar">
              执行预设
              {Object.entries(agents).map(([key, name]) => (
                <label key={key}>
                  <input
                    type="checkbox"
                    checked={candidates.includes(key)}
                    onChange={(e) =>
                      setCandidates(
                        e.target.checked ? [...candidates, key] : candidates.filter((c) => c !== key),
                      )
                    }
                  />
                  {name}
                </label>
              ))}
            </div>
            <label>
              评审预设　
              <select aria-label="评审预设" value={judge} onChange={(e) => choose(e.target.value)}>
                <option value="">仅确定性检查</option>
                {Object.keys(agents).map((a) => (
                  <option key={a} value={a}>
                    {agents[a]}
                  </option>
                ))}
              </select>
            </label>
            <details>
              <summary>查看题目 · {suites[suite].length} 题已校准</summary>
              {suites[suite].map((q) => (
                <p key={q.title}>{q.title}</p>
              ))}
            </details>
            <div className="bar">
              <span>
                预计 {forecast.total} 次 · {money(forecast.cost)}
              </span>
              <Button className="primary" disabled={!candidates.length} onClick={() => create(plan)}>
                创建 run
              </Button>
            </div>
            <p>创建后需单独模拟执行，不调用模型或外发数据。</p>
          </div>
        </Panel>
      )}
      {page !== "模拟记录" ? (
        <EvaluationLibrary route={route} />
      ) : (
        <>
          <div className="evaluation-workspace">
            <section>
              <div className="bar">
                <strong>结果对比</strong>
                <select aria-label="对比结果" value={run.id} onChange={(e) => pick(+e.target.value)}>
                  {history.map((r) => (
                    <option key={r.id} value={r.id}>
                      Run #{r.id} · {r.suite}
                    </option>
                  ))}
                </select>
              </div>
              <div className="evaluation-summary">
                <div>
                  <small>检查通过</small>
                  <b>{run.complete ? run.passed + " / " + run.total : "待执行"}</b>
                </div>
                <div>
                  <small>估算总成本</small>
                  <b>{money(run.cost)}</b>
                </div>
                <div>
                  <small>每次通过成本</small>
                  <b>{run.passed ? money(run.cost / run.passed) : "—"}</b>
                </div>
              </div>
              {run.results.map((r) => (
                <div key={r.agent} className="candidate">
                  <strong>{run.names[r.agent]}</strong>
                  <div className="score-bar">
                    {Array.from({ length: r.total }, (_, i) => (
                      <i
                        key={i}
                        data-outcome={!run.complete ? "pending" : i < r.passed ? "passed" : "failed"}
                      />
                    ))}
                  </div>
                  <span>{run.complete ? r.passed + " / " + r.total : "待执行"}</span>
                  <code>{money(r.cost)}</code>
                </div>
              ))}
              <Comparison run={run} history={history} inspect={inspect} />
              <div className="bar result-actions">
                <button className="link" onClick={() => show(true)}>
                  {run.failed ? (
                    <>
                      <CircleAlert className="s0" />
                      {run.failed} 次未通过，查看原因
                    </>
                  ) : (
                    <>{run.complete && <CircleCheck className="s3" />}查看运行详情</>
                  )}
                  <ArrowUpRight />
                </button>
                <button
                  onClick={() => {
                    compose(true);
                    select(run.suite);
                    setCandidates(run.candidates);
                    count(run.repeat);
                    choose(run.judge);
                  }}
                >
                  {run.parent ? "复用整套配置" : "复用配置"}
                </button>
              </div>
              <p>通过成本包含未通过的开销。用量为示例，按创建时单价估算，不含评审。</p>
            </section>
          </div>
          <div className="bar">
            <strong>运行历史</strong>
            <Finder value={query} change={search} placeholder="搜索编号、评测集或执行预设" />
            <select aria-label="运行状态" value={status} onChange={(e) => filter(e.target.value)}>
              {["全部", "有未通过项", "待执行", "已完成"].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </div>
          <Grid
            heads={["运行", "评测集", "状态", "执行 / 评审", "检查通过", "估算成本"]}
            rows={visible.map((r) => [
              <button className="link" onClick={() => inspect(r.id)}>
                Run #{r.id}
              </button>,
              r.parent ? r.suite + " · 重跑 #" + r.parent : r.suite,
              r.status,
              r.candidates.map((a) => r.names[a]).join(" + ") + " / " + (r.names[r.judge] || "—"),
              <span className={r.failed ? "s0" : ""}>{r.complete ? r.passed + " / " + r.total : "—"}</span>,
              money(r.cost),
            ])}
          />
          {!visible.length && (
            <button
              onClick={() => {
                search("");
                filter("全部");
              }}
            >
              清空筛选
            </button>
          )}
        </>
      )}
      {opened && (
        <EvaluationPanel
          key={run.id}
          run={run}
          close={() => show(false)}
          execute={() => setRuns(runs.map((r) => (r.id === run.id ? { ...r, status: "已完成" } : r)))}
          retry={(q) =>
            create({
              suite: run.suite,
              judge: run.judge,
              names: run.names,
              rates: run.rates,
              only: q.index,
              parent: run.id,
              candidates: [q.agent],
              repeat: 1,
            })
          }
        />
      )}
    </>
  );
}
