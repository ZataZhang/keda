import React, { useState, useLayoutEffect, useRef } from "react";
import {
  FIELD_LABELS,
  RuntimeColumnSettings,
  useRuntimeColumnLayout,
} from "@/components/dashboard/runtime-column-layout";
import { useRuntimeColumnWidths } from "@/components/dashboard/runtime-column-widths";
import { runtimeTaskOrigin, extractLoopId } from "@/lib/runtime-task";
import { formatLocalDateTime } from "@/lib/utils";

const sources = ["全部来源", "Issue", "PRD", "Loop"];
const labelsById = {
  599: ["source/prd"],
  612: ["loop/sync"],
  607: ["source/prd"],
  601: ["loop/checkpoint"],
  596: ["source/prd"],
};
const clock = new Date("2026-12-14T09:30:00Z").getTime();
const widthsByField = {
  status: 120,
  origin: 113,
  title: 234,
  phase: 93,
  outcome: 82,
  machine: 95,
  agent: 105,
  duration: 87,
  started: 165,
  labels: 110,
  links: 95,
  time: 165,
};

/** 构造供两种视图共用的本地任务样例。 */
export function metadata(id) {
  const labels = labelsById[id] ?? [];
  const repo = [604, 596].includes(id) ? "api" : "keda";
  const loop = extractLoopId(labels);
  return { repo, labels, loop, origin: runtimeTaskOrigin({ labels }), observed: clock - (613 - id) * 63000 };
}

export function Source({ value, change }) {
  return (
    <select aria-label="按任务来源筛选" value={value} onChange={(e) => change(e.target.value)}>
      {sources.map((name, i) => (
        <option key={name} value={i ? name : ""}>
          {name}
        </option>
      ))}
    </select>
  );
}

export function TaskTable({
  tasks,
  highlight,
  current,
  states,
  phases,
  duration,
  filter,
  choose,
  origin,
  setOrigin,
  open,
  sort,
  order,
  direction,
  reverse,
  fit,
  toggle,
}) {
  const { layout, save, groups } = useRuntimeColumnLayout();
  const { widths, startResize, changeWidth, resetWidths } = useRuntimeColumnWidths();
  const holder = useRef(null);
  const [space, measure] = useState(1500);
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width) measure(entry.contentRect.width);
    });
    observer.observe(holder.current);
    return () => observer.disconnect();
  }, []);

  // 按可用宽度合并相邻语义字段，保留手动排列与列宽。
  const fitted = groups.map((group) => [...group]);
  const size = (fields) => widths[fields.join("+")] ?? Math.max(...fields.map((f) => widthsByField[f]));
  if (fit) {
    for (const [anchor, extra] of [
      ["time", "started"],
      ["agent", "machine"],
      ["phase", "outcome"],
      ["origin", "labels"],
      ["title", "links"],
      ["agent", "duration"],
      ["status", "phase"],
      ["title", "time"],
    ]) {
      if (fitted.reduce((sum, col) => sum + size(col), 0) <= space) break;
      const base = fitted.find((g) => g.includes(anchor));
      const pos = fitted.findIndex((g) => g.length === 1 && g[0] === extra);
      if (
        !base ||
        pos < 0 ||
        widths[extra] ||
        widths[base.join("+")] ||
        base.some((field) => layout.find((l) => l.field === field)?.stacked)
      )
        continue;
      base.push(extra);
      fitted.splice(pos, 1);
    }
  }
  const columns = fitted.map((fields) => {
    const key = fields.join("+");
    return { fields, key, width: size(fields) };
  });
  const headers = {
    origin: <Source value={origin} change={setOrigin} />,
    status: (
      <select aria-label="按状态筛选任务" value={filter} onChange={(e) => choose(+e.target.value)}>
        {["活动", "全部状态", ...states].map((name, i) => (
          <option key={name} value={i - 2}>
            {name}
          </option>
        ))}
      </select>
    ),
  };
  return (
    <>
      <div className="table-tools">
        <span>{tasks.length} 项任务</span>
        <select
          aria-label="任务排序字段"
          value={sort}
          onChange={(e) => {
            order(e.target.value);
            reverse(e.target.value === "observed" ? -1 : 1);
          }}
        >
          <option value="state">状态</option>
          <option value="origin">来源</option>
          <option value="title">标题</option>
          <option value="observed">最近时间</option>
        </select>
        <button onClick={() => reverse(-direction)}>{direction === 1 ? "升序 ↑" : "降序 ↓"}</button>
        <button title="切换自动合列与原始列布局" aria-pressed={fit} onClick={() => toggle(!fit)}>
          {fit ? "自适应" : "原始列"}
        </button>
        <RuntimeColumnSettings layout={layout} save={save} onResetLayout={resetWidths} />
      </div>
      <div className="gridbox" ref={holder}>
        <table style={{ width: columns.reduce((sum, col) => sum + col.width, 0) }}>
          <thead>
            <tr>
              {columns.map(({ fields, key, width }) => (
                <th key={key} className={fields.includes("title") ? "pin" : ""} style={{ width }}>
                  {fields.map((field) => (
                    <div key={field}>{headers[field] ?? FIELD_LABELS[field]}</div>
                  ))}
                  <span
                    role="separator"
                    aria-label={"调整" + fields.map((f) => FIELD_LABELS[f]).join("、") + "列宽"}
                    tabIndex={0}
                    aria-orientation="vertical"
                    aria-valuenow={width}
                    aria-valuemin={64}
                    aria-valuemax={1600}
                    onPointerDown={(e) => startResize(e, key)}
                    onDoubleClick={() => changeWidth(key, Math.max(...fields.map((f) => widthsByField[f])))}
                    onKeyDown={(e) => {
                      if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
                        e.preventDefault();
                        changeWidth(key, width + (e.key === "ArrowLeft" ? -12 : 12));
                      }
                    }}
                  />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tasks.map(
              ({ id, Icon, state, title, repo, origin, agent, total, loop, times, observed, labels }) => {
                const cells = {
                  status: (
                    <span className={"s" + state}>
                      <Icon />
                      {states[state]}
                    </span>
                  ),
                  origin: loop ? "Loop · " + loop : origin,
                  title: (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        open(id, true);
                      }}
                    >
                      {highlight(title)}
                    </button>
                  ),
                  phase: phases[times.length - 1],
                  outcome: ["失败", "—", "—", "成功"][state],
                  machine: "本机",
                  agent,
                  duration: duration(total),
                  started: formatLocalDateTime(new Date(observed - total * 1000).toISOString()),
                  labels: labels.join(" ") || "—",
                  links: repo + "#" + id,
                  time: formatLocalDateTime(new Date(observed).toISOString()),
                };
                return (
                  <tr key={id} data-task={id} aria-current={current === id} onClick={() => open(id)}>
                    {columns.map(({ fields, key }) => (
                      <td key={key} className={fields.includes("title") ? "pin" : ""}>
                        {fields.map((field) => (
                          <div
                            key={field}
                            data-col={field}
                            data-label={FIELD_LABELS[field]}
                            title={typeof cells[field] === "string" ? cells[field] : title}
                          >
                            {highlight(cells[field])}
                          </div>
                        ))}
                      </td>
                    ))}
                  </tr>
                );
              },
            )}
          </tbody>
        </table>
      </div>
    </>
  );
}
