import React, { useState } from "react";
import { ArrowRight, Plus, CheckCircle2, Clock3, CircleDashed } from "lucide-react";
import { tasks, states, phases, duration } from "./samples";
import { matches, useHighlight } from "./task-search";
import { Tabs, Grid, Finder, Repo, Panel, useConsole, usePageState } from "./shared";
import { formatLocalDateTime } from "@/lib/utils";

const links = { 599: 608, 607: 601, 612: 599, 604: 596 };
const levels = ["P0", "P1", "P2", "P3"];
const dependencies = ["全部", "等待前置", "前置已完成", "无前置"];
const status = (t) => (t.draft ? "待排期" : states[t.state]);
const identifier = (t) => t.repo + "#" + t.id;
const priority = (t) => t.priority ?? (t.id === 599 ? "P0" : t.id % 2 ? "P1" : "P2");
const parentId = (t) => t.parentId ?? links[t.id];

/** 示例任务只允许选择一项已有前置，保留筛选范围外的上游任务。 */
function buildChains(all) {
  const byId = new Map(all.map((t) => [t.id, t]));
  return all.map((task) => {
    const chain = [task];
    let parent = byId.get(parentId(task));
    while (parent && !chain.includes(parent)) {
      chain.unshift(parent);
      parent = byId.get(parentId(parent));
    }
    const waiting = chain.slice(0, -1).find((t) => t.state !== 3);
    return { ...task, chain, waiting, dependency: waiting ? 1 : chain.length > 1 ? 2 : 3 };
  });
}

function Chain({ chain, show, focus }) {
  return (
    <div className="dependency">
      {chain.map((t, i) => {
        const Icon = t.Icon ?? CircleDashed;
        return (
          <React.Fragment key={t.id}>
            {i > 0 && <ArrowRight aria-hidden="true" />}
            <button
              className="chain-node"
              aria-current={focus === t.id}
              disabled={focus === t.id}
              onClick={() => show(t)}
            >
              <span>
                <code>{identifier(t)}</code>
                <small>{priority(t)}</small>
              </span>
              <strong>{t.title}</strong>
              <span className={"s" + t.state}>
                <Icon />
                {status(t)}
              </span>
            </button>
          </React.Fragment>
        );
      })}
    </div>
  );
}

function DraftIssue({ all, repo, close, save }) {
  const [title, edit] = useState(""),
    [target, pick] = useState(repo || "keda"),
    [rank, rate] = useState("P1"),
    [before, link] = useState("");
  return (
    <Panel title="一句话建 Issue" close={close}>
      <form
        className="draft-issue"
        onSubmit={(e) => {
          e.preventDefault();
          if (title.trim())
            save({
              title: title.trim(),
              repo: target,
              priority: rank,
              parentId: before ? Number(before) : undefined,
            });
        }}
      >
        <label>
          Issue 标题
          <input
            autoFocus
            placeholder="描述你要解决的问题"
            value={title}
            onChange={(e) => edit(e.target.value)}
          />
        </label>
        <label>
          仓库
          <Repo all={false} value={target} change={pick} />
        </label>
        <label>
          优先级
          <select aria-label="优先级" value={rank} onChange={(e) => rate(e.target.value)}>
            {levels.map((level) => (
              <option key={level}>{level}</option>
            ))}
          </select>
        </label>
        <label>
          前置任务
          <select aria-label="前置任务" value={before} onChange={(e) => link(e.target.value)}>
            <option value="">无前置任务</option>
            {all.map((t) => (
              <option key={t.id} value={t.id}>
                {identifier(t)} · {t.title}（{status(t)}）
              </option>
            ))}
          </select>
        </label>
        <p>仅添加到当前原型，刷新后清空。</p>
        <button disabled={!title.trim()} className="primary">
          添加示例
        </button>
      </form>
    </Panel>
  );
}

