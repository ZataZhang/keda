import { Nodes, Workflows } from "./workflow";
import { Boxes, Workflow } from "lucide-react";
import { Commands } from "./commands";
import { usePreference } from "./views";
import { Command } from "lucide-react";
import React, { useState, useEffect } from "react";
import { createPortal } from "react-dom";
import {
  PanelLeft,
  Sun,
  Moon,
  LayoutDashboard,
  Map as MapIcon,
  Activity,
  GitBranch,
  BarChart3,
  FlaskConical,
  Settings,
} from "lucide-react";
import { Backlog } from "./backlog";
import { Processes, Repositories } from "./operations";
import { Stats } from "./analysis";
import { Evaluations } from "./evaluations";
import { Preferences, defaultRates, defaultNames } from "./preferences";
import { useConsole, Session } from "./shared";

const pages = {
  dashboard: ["任务中心", LayoutDashboard],
  backlog: ["Backlog", MapIcon, Backlog],
  nodes: ["Nodes", Boxes, Nodes],
  workflows: ["Workflows", Workflow, Workflows],
  processes: ["托管进程", Activity, Processes],
  repositories: ["仓库管理", GitBranch, Repositories],
  stats: ["统计与成本", BarChart3, Stats],
  evaluations: ["模型评测", FlaskConical, Evaluations],
  settings: ["设置", Settings, Preferences],
};

export function MenuButton() {
  return (
    <button
      title="切换导航"
      aria-label="切换导航"
      onClick={() => document.querySelector("aside").classList.toggle("opened")}
    >
      <PanelLeft />
    </button>
  );
}
export function ThemeButton({ commandOnly = false }) {
  const { dark, theme, launch } = useConsole();
  return (
    <>
      <button
        title="全局搜索与命令 (⌘K / Ctrl+K)"
        aria-label="全局命令"
        className="command-trigger"
        onClick={launch}
      >
        <Command />
        <kbd>K</kbd>
      </button>
      {!commandOnly && (
        <button aria-label="切换主题" className="theme" onClick={() => theme(!dark)}>
          {dark ? <Sun /> : <Moon />}
        </button>
      )}
    </>
  );
}

export function Console({ nav, Board }) {
  const route = () => {
    const key = location.hash.slice(1).split("/")[0];
    return Object.hasOwn(pages, key) ? key : "dashboard";
  };
  const [page, change] = useState(route),
    [dark, theme] = usePreference("dark", false),
    [target, focus] = useState(null);

  const [palette, setPalette] = useState(false);
  const [recent, remember] = usePreference("recent", []);
  const [memory] = useState(() => new Map());
  const [request, setRequest] = useState(null);
  const content = React.useRef(null);
  function go(key, term) {
    focus(key === "dashboard" && term ? { mode: term } : null);
    setRequest({ key, term });
    change(key);
    location.hash = key;
  }
  React.useLayoutEffect(() => {
    const node = content.current;
    if (node) node.scrollTop = memory.get("scroll." + page) ?? 0;
  }, [page, memory]);
  useEffect(() => {
    const handle = (e) => {
      if (document.querySelector('dialog[open],[role="dialog"]')) return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPalette(true);
      }
      if (
        e.key === "/" &&
        !e.target.closest("input,textarea,select,[contenteditable]") &&
        page !== "dashboard"
      ) {
        const field = content.current?.querySelector(".finder input");
        if (field) {
          e.preventDefault();
          field.focus();
        }
      }
    };
    window.addEventListener("keydown", handle);
    return () => window.removeEventListener("keydown", handle);
  }, [page]);
  const [repos, register] = useState(["keda", "api"]);
  const [rates, price] = useState(defaultRates);
  const [agents, rename] = useState(defaultNames);
  const [jobs, setJobs] = useState([
    { pid: 8152, repo: "keda", kind: "daemon", running: true },
    { pid: 8117, repo: "api", kind: "daemon", running: false, exitCode: 1, error: "连接任务队列超时" },
    { pid: 8086, repo: "api", kind: "run_once", running: false },
  ]);
  const [runs, setRuns] = useState(() => {
    const shared = {
      names: defaultNames,
      rates: defaultRates,
      suite: "runner-recovery",
      candidates: ["Codex", "Claude"],
      repeat: 2,
      judge: "Claude",
      status: "已完成",
    };
    return [
      { ...shared, id: 17 },
      { ...shared, id: 16, extraSeconds: 12, missedFirstCheck: true },
    ];
  });
  const [queue, enqueue] = useState([]);
  useEffect(() => {
    const update = () => {
      setRequest((current) => (current?.key === route() ? current : null));
      change(route());
      if (innerWidth < 860) document.querySelector("aside").classList.remove("opened");
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);
  const [name, , Page] = pages[page];
  function inspect(id, tab = 0) {
    focus({ id, tab });
    change("dashboard");
    location.hash = "dashboard";
  }
  return (
    <Session.Provider
      value={{
        dark,
        theme,
        repos,
        register,
        rates,
        price,
        jobs,
        setJobs,
        runs,
        setRuns,
        agents,
        rename,
        queue,
        enqueue,
        inspect,
        go,
        memory,
        recent,
        remember,
        launch: () => setPalette(true),
      }}
    >
      {createPortal(
        <ul>
          {Object.entries(pages).map(([key, [label, Symbol]]) => (
            <li key={key}>
              <a
                href={"#" + key}
                title={label}
                aria-label={label}
                aria-current={key === page ? "page" : undefined}
                className={key === page ? "active" : ""}
                onClick={() => {
                  if (innerWidth < 860) document.querySelector("aside").classList.remove("opened");
                  focus(null);
                }}
              >
                <Symbol />
                {label}
              </a>
            </li>
          ))}
        </ul>,
        nav,
      )}
      <div hidden={!!Page}>
        <Board active={!Page} target={target} />
      </div>
      {Page && (
        <section key={page} className="layout studio">
          <header>
            <MenuButton />
            <b>{name}</b>
            <ThemeButton />
          </header>
          <div
            className="content"
            ref={content}
            onScroll={(e) => memory.set("scroll." + page, e.currentTarget.scrollTop)}
          >
            <Page request={request?.key === page ? request : null} />
          </div>
        </section>
      )}
      {palette && <Commands pages={pages} go={go} close={() => setPalette(false)} />}
    </Session.Provider>
  );
}
