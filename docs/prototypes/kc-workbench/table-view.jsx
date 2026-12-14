import React, { useState } from "react";
import { Settings2 } from "lucide-react";
import { Grid, Panel } from "./shared";
import { usePreference } from "./views";

/** 只按调用方提供的原始字段排序，保留题目等标识列。 */
export function useTableView(name, heads, required, sorters) {
  const [hidden, hide] = usePreference("columns." + name, []);
  const [opened, open] = useState(false);
  const [sort, order] = usePreference("sort." + name, "");
  const visible = heads.map((_, index) => index).filter((i) => i === required || !hidden.includes(heads[i]));
  const control = (
    <>
      <select aria-label="表格排序" value={sort} onChange={(e) => order(e.target.value)}>
        <option value="">默认顺序</option>
        {Object.keys(sorters).map((key) => (
          <option key={key}>{key}</option>
        ))}
      </select>

      <button onClick={() => open(true)}>
        <Settings2 />
        显示列
      </button>
      {opened && (
        <Panel title="显示列" close={() => open(false)}>
          {heads.map((head, i) => (
            <label key={head} className="table-choice">
              <input
                type="checkbox"
                disabled={i === required}
                checked={visible.includes(i)}
                onChange={(e) =>
                  hide(e.target.checked ? hidden.filter((key) => key !== head) : [...hidden, head])
                }
              />
              {head}
            </label>
          ))}
          <button onClick={() => hide([])}>恢复全部列</button>
        </Panel>
      )}
    </>
  );
  function render(rows, cells) {
    const sorted = Object.hasOwn(sorters, sort) ? [...rows].sort(sorters[sort]) : rows;
    return (
      <Grid
        heads={visible.map((i) => heads[i])}
        rows={sorted.map((row) => {
          const values = cells(row);
          return visible.map((i) => values[i]);
        })}
      />
    );
  }
  return { control, render };
}