export function Backlog({ request }) {
  const { inspect, queue, enqueue } = useConsole();
  const [repo, setRepo] = usePageState("Backlog.repo", ""),
    [query, search] = usePageState("Backlog.query", ""),
    [archive, toggle] = usePageState("Backlog.archive", false),
    [sort, sortBy] = usePageState("Backlog.sort", "优先级"),
    [mode, setMode] = usePageState("Backlog.mode", "列表"),
    [rank, rate] = usePageState("Backlog.rank", ""),
    [dependency, choose] = usePageState("Backlog.dependency", 0);
  const [selected, select] = useState(null),
    [draft, create] = useState(false);
  const all = buildChains([...queue, ...tasks]);
  const current = all.find((t) => t.id === selected);
  const show = (t) => select(t.id);
  const highlight = useHighlight(query);
  const matching = all.filter(
    (t) =>
      (archive || t.state !== 3) &&
      (!repo || repo === t.repo) &&
      (!rank || priority(t) === rank) &&
      matches(t, query),
  );
  const visible = matching
    .filter((t) => !dependency || t.dependency === dependency)
    .sort((a, b) => {
      const diff =
        sort === "优先级" ? priority(a).localeCompare(priority(b)) : sort === "状态" ? a.state - b.state : 0;
      return diff || b.observed - a.observed;
    });
  // 一条链只画一次，按链上最靠前的可见任务确定顺序。
  const position = new Map(visible.map((t, i) => [t.id, i]));
  const upstream = new Set(visible.flatMap((t) => t.chain.slice(0, -1).map((parent) => parent.id)));
  const paths = visible
    .filter((t) => !upstream.has(t.id))
    .map((t) => ({
      ...t,
      order: Math.min(...t.chain.map((parent) => position.get(parent.id) ?? Infinity)),
    }))
    .sort((a, b) => a.order - b.order);
  const successors = current ? all.filter((t) => parentId(t) === current.id) : [];
  const row = (t) => (
    <button className="link" onClick={() => show(t)}>
      {highlight(t.title)}
    </button>
  );
  function reset(term = "") {
    search(term);
    setRepo("");
    rate("");
    choose(0);
  }
  React.useEffect(() => {
    if (request?.term === "create") create(true);
    else if (request?.term) {
      reset(request.term);
      setMode("列表");
    }
  }, [request]);
  return (
    <>
      <div className="bar">
        <Repo value={repo} change={setRepo} />
        <Finder value={query} change={search} placeholder="搜索仓库、编号或标题" />
        <label>
          <input type="checkbox" checked={archive} onChange={() => toggle(!archive)} />
          显示已归档
        </label>
        <button className="primary" onClick={() => create(true)}>
          <Plus />
          一句话建 Issue
        </button>
      </div>
      <Tabs names={["列表", "依赖图", "时间轴"]} current={mode} select={setMode} />
      <div className="bar backlog-tools">
        <div className="count-filters">
          {dependencies.map((label, i) => (
            <button key={label} aria-pressed={dependency === i} onClick={() => choose(i)}>
              {label}
              <small>{i ? matching.filter((t) => t.dependency === i).length : matching.length}</small>
            </button>
          ))}
        </div>
        <select aria-label="筛选优先级" value={rank} onChange={(e) => rate(e.target.value)}>
          <option value="">全部优先级</option>
          {levels.map((level) => (
            <option key={level}>{level}</option>
          ))}
        </select>
        <select aria-label="排序" value={sort} onChange={(e) => sortBy(e.target.value)}>
          {["优先级", "状态", "更新时间"].map((key) => (
            <option value={key} key={key}>
              按{key}
            </option>
          ))}
        </select>
      </div>
      {!visible.length ? (
        <div className="bar">
          <p>没有符合条件的记录</p>
          <button
            onClick={() => {
              reset();
              toggle(true);
            }}
          >
            清空筛选
          </button>
        </div>
      ) : mode === "列表" ? (
        <Grid
          heads={["优先级", "任务", "仓库 / Issue", "状态", "交付前置", "执行器", "更新时间"]}
          rows={visible.map((t) => {
            const parent = t.waiting ?? t.chain.at(-2);
            const Icon = t.waiting ? Clock3 : CheckCircle2;
            return [
              <code className={"rank " + priority(t)}>{priority(t)}</code>,
              row(t),
              <code>{highlight(identifier(t))}</code>,
              <span className={"s" + t.state}>{status(t)}</span>,
              parent ? (
                <button className="link prerequisite" title={parent.title} onClick={() => show(parent)}>
                  <Icon className={t.waiting ? "s1" : "s3"} />
                  {t.waiting ? "等待" : "完成"} #{parent.id}
                </button>
              ) : (
                "—"
              ),
              highlight(t.agent),
              formatLocalDateTime(new Date(t.observed).toISOString()),
            ];
          })}
        />
      ) : mode === "依赖图" ? (
        <>
          <p>箭头指向后续任务。前置条件影响交付，任务可以并行执行。图中保留筛选范围外的前置任务。</p>
          {paths.map((t) => (
            <Chain key={t.id} chain={t.chain} show={show} />
          ))}
        </>
      ) : (
        <>
          {visible.map((t) => (
            <div key={t.id} className="timeline">
              {row(t)}
              <div className="segments">
                {t.times.map((seconds, i) => (
                  <i
                    key={i}
                    title={phases[i] + " · " + duration(seconds)}
                    style={{ width: (seconds / 270) * 100 + "%" }}
                  />
                ))}
              </div>
              <code>{t.draft ? "待排期" : duration(t.total)}</code>
            </div>
          ))}
          <p>各阶段从任务开始时刻起排列，长度表示耗时。</p>
        </>
      )}
      {current && (
        <Panel title={identifier(current)} close={() => select(null)}>
          <h2>{current.title}</h2>
          <div className="bar">
            <code>{priority(current)}</code>
            <span className={"s" + current.state}>{status(current)}</span>
            <span>{current.draft ? "仅本地示例" : current.agent + " · " + current.sha}</span>
          </div>
          <strong>
            {current.waiting ? "等待 " + identifier(current.waiting) : dependencies[current.dependency]}
          </strong>
          <Chain chain={current.chain} show={show} focus={current.id} />
          {successors.length > 0 && (
            <div className="successors">
              <strong>直接后续</strong>
              {successors.map((t) => (
                <button className="link" key={t.id} onClick={() => show(t)}>
                  <code>{identifier(t)}</code>
                  {t.title}
                </button>
              ))}
            </div>
          )}
          {!current.draft && (
            <button className="primary" onClick={() => inspect(current.id)}>
              查看执行过程
              <ArrowRight />
            </button>
          )}
        </Panel>
      )}
      {draft && (
        <DraftIssue
          all={all}
          repo={repo}
          close={() => create(false)}
          save={(fields) => {
            enqueue([
              {
                ...fields,
                id: 613 + queue.length,
                observed: Date.now(),
                state: 4,
                agent: "未分配",
                draft: true,
                times: [],
                total: 0,
              },
              ...queue,
            ]);
            reset();
            setMode("列表");
            create(false);
          }}
        />
      )}
    </>
  );
}
