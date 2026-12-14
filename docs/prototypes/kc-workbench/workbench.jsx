import { TaskCost } from "./task-cost";
import { TaskPosition, ShortcutGuide, useTaskNavigation } from "./task-navigation";
import { Views, usePreference } from "./views";
import { LogReader } from "./log-reader";
import { tasks, states, phases, duration, tabs, taskSteps } from "./samples";
import { Console, ThemeButton, MenuButton } from "./console";
import { TaskTable, Source } from "./task-table";
import { filterTasks, useHighlight, SearchRefinements } from "./task-search";
import { flushSync } from "react-dom";
import React, { useState, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { Button } from "@/components/ui/button";
import {
  ChevronRight,
  Search,
  X,
  ArrowLeft,
  GitCommitHorizontal,
  ArrowRight,
  Terminal,
  FileCheck2,
  GitBranch,
  Maximize2,
  Minimize2,
} from "lucide-react";

function Detail({ task, tab, setTab, navigation, wide, toggle }) {
  const { id, title, total, state, sha, agent, Icon } = task;
  const [stage, selectStage] = useState(-1);
  const failed = state === 0;
  const steps = taskSteps(task);
  return (
    <section className="detail">
      <header>
        <button className="back" onClick={navigation.close}>
          <ArrowLeft />
          列表
        </button>
        <span className="crumb">
          {task.repo} <ChevronRight /> Issue #{id}
        </span>
        <TaskPosition navigation={navigation} />
        <ThemeButton commandOnly />
        <button className="expand" onClick={toggle} aria-label={wide ? "还原分栏" : "展开详情"}>
          {wide ? <Minimize2 /> : <Maximize2 />}
        </button>
        <button className="close" aria-label="关闭详情" onClick={navigation.close}>
          <X />
        </button>
      </header>
      <article key={tab}>
        <div className={"status s" + state}>
          <Icon />
          {states[state]}
        </div>
        <h1>{title}</h1>
        <div className="meta">
          <span>
            <Terminal />
            {agent}
          </span>
          <span>
            <GitBranch />
            issue-{id}
          </span>
          <span>
            <GitCommitHorizontal />
            {sha}
          </span>
        </div>
        <div className="tabs">
          {tabs.map((label, i) => (
            <button
              key={label}
              aria-pressed={tab === i}
              onClick={() => {
                selectStage(-1);
                setTab(i);
              }}
            >
              {label}
            </button>
          ))}
        </div>
        {tab === 0 && (
          <>
            <div className="summary">
              <b>阶段耗时</b>
              <a className="flow-entry" href={"#workflows/run/" + id}>
                查看工作流 <ChevronRight />
              </a>
              <code>{duration(total)}</code>
            </div>
            <div className="trace">
              <div className="axis">
                {[0, 1, 2, 3, 4].map((tick) => (
                  <span key={tick}>{Math.round((total * tick) / 4)}s</span>
                ))}
              </div>
              {steps.map(({ index, start, status, seconds, Mark }) => (
                <button
                  key={index}
                  title="查看阶段日志"
                  onClick={() => {
                    selectStage(index);
                    setTab(1);
                  }}
                >
                  <span>
                    <Mark className={"s" + status} />
                    {phases[index]}
                  </span>
                  <div className="track">
                    <i
                      className={"s" + status}
                      style={{ left: (start / total) * 100 + "%", width: (seconds / total) * 100 + "%" }}
                    />
                  </div>
                  <code>{duration(seconds)}</code>
                </button>
              ))}
            </div>
          </>
        )}
        {tab === 1 && <LogReader {...{ task, steps, stage, selectStage }} />}
        {tab === 2 && (
          <div className="summary">
            <b>版本核对</b>
            <FileCheck2 />
          </div>
        )}
        {tab === 3 && <TaskCost task={task} />}
        {((failed && tab !== 3) || tab === 2) && (
          <div className="issue">
            <strong>
              <Icon className={"s" + state} />
              {failed ? "证据与最新提交不一致" : state === 3 ? "交付证据已匹配" : "等待执行结束"}
            </strong>
            <p>
              {failed
                ? "现有证据来自旧提交，无法用于本次验收。"
                : state === 3
                  ? "已核对当前版本的交付证据。"
                  : "本轮尚未生成交付证据。"}
            </p>
            <div className="versions">
              {failed && (
                <>
                  证据 <code>9cf32ab</code>
                  <ArrowRight />
                </>
              )}
              当前提交 <code>{sha}</code>
            </div>
            {failed && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => {
                  selectStage(4);
                  setTab(tab === 2 ? 1 : 2);
                }}
              >
                {tab === 2 ? "定位失败日志" : "查看证据"}
                <ChevronRight />
              </Button>
            )}
          </div>
        )}
      </article>
    </section>
  );
}

