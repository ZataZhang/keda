import React, { useState } from "react";
import { ChartNoAxesColumn } from "lucide-react";
import { Panel } from "./shared";

export const groups = ["原生", "Keda 关闭审查", "Keda 开启审查"];
const metrics = ["执行耗时", "输出 Token"];
export const keyOf = (row) => [row.suite, row.version, row.caseId].join("/");
export const numberOf = (value) => Number(value?.replace(/,|s$/g, ""));

/** 仅对比当前可见的同题同版本记录，所有组共享同一个刻度。 */
export function MeasuredComparison({ rows, route }) {
  const selected = route.params.evCompare;
  const pick = (evCompare) => route.update({ evCompare }, !selected);
  function close() {
    if (window.history.state?.comparison) window.history.back();
    else pick("");
  }
  const [metric, choose] = useState(0);
  const sets = new Map();
  for (const row of rows) {
    const key = keyOf(row);
    if (!sets.has(key)) sets.set(key, []);
    sets.get(key).push(row);
  }
  const comparable = [...sets.values()].filter((set) => set.length > 1);
  if (!comparable.length) return null;
  const current = comparable.find((set) => keyOf(set[0]) === selected) ?? comparable[0];
  const series = groups.map((label, index) =>
    current.map((row) => {
      const fields = row.scores[index].split(" · ");
      const value = fields[metric + 1];
      return { label: row.variant || row.preset, passed: fields[0], value, amount: numberOf(value) };
    }),
  );
  const max = Math.max(1, ...series.flat().map((r) => (Number.isFinite(r.amount) ? r.amount : 0)));
  const first = current[0];
  return (
    <>
      <button onClick={() => pick(keyOf(first))}>
        <ChartNoAxesColumn />
        同题对比
      </button>
      {selected === keyOf(first) && (
        <Panel title="同题对比" close={close}>
          <section className="measured-compare">
            <select aria-label="对比题目" value={keyOf(first)} onChange={(e) => pick(e.target.value)}>
              {comparable.map(([row, ...others]) => (
                <option key={keyOf(row)} value={keyOf(row)}>
                  {row.caseId} · {others.length + 1} 条
                </option>
              ))}
            </select>
            <p>
              {first.suite} · {first.version} · {first.date}
              {first.variant && " · " + first.preset}
            </p>
            <div className="catalog-mode">
              {metrics.map((name, i) => (
                <button key={name} aria-pressed={metric === i} onClick={() => choose(i)}>
                  {name}
                </button>
              ))}
            </div>
            {series.map((records, index) => (
              <section key={groups[index]}>
                <strong>{groups[index]}</strong>
                {records.map(({ label, passed, value, amount }) => (
                  <div className="compare-line" key={label}>
                    <span>{label}</span>
                    <small>{passed}</small>
                    <b>{value || "—"}</b>
                    {Number.isFinite(amount) && <i style={{ width: (100 * amount) / max + "%" }} />}
                  </div>
                ))}
              </section>
            ))}
            {!series.flat().some((r) => Number.isFinite(r.amount)) && (
              <p>这组记录没有提供{metrics[metric]}。</p>
            )}
            <p>各组共用刻度。中止或未记录的指标不绘制条形。单次实测仅供参考。</p>
          </section>
        </Panel>
      )}
    </>
  );
}
