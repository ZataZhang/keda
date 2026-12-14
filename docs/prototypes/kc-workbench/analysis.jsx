import { IssueLedger, sum } from "./issue-ledger";
import { estimate, money, number } from "./task-cost";
import { usePageState } from "./shared";
import React, { useState } from "react";
import { tasks, states } from "./samples";
import { matches } from "./task-search";
import { Grid, Tabs, Panel, Repo, Finder, useConsole } from "./shared";

export function Stats() {
  const { rates, inspect, go } = useConsole();
  const [tab, setTab] = usePageState("Stats.tab", "按 Issue"),
    [repo, pick] = usePageState("Stats.repo", ""),
    [query, search] = usePageState("Stats.query", ""),
    [detail, view] = useState(null);
  const [start, from] = usePageState("Stats.start", "2026-12-08"),
    [end, to] = usePageState("Stats.end", "2026-12-15");
  const invalid = !start || !end || end < start || Date.parse(end) - Date.parse(start) >= 365 * 86400000;
  const ledger = tasks
    .map((task, index) => {
      const date = new Date(task.observed - (index % 7) * 86400000).toLocaleDateString("sv-SE");
      const usage = estimate(task, rates);
      return { ...task, date, ...usage, tokens: usage.input + usage.output };
    })
    .filter((t) => t.date >= start && t.date <= end && (!repo || t.repo === repo) && matches(t, query));

  const groups = (key) =>
    Array.from(new Set(ledger.map((t) => t[key])))
      .sort()
      .map((name) => [name, ledger.filter((t) => t[key] === name)]);
  const daily = groups("date");
  const peak = Math.max(...daily.map(([, rows]) => sum(rows, "cost")), 0.0001);
  return (
    <>
      <div className="bar">
        <Repo value={repo} change={pick} />
        <label>
          从<input aria-label="开始日期" type="date" value={start} onChange={(e) => from(e.target.value)} />
        </label>
        <label>
          至<input aria-label="结束日期" type="date" value={end} onChange={(e) => to(e.target.value)} />
        </label>
        <Finder value={query} change={search} placeholder="搜索 Issue 或执行器" />
      </div>
      <Tabs names={["按 Issue", "仓库状态", "用量趋势", "模型与计价"]} current={tab} select={setTab} />
      {invalid ? (
        <p className="s0">请选择有效的起止日期，范围最多 365 天。</p>
      ) : (
        <>
          <div className="totals">
            {[
              ["估算成本", money(sum(ledger, "cost"))],
              ["输入 Token", number(sum(ledger, "input"))],
              ["输出 Token", number(sum(ledger, "output"))],
              ["Issue", ledger.length],
            ].map(([key, n]) => (
              <div key={key}>
                {key}
                <b>{n}</b>
              </div>
            ))}
          </div>
          {tab === "按 Issue" && (
            <IssueLedger ledger={ledger} view={view} range={{ start, end, repo, query }} />
          )}
          {tab === "仓库状态" && (
            <Grid
              heads={["仓库", ...states, "估算成本"]}
              rows={groups("repo").map(([name, rows]) => [
                <button
                  className="link"
                  onClick={() => {
                    pick(name);
                    setTab("按 Issue");
                  }}
                >
                  {name}
                </button>,
                ...states.map((_, i) => rows.filter((t) => t.state === i).length),
                money(sum(rows, "cost")),
              ])}
            />
          )}
          {tab === "用量趋势" && (
            <>
              {daily.length ? (
                daily.map(([date, rows]) => (
                  <div className="timeline" key={date}>
                    <code>{date}</code>
                    <div className="segments">
                      <i style={{ width: (sum(rows, "cost") / peak) * 100 + "%" }} />
                    </div>
                    <code>{money(sum(rows, "cost"))}</code>
                  </div>
                ))
              ) : (
                <p>没有符合条件的记录</p>
              )}
            </>
          )}
          {tab === "模型与计价" && (
            <>
              <Grid
                heads={["执行器", "输入 / 百万 Token", "输出 / 百万 Token", "估算成本"]}
                rows={groups("agent").map(([name, rows]) => [
                  name,
                  ...rates[name].map(money),
                  money(sum(rows, "cost")),
                ])}
              />
              <button className="link" onClick={() => go("settings", "成本估算")}>
                在设置中调整估算单价 →
              </button>
            </>
          )}
          <p>示例费用以美元计。总额按原始金额相加后保留三位小数，可能与各行显示值之和略有差异。</p>
        </>
      )}
      {detail && (
        <Panel title={detail.repo + "#" + detail.id} close={() => view(null)}>
          <h2>{detail.title}</h2>
          <Grid
            heads={["类型", "Token", "估算成本"]}
            rows={["输入", "输出"].map((label, i) => {
              const count = i ? detail.output : detail.input;
              return [label, number(count), money(i ? detail.outputCost : detail.inputCost)];
            })}
          />
          <button className="primary" onClick={() => inspect(detail.id)}>
            查看执行过程
          </button>
        </Panel>
      )}
    </>
  );
}
