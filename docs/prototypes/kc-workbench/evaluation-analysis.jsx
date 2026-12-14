import React from "react";
import { Grid } from "./shared";
import { groups, numberOf, keyOf } from "./measured-comparison";

const metrics = ["全通过", "平均耗时", "平均输出 Token", "每次全通过耗时"];

function summarize(records, index, metric) {
  const scores = records.map((row) => row.scores[index].split(" · "));
  const completed = scores.filter(([score]) => /^\d+\/\d+$/.test(score));
  const passed = completed.filter(([score]) => {
    const [n, total] = score.split("/");
    return n === total && Number(total) > 0;
  }).length;
  const missing = scores.length - completed.length;
  if (!metric)
    return {
      text: passed + " / " + scores.length,
      detail: missing
        ? missing + " 次未完成"
        : passed === scores.length
          ? "全部通过"
          : completed.length - passed + " 次部分通过",
      value: passed / scores.length,
    };
  const values = scores.map((fields) => numberOf(fields[metric === 2 ? 2 : 1])).filter(Number.isFinite);
  const detail = values.length + " / " + scores.length + " 次有记录";
  if (!values.length || (metric === 3 && (missing || values.length !== scores.length || !passed))) {
    return { text: "—", detail: metric === 3 && !passed ? "无全通过记录" : detail };
  }
  const value = values.reduce((sum, n) => sum + n, 0) / (metric === 3 ? passed : values.length);
  return {
    text: metric === 2 ? Math.round(value).toLocaleString("en-US") : value.toFixed(1) + " s",
    value,
    detail: metric === 3 ? passed + " 次全通过" : detail,
  };
}

/** 按当前筛选范围汇总，每个预设保留自己的题目覆盖数。 */
export function EvaluationAnalysis({ rows, route }) {
  const { params, update, change } = route;
  const metric = Math.max(0, metrics.indexOf(params.evMetric));
  const days = [...new Set(rows.map((row) => row.date))].sort().reverse();
  const day = days.includes(params.evDay) ? params.evDay : "";
  const visible = rows.filter((row) => !day || row.date === day);
  const presets = [...new Set(visible.map((row) => row.preset))];
  const common =
    presets.length < 2
      ? []
      : [...new Map(visible.map((row) => [keyOf(row), row])).values()].filter((question) =>
          presets.every((preset) =>
            visible.some((row) => row.preset === preset && keyOf(row) === keyOf(question)),
          ),
        );
  const selected = common.find((row) => keyOf(row) === params.evShared);
  const matrix = presets.map((preset) => {
    const records = visible.filter(
      (row) => row.preset === preset && (!selected || keyOf(row) === keyOf(selected)),
    );
    return {
      preset,
      count: records.length,
      questions: new Set(records.map(keyOf)).size,
      cells: groups.map((_, i) => summarize(records, i, metric)),
    };
  });
  const max = metric ? Math.max(1, ...matrix.flatMap((row) => row.cells.map((cell) => cell.value ?? 0))) : 1;
  if (!rows.length) return <p>没有符合条件的实测记录，请调整筛选。</p>;
  return (
    <section className="measured-analysis">
      <div className="bar">
        <strong>预设表现</strong>
        {common.length > 0 && (
          <select
            aria-label="共同题目"
            value={selected ? keyOf(selected) : ""}
            onChange={(e) => update({ evShared: e.target.value })}
          >
            <option value="">全部题目</option>
            {common.map((row) => (
              <option key={keyOf(row)} value={keyOf(row)}>
                共同题 · {row.caseId} · {row.version}
              </option>
            ))}
          </select>
        )}
        <div className="catalog-mode">
          {metrics.map((label, i) => (
            <button
              key={label}
              aria-pressed={i === metric}
              onClick={() => update({ evMetric: i ? label : "" })}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <p>
        {day && day + " · "}
        {
          [
            "全通过次数 / 尝试次数。中止计入尝试，部分通过不计为全通过。",
            "按有耗时记录的尝试取平均，包含部分通过。",
            "仅统计已记录的输出 Token，缺失值不计入平均。",
            "全部尝试的总耗时除以全通过次数。存在中止、缺失耗时或没有全通过时不计算。",
          ][metric]
        }{" "}
        {selected ? "正在比较同一版本的共同题。" : presets.length > 1 ? "各预设覆盖的题目可能不同。" : ""}
        点击预设查看原始记录。
      </p>
      <Grid
        heads={["执行预设", ...groups]}
        rows={matrix.map((row) => [
          <button
            className="link sample-title"
            onClick={() =>
              change("实测历史", {
                evPreset: row.preset,
                evTerm: [params.evTerm, day, selected?.caseId, selected?.version, selected?.suite]
                  .filter(Boolean)
                  .join(" "),
              })
            }
          >
            <strong>{row.preset}</strong>
            <small>
              {row.questions} 题 · {row.count} 条实测
            </small>
          </button>,
          ...row.cells.map((cell) => (
            <div className="metric-cell">
              <b>{cell.text}</b>
              <small>{cell.detail}</small>
              <span>{cell.value != null && <i style={{ width: (cell.value / max) * 100 + "%" }} />}</span>
            </div>
          )),
        ])}
      />
      <div className="bar">
        <strong>按日回看</strong>
        {day && (
          <button className="link" onClick={() => update({ evShared: "", evDay: "" })}>
            全部日期
          </button>
        )}
      </div>
      <p>选择日期查看当天的预设表现。各日题目和预设不同，不能据此判断模型进步或退步。</p>
      {days.map((date) => {
        const entries = rows.filter((row) => row.date === date);
        return (
          <button
            className="analysis-day"
            key={date}
            aria-pressed={date === day}
            onClick={() => update({ evShared: "", evDay: date === day ? "" : date })}
          >
            <b>{date}</b>
            <span>
              {new Set(entries.map(keyOf)).size} 题 · {new Set(entries.map((row) => row.preset)).size} 个预设
            </span>
            <small>{entries.length} 条实测</small>
          </button>
        );
      })}
    </section>
  );
}
