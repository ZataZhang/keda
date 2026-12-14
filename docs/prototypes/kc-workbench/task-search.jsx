import React from "react";
import { Search, X } from "lucide-react";

/** 空格分隔多个条件，同一个词只参与一次匹配。 */
export function searchTerms(query) {
  return [
    ...new Map(
      query
        .trim()
        .split(/\s+/)
        .filter(Boolean)
        .map((word) => [word.toLowerCase(), word]),
    ).values(),
  ];
}

/** 支持跨字段匹配，保留已有的仓库别名和 Loop 写法。 */
export function matches(task, query) {
  const { repo, id, title, loop, agent, origin, labels = [], sha } = task;
  const fields = [
    repo + "#" + id,
    repo === "api" ? "API 服务" : "KedaCode",
    title,
    loop,
    agent,
    origin,
    ...labels,
  ]
    .join(" ")
    .toLowerCase();
  return searchTerms(query).every(
    (word) =>
      fields.includes(word.toLowerCase()) || (word.length >= 4 && sha?.startsWith(word.toLowerCase())),
  );
}

/** 只标记字面文本，按长度优先展示重叠命中。 */
export function useHighlight(query) {
  const pattern = React.useMemo(() => {
    const words = searchTerms(query).sort((a, b) => b.length - a.length);
    return words.length
      ? new RegExp(
          "(" + words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")",
          "ig",
        )
      : null;
  }, [query]);
  return (value) =>
    pattern && typeof value === "string"
      ? value.split(pattern).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part))
      : value;
}

export function filterTasks(tasks, { filter, origin, query }) {
  return tasks.filter(
    (t) =>
      (filter === -1 || filter === t.state || (filter === -2 && t.state !== 3)) &&
      (!origin || origin === t.origin) &&
      matches(t, query),
  );
}

/** 用同一套筛选规则计算移除单个条件后的实际任务数。 */
export function SearchRefinements({ tasks, states, criteria, apply, empty }) {
  const { filter, origin, query } = criteria;
  const words = searchTerms(query);
  const options = words.map((word, i) => ({
    label: word,
    patch: { query: words.filter((_, j) => j !== i).join(" ") },
  }));
  if (origin) options.push({ label: "来源 · " + origin, patch: { origin: "" } });
  if (filter !== -1) options.push({ label: filter === -2 ? "活动" : states[filter], patch: { filter: -1 } });
  if (!empty && options.length < 2 && !origin && filter === -1) return null;
  const reset = (
    <button className="clear-criteria" onClick={() => apply({ filter: -1, origin: "", query: "" })}>
      清空筛选
    </button>
  );
  const choices = options.map(({ label, patch }, i) => {
    const next = { ...criteria, ...patch };
    const count = empty ? filterTasks(tasks, next).length : 0;
    if (empty && (!count || options.length === 1)) return null;
    return (
      <button key={i} title={"移除「" + label + "」"} onClick={() => apply(next)}>
        {empty ? "移除" : null}
        <span>{label}</span>
        {empty ? <b>{count} 项</b> : <X />}
      </button>
    );
  });
  if (!empty)
    return (
      <div className="criteria">
        {choices}
        {reset}
      </div>
    );
  return (
    <div className="search-empty">
      <Search />
      <strong role="status">没有匹配的任务</strong>
      <p>
        {choices.some(Boolean)
          ? "去掉一个条件，保留其他筛选"
          : "试试仓库名、任务编号或执行器，用空格组合关键词"}
      </p>
      <div className="criteria">
        {choices}
        {reset}
      </div>
    </div>
  );
}
