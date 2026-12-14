import { useEffect, useState } from "react";

const tabs = { 数据集: "", 实测历史: "history", 表现分析: "analysis", 模拟记录: "simulation" };
const read = () => Object.fromEntries(new URLSearchParams(location.search));

/** 页签与下钻形成历史记录，输入和筛选只修改当前地址。 */
export function useEvaluationRoute() {
  const [params, set] = useState(read);
  useEffect(() => {
    const restore = () => set(read());
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  const page = Object.keys(tabs).find((key) => tabs[key] === params.eval) ?? "数据集";
  function update(changes, push = false) {
    const url = new URL(location.href);
    for (const [key, value] of Object.entries(changes)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    if (url.href === location.href) return;
    const state = push ? { comparison: Boolean(changes.evCompare) } : window.history.state;
    window.history[push ? "pushState" : "replaceState"](state, "", url);
    set(read());
  }
  function change(label, changes = {}) {
    update(
      { eval: tabs[label], evGrouped: params.eval === "repos" ? "1" : params.evGrouped, ...changes },
      label !== page,
    );
  }
  return { page, params, update, change };
}
