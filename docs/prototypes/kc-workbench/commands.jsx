import React, { useEffect, useRef, useState } from "react";
import { Search, ArrowUpRight, Terminal, History, GitBranch, FileText, Moon } from "lucide-react";
import { tasks } from "./samples";
import { matches } from "./task-search";
import { useConsole } from "./shared";

export function Commands({ pages, close, go }) {
  const { inspect, repos, theme, dark, queue, recent, runs } = useConsole();
  const [query, search] = useState(""),
    [index, highlight] = useState(0);
  const modal = useRef(null);
  const needle = query.trim().toLowerCase();
  const results = [];
  function add(label, kind, Icon, action, match = false) {
    if (match || (label + " " + kind).toLowerCase().includes(needle))
      results.push({ label, kind, Icon, action });
  }

  if (!needle)
    for (const id of recent) {
      const task = tasks.find((t) => t.id === id);
      if (task) add("#" + id + " " + task.title, "最近打开", History, () => inspect(task.id, 0));
    }
  for (const [key, [label, Icon]] of Object.entries(pages))
    add(label, "页面", Icon, () => go(key), key.includes(needle));
  add(dark ? "切换浅色" : "切换深色", "操作", Moon, () => theme(!dark));
  add("切换到表格", "操作", FileText, () => go("dashboard", "table"));
  add("切换到分栏", "操作", FileText, () => go("dashboard", "split"));
  add("筛选待我处理", "操作", FileText, () => go("dashboard", "attention"));
  add("一句话建 Issue", "操作", FileText, () => go("backlog", "create"));
  add("浏览评测数据集", "模型评测", FileText, () => go("evaluations", "数据集"));
  add("查看实测历史", "模型评测", FileText, () => go("evaluations", "实测历史"));
  add("调整估算单价", "设置", FileText, () => go("settings", "成本估算"));
  add("管理执行预设", "设置", FileText, () => go("settings", "Agent 管理"));
  for (const run of runs)
    add("Run #" + run.id + " · " + run.suite, "模型评测", FileText, () => go("evaluations", run.id));
  for (const repo of repos) add(repo, "仓库", GitBranch, () => go("repositories", repo));
  for (const task of [...tasks, ...queue]) {
    const label = task.repo + "#" + task.id + " " + task.title;
    const match = matches(task, needle);
    add(
      label,
      task.draft ? "草稿" : task.origin,
      FileText,
      () => (task.draft ? go("backlog", "#" + task.id) : inspect(task.id, 0)),
      match,
    );
    if (!task.draft)
      add(
        "日志 · " + label,
        "执行日志",
        Terminal,
        () => inspect(task.id, 1),
        match || (matches(task, needle.replace(/日志|logs?/g, "").trim()) && /日志|logs?/.test(needle)),
      );
  }
  useEffect(() => {
    const node = modal.current;
    node.showModal();
    node.querySelector("input").focus();
    return () => node.close();
  }, []);
  useEffect(() => {
    modal.current.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [index, query]);
  function run(result) {
    if (result) {
      result.action();
      close();
    }
  }
  return (
    <dialog
      className="commands"
      ref={modal}
      aria-label="全局命令"
      onCancel={close}
      onClick={(e) => {
        if (e.target === modal.current) close();
      }}
    >
      <div>
        <label>
          <Search />
          <input
            placeholder="搜索任务、仓库、页面或日志"
            aria-label="全局搜索"
            value={query}
            onChange={(e) => {
              search(e.target.value);
              highlight(0);
            }}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing || !results.length) return;
              if (e.key === "Enter") run(results[index]);
              if (["ArrowUp", "ArrowDown"].includes(e.key)) {
                e.preventDefault();
                highlight((index + results.length + (e.key === "ArrowDown" ? 1 : -1)) % results.length);
              }
            }}
          />
          <button onClick={close}>Esc</button>
        </label>
        <div className="results" role="listbox" aria-label="匹配的命令">
          {results.map(({ label, kind, Icon, action }, i) => (
            <button
              key={kind + label}
              role="option"
              aria-selected={i === index}
              onClick={() => run({ action })}
            >
              <Icon />
              <span>{label}</span>
              <small>{kind}</small>
              <ArrowUpRight />
            </button>
          ))}
          {!results.length && <p>未找到匹配项</p>}
        </div>
        <footer>↑ ↓ 选择　 Enter 打开　 Esc 返回</footer>
      </div>
    </dialog>
  );
}
