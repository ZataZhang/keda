import React from "react";
import { X } from "lucide-react";
import { money, number } from "./task-cost";
import { Grid, usePageState } from "./shared";

export const sum = (rows, key) => rows.reduce((total, t) => total + t[key], 0);
const percent = (part, total) => (total ? ((part / total) * 100).toFixed(1) + "%" : "—");

/** 保留区间中的空白日期，日期输入按日历标签展示。 */
export function IssueLedger({ ledger, range, view }) {
  const [metric, measure] = usePageState("ledger.metric", "cost");
  const [order, sort] = usePageState("ledger.order", "recent");
  const [selection, select] = usePageState("ledger.selection", null);
  const scope = JSON.stringify(range);
  const focus = selection?.scope === scope ? selection : null;
  const format = metric === "cost" ? money : number;
  const total = sum(ledger, metric);
  const maxCost = Math.max(...ledger.map((t) => t.cost), 0);
  const agents = [...new Set(ledger.map((t) => t.agent))].sort().reverse();
  const dates = [];
  for (let stamp = Date.parse(range.start); stamp <= Date.parse(range.end); stamp += 86400000) {
    const date = new Date(stamp).toISOString().slice(0, 10);
    const rows = ledger.filter((t) => t.date === date);
    const parts = agents.map((agent) => ({
      agent,
      value: sum(
        rows.filter((t) => t.agent === agent),
        metric,
      ),
    }));
    dates.push({ date, rows, parts, value: sum(rows, metric) });
  }
  const chart = React.useRef(null);
  const latest = dates.findLastIndex((day) => day.rows.length);
  const target = focus?.key === "date" ? dates.findIndex((day) => day.date === focus.name) : latest;
  React.useLayoutEffect(() => {
    const strip = chart.current;
    const day = strip?.children[target];
    if (!day) return;
    // 只移动图表内部，保留页面返回时的纵向位置。
    const offset = day.getBoundingClientRect().left - strip.getBoundingClientRect().left;
    if (offset < 0 || offset + day.offsetWidth > strip.clientWidth)
      strip.scrollLeft += offset + day.offsetWidth - strip.clientWidth;
  }, [scope, target]);
  const busiest = dates.reduce((best, day) => (day.value > best.value ? day : best));
  const peak = busiest.value || 1;
  const byAgent = agents.map((agent) => {
    const group = ledger.filter((t) => t.agent === agent);
    return { agent, group, value: sum(group, metric) };
  });
  const chosen = (key, name) => focus?.key === key && focus.name === name;
  const toggle = (key, name) => select(chosen(key, name) ? null : { key, name, scope });
  const rows = ledger
    .filter((t) => !focus || t[focus.key] === focus.name)
    .sort((a, b) =>
      order === "recent" ? b.date.localeCompare(a.date) || b.observed - a.observed : b[order] - a[order],
    );
  if (!ledger.length) return <p>没有符合条件的记录</p>;
  return (
    <>
      <div className="usage">
        <section>
          <div className="usage-heading">
            <div className="daily-title">
              <strong>每日用量</strong>
              {busiest.value > 0 && (
                <button
                  className="peak-day"
                  onClick={() => toggle("date", busiest.date)}
                  aria-pressed={chosen("date", busiest.date)}
                >
                  峰值 {busiest.date.slice(5).replace("-", "/")} · {format(busiest.value)}
                </button>
              )}
            </div>
            <div>
              {[
                ["cost", "成本"],
                ["tokens", "Token"],
              ].map(([key, label]) => (
                <button key={key} aria-pressed={metric === key} onClick={() => measure(key)}>
                  {label}
                </button>
              ))}
            </div>
          </div>
          <div className="days" ref={chart}>
            {dates.map(({ date, rows, value, parts }) => (
              <button
                key={date}
                disabled={!rows.length}
                title={[date, ...parts.map(({ agent, value }) => agent + " " + format(value))].join(" · ")}
                aria-label={date + " · " + format(value) + " · " + rows.length + " 项"}
                aria-pressed={chosen("date", date)}
                onClick={() => toggle("date", date)}
              >
                <small>{format(value)}</small>
                <span>
                  {parts.map(({ agent, value }) => {
                    return value > 0 ? (
                      <i
                        key={agent}
                        className={"series-" + agent}
                        style={{
                          height: (value / peak) * 100 + "%",
                          opacity: focus?.key === "agent" && focus.name !== agent ? 0.22 : 1,
                        }}
                      />
                    ) : null;
                  })}
                </span>
                {date.slice(5).replace("-", "/")}
              </button>
            ))}
          </div>
        </section>
        <section>
          <div className="usage-heading">
            <strong>执行器占比</strong>
            <span>{metric === "cost" ? "估算成本" : "总 Token"}</span>
          </div>
          {byAgent.map(({ agent, group, value }) => {
            return (
              <button
                className="agent-share"
                key={agent}
                aria-pressed={chosen("agent", agent)}
                onClick={() => toggle("agent", agent)}
              >
                <i className={"series-" + agent} />
                <strong>{agent}</strong>
                <small>
                  {group.length} 项
                  <span className="agent-average"> · 均值 {format(value / group.length)}</span>
                </small>
                <span>{format(value)}</span>
                <b>{percent(value, total)}</b>
                <div>
                  <i className={"series-" + agent} style={{ width: total ? percent(value, total) : 0 }} />
                </div>
              </button>
            );
          })}
        </section>
      </div>
      <div className="bar ledger-heading">
        <strong>Issue 明细</strong>
        {focus && (
          <button aria-label="清除明细筛选" onClick={() => select(null)}>
            {focus.name}
            <X />
          </button>
        )}
        <span role="status">
          {rows.length} 项 · {format(sum(rows, metric))}
          {metric === "tokens" ? " Token" : ""}
        </span>
        <select aria-label="明细排序" value={order} onChange={(e) => sort(e.target.value)}>
          <option value="recent">日期最新</option>
          <option value="cost">成本最高</option>
          <option value="tokens">Token 最多</option>
        </select>
      </div>
      <Grid
        heads={["任务", "仓库 / Issue", "日期", "执行器", "输入", "输出", "估算成本"]}
        rows={rows.map((t) => [
          <button className="link" onClick={() => view(t)}>
            {t.title}
          </button>,
          t.repo + "#" + t.id,
          t.date,
          t.agent,
          number(t.input),
          number(t.output),
          <span className="issue-amount">
            <i aria-hidden="true" style={{ width: maxCost ? percent(t.cost, maxCost) : 0 }} />
            {money(t.cost)}
          </span>,
        ])}
      />
    </>
  );
}