function Workbench({ active, target }) {
  const [sort, order] = usePreference("sort", "state"),
    [direction, reverse] = usePreference("direction", 1);
  const [version, bump] = useState(0);
  const [fit, toggle] = usePreference("fit", true);
  const [detailVersion, refreshDetail] = useState(0);
  const [table, showTable] = useState(location.search.includes("view=table")),
    [origin, setOrigin] = useState("");
  const [query, search] = useState(""),
    [filter, choose] = useState(-1),
    [id, pick] = useState(table || window.innerWidth < 860 ? null : 599),
    [tab, setTab] = useState(0);
  const [wide, expand] = useState(false),
    [width, resize] = usePreference("width", 38);
  const input = useRef(null),
    layout = useRef(null);
  const criteria = { filter, origin, query };
  const visible = filterTasks(tasks, criteria);
  const highlight = useHighlight(query);
  const refinements = (
    <SearchRefinements
      {...{ tasks, states, criteria }}
      empty={!visible.length}
      apply={(next) => {
        choose(next.filter);
        setOrigin(next.origin);
        search(next.query);
        open(null);
        input.current.focus();
      }}
    />
  );
  const consumed = useRef(null);
  const selected = tasks.find((t) => t.id === id);
  const ordered = visible.sort((a, b) =>
    !table
      ? a.state - b.state
      : direction * (typeof a[sort] === "number" ? a[sort] - b[sort] : a[sort].localeCompare(b[sort], "zh")),
  );
  const navigation = useTaskNavigation({
    ordered,
    selected,
    active,
    layout,
    pick,
    setTab,
    expand,
    wide,
    input,
  });
  function open(next, full = false) {
    pick(next);
    expand(full);
    setTab(0);
  }
  useEffect(() => {
    if (active && target && target !== consumed.current) {
      consumed.current = target;
      if (target.mode) {
        if (target.mode === "attention") {
          choose(0);
          setOrigin("");
          search("");
          open(null);
        } else {
          showTable(target.mode === "table");
          open(target.mode === "split" && innerWidth >= 860 ? visible[0]?.id : null);
        }
        return;
      }
      open(target.id);
      setTab(target.tab);
      refreshDetail((n) => n + 1);
    }
  }, [active, target]);
  useEffect(() => {
    if (!active) return;
    const keys = (e) => {
      if (document.querySelector('dialog[open],[role="dialog"]') || e.defaultPrevented) return;
      if (e.key === "/" && !e.target.closest("input,textarea,select,[contenteditable]")) {
        e.preventDefault();
        flushSync(() => {
          expand(false);
          if (table || layout.current.clientWidth < 800) pick(null);
        });
        input.current.focus();
      }
      if (e.key === "Escape") {
        if (e.target === input.current && query) search("");
        else if (selected) navigation.close();
        else if (query) search("");
      }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, [active, query, wide, table, selected]);
  return (
    <div
      ref={layout}
      className={"layout " + (selected ? (wide ? "wide" : table ? "peek" : "split") : "list")}
      style={{ "--width": width + "%" }}
    >
      <section className="queue">
        <header>
          <MenuButton />
          <b>任务中心</b>
          <ChevronRight />
          <div className="modes">
            {["分栏", "表格"].map((name, i) => (
              <button
                key={name}
                aria-pressed={table === !!i}
                onClick={() => {
                  if (table !== !!i) {
                    showTable(!!i);
                    open(i ? null : (visible[0]?.id ?? null));
                  }
                }}
              >
                {name}
              </button>
            ))}
          </div>
          <ThemeButton />
        </header>
        <div className="tools">
          <div className="search-row">
            <label>
              <Search />
              <input
                aria-label="搜索任务"
                placeholder="搜索任务，空格组合关键词"
                ref={input}
                value={query}
                onChange={(e) => {
                  search(e.target.value);
                  open(null);
                }}
              />
              {query ? (
                <button
                  aria-label="清除"
                  onClick={() => {
                    search("");
                    input.current.focus();
                  }}
                >
                  <X />
                </button>
              ) : (
                <kbd>/</kbd>
              )}
            </label>
            <Views
              snapshot={{ table, origin, query, filter, sort, direction, width, fit }}
              apply={(view) => {
                showTable(view.table);
                setOrigin(view.origin);
                search(view.query);
                choose(view.filter);
                order(view.sort);
                reverse(view.direction);
                resize(view.width);
                toggle(view.fit ?? true);
                open(null);
                bump((n) => n + 1);
              }}
            />
          </div>
          {visible.length > 0 && refinements}
          {!table && (
            <div className="filters">
              <Source
                value={origin}
                change={(value) => {
                  setOrigin(value);
                  open(null);
                }}
              />
              {["活动", "全部", ...states].map((label, i) => (
                <button
                  key={label}
                  aria-pressed={filter === i - 2}
                  onClick={() => {
                    choose(i - 2);
                    open(null);
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
          )}
        </div>
        <div hidden={!table} className="table-view">
          <TaskTable
            key={version}
            {...{ sort, order, direction, reverse, fit, toggle }}
            {...{ states, phases, duration, filter, choose, origin, setOrigin, open }}
            tasks={ordered}
            highlight={highlight}
            current={id}
          />
        </div>
        <div className="rows" hidden={table && visible.length > 0}>
          {states.map((state, i) => {
            const group = visible.filter((t) => t.state === i);
            return (
              group.length > 0 && (
                <React.Fragment key={state}>
                  <h2>
                    {state} <code>{group.length}</code>
                  </h2>
                  {group.map(({ id: key, Icon, title, agent, total, repo }) => (
                    <div className="task" data-task={key} key={key} aria-current={selected?.id === key}>
                      <button className="preview" onClick={() => open(key)} aria-label={"预览 #" + key}>
                        <Icon className={"s" + i} />
                        <code>{highlight(repo + "#" + key)}</code>
                        <span>{highlight(agent)}</span>
                        <code>{duration(total)}</code>
                        <ChevronRight />
                      </button>
                      <button className="name" title="展开任务详情" onClick={() => open(key, true)}>
                        {highlight(title)}
                      </button>
                    </div>
                  ))}
                </React.Fragment>
              )
            );
          })}
          {!visible.length && refinements}
        </div>
        <footer className="review-footer">
          <span>{table ? "" : visible.length + " 项任务　·　"}点标题展开，点行预览</span>
          <ShortcutGuide modal={navigation.shortcuts} />
        </footer>
      </section>
      {table && selected && !wide && (
        <button className="shade" aria-label="返回表格" onClick={navigation.close} />
      )}
      {selected && (
        <>
          <div
            role="separator"
            tabIndex={0}
            aria-orientation="vertical"
            onKeyDown={(e) => {
              if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                e.preventDefault();
                resize(Math.max(30, Math.min(54, width + (e.key === "ArrowLeft" ? -2 : 2))));
              }
            }}
            aria-label="调整分栏"
            className="divider"
            aria-valuemin={30}
            aria-valuemax={54}
            aria-valuenow={Math.round(width)}
            onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
            onPointerMove={(e) => {
              if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                const rect = layout.current.getBoundingClientRect();
                resize(Math.max(30, Math.min(54, ((e.clientX - rect.left) / rect.width) * 100)));
              }
            }}
          />
          <Detail
            key={id + "-" + detailVersion}
            task={selected}
            tab={tab}
            setTab={setTab}
            wide={wide}
            toggle={() => expand(!wide)}
            navigation={navigation}
          />
        </>
      )}
    </div>
  );
}

async function mount() {
  const response = await fetch("../assets/console-page-shell.html");
  const shell = new DOMParser().parseFromString(await response.text(), "text/html");
  document.documentElement.className = shell.documentElement.className;
  const frame = shell.body.firstElementChild;
  frame.querySelector("img").src = "../assets/console-page-shell/app-icon.png";
  frame.querySelectorAll("aside button").forEach((button) => button.remove());
  const nav = frame.querySelector("aside nav");
  nav.replaceChildren();
  document.querySelector("#shell").append(frame);
  const root = createRoot(frame.querySelector("[data-prototype-page-slot]"));
  let revision = 0;
  const render = () => {
    frame.querySelector("aside").classList.remove("opened");
    root.render(<Console key={++revision} nav={nav} Board={Workbench} />);
  };
  document.addEventListener("prototype:reset", render);
  render();
}
mount();
