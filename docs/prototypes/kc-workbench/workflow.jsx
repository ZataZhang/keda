import { Topology } from "./workflow-topology";
import React, { useState, useEffect } from "react";
import {
  Bot,
  Wrench,
  Hourglass,
  ChevronRight,
  ArrowRight,
  ArrowLeft,
  Table2,
  LayoutGrid,
} from "lucide-react";
import { records } from "./log-reader";
import { matchesText, useConsole, usePageState, Grid, Panel, Finder, Repo, Tabs } from "./shared";
import { duration, states, tasks } from "./samples";
import { money, estimate } from "./task-cost";
import {
  builtinFlows,
  builtinNames,
  catalog,
  replayAt,
  capabilities,
  byId,
  flows,
  delivery,
  references,
  kinds,
  runSteps,
  usage,
  usageForStep,
} from "./workflow-model";

function usePath() {
  const [hash, set] = useState(location.hash);
  useEffect(() => {
    const change = () => set(location.hash);
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  return hash.split("/").slice(1);
}
function Kind({ entry }) {
  const Mark = { agent: Bot, tool: Wrench, wait: Hourglass }[entry.kind];
  return (
    <span className={"wf-kind " + entry.kind}>
      <Mark />
      {kinds[entry.kind]}
    </span>
  );
}
function Capability({ entry, close }) {
  const { rates } = useConsole();
  const stats = usage(entry.id, rates);
  const linked = references(entry.id).filter((f) => !f.builtin);
  return (
    <Panel title="节点能力" close={close}>
      <section className="wf-cap">
        <Kind entry={entry} />
        <h2>{entry.name}</h2>
        <code>
          {entry.id} · v{entry.version}
        </code>
        <p>{entry.description}</p>
        <strong>内置流程节点</strong>
        <div className="bar">
          {builtinFlows.flatMap((flow) =>
            flow.nodes
              .filter((node) => node.capability === entry.id)
              .map((node) => (
                <a key={flow.id + node.id} href={"#workflows/graph/" + flow.id + "/" + node.id}>
                  {builtinNames[flow.id]} · {node.name} ↗
                </a>
              )),
          )}
          {!builtinFlows.some((flow) => flow.nodes.some((node) => node.capability === entry.id)) &&
            "暂无内置流程引用"}
        </div>
        <strong>示例工作流引用 · {linked.length}</strong>
        <div className="bar">
          {linked.length
            ? linked.map((flow) => (
                <a
                  key={flow.id}
                  href={
                    "#workflows/definition/" +
                    flow.id +
                    "/" +
                    flow.steps.findIndex((step) => step.cap === entry.id)
                  }
                >
                  {flow.name} ↗
                </a>
              ))
            : "暂无示例工作流引用"}
        </div>
        {["inputs", "parameters", "outputs"].map((field, i) => (
          <details key={field} open={field === "inputs"}>
            <summary>
              {["输入", "参数", "输出"][i]} · {Object.keys(entry[field]).length}
            </summary>
            {Object.entries(entry[field]).map(([key, value]) => (
              <p key={key}>
                <code>{key}</code>　{typeof value === "string" ? value : JSON.stringify(value)}
              </p>
            ))}
          </details>
        ))}
        <h3>恢复策略</h3>
        <code>{entry.recovery}</code>
        <h3>执行样例 · {stats.attempts.length}</h3>
        {stats.attempts.length > 0 && (
          <p>
            成功 {stats.passed} / {stats.ended} 次已结束执行 · 累计 {duration(stats.seconds)} · 分摊{" "}
            {money(stats.cost)}
          </p>
        )}
        {stats.attempts.map(({ task, step }) => (
          <a
            className="wf-attempt"
            key={task.id + "-" + step.index}
            href={"#workflows/run/" + task.id + "/" + step.index}
          >
            #{task.id} · {step.name}
            <span>
              {duration(step.seconds)} · {states[step.status]}
            </span>
          </a>
        ))}
      </section>
    </Panel>
  );
}

export function Nodes() {
  const [id] = usePath();
  const [query, search] = usePageState("nodes.query", ""),
    [type, choose] = usePageState("nodes.kind", ""),
    [cards, toggle] = usePageState("nodes.cards", false);
  const { rates } = useConsole();
  const filtered = capabilities.filter((entry) =>
    matchesText(
      query,
      entry.name,
      entry.id,
      entry.description,
      kinds[entry.kind],
      ...references(entry.id).map((flow) => flow.name),
    ),
  );
  const visible = filtered.filter((entry) => !type || entry.kind === type);
  function title(entry) {
    return (
      <a className="wf-title" href={"#nodes/" + entry.id}>
        <b>{entry.name}</b>
        <small>{entry.id}</small>
      </a>
    );
  }
  return (
    <section className="wf">
      <div className="bar">
        <Finder value={query} change={search} placeholder="搜索节点、能力 ID 或工作流" />
        <div className="catalog-mode">
          {["", ...Object.keys(kinds)].map((key) => (
            <button key={key} aria-pressed={type === key} onClick={() => choose(key)}>
              {kinds[key] || "全部"} {filtered.filter((entry) => !key || entry.kind === key).length}
            </button>
          ))}
        </div>
        <div className="catalog-mode">
          <button aria-pressed={!cards} onClick={() => toggle(false)}>
            <Table2 />
            表格
          </button>
          <button aria-pressed={cards} onClick={() => toggle(true)}>
            <LayoutGrid />
            卡片
          </button>
        </div>
      </div>
      <p>
        已注册能力 · {visible.length}{" "}
        项　引用包含内置与示例定义，运行数据为示例。成功次数仅统计已结束的节点，费用按阶段耗时分摊。
      </p>
      {cards && visible.length ? (
        <div className="wf-cards">
          {visible.map((entry) => (
            <section key={entry.id}>
              <Kind entry={entry} />
              {title(entry)}
              <p>{entry.description}</p>
              <small>{references(entry.id).length} 个工作流引用</small>
            </section>
          ))}
        </div>
      ) : (
        <Grid
          heads={["节点能力", "类别", "工作流引用", "成功 / 已结束", "累计耗时", "估算成本"]}
          rows={visible.map((entry) => {
            const stats = usage(entry.id, rates);
            return [
              title(entry),
              <Kind entry={entry} />,
              references(entry.id)
                .map((flow) => flow.name)
                .join(" · ") || "—",
              stats.ended ? stats.passed + " / " + stats.ended : "—",
              stats.seconds ? duration(stats.seconds) : "—",
              stats.seconds ? money(stats.cost) : "—",
            ];
          })}
        />
      )}
      {Object.hasOwn(byId, id) && <Capability entry={byId[id]} close={() => (location.hash = "nodes")} />}
    </section>
  );
}

function Canvas({ flow, task, index, scope }) {
  const { inspect, rates } = useConsole();
  const steps = task ? runSteps(task) : flow.steps;
  const current = steps[index];
  const entry = byId[current.cap];
  const link = (i) =>
    task ? "#workflows/run/" + task.id + "/" + i : "#workflows/definition/" + flow.id + "/" + i;
  return (
    <section className="wf wf-detail">
      <div className="bar">
        <a href={task ? "#workflows/history" + scope : "#workflows" + (scope ? "/repo" + scope : "")}>
          <ArrowLeft />
          {task ? "运行历史" : "工作流列表"}
        </a>
        <strong>
          {task ? builtinNames.delivery + " · " + delivery.revision : flow.name + " · v" + flow.version}
        </strong>
        {task ? (
          <a href="#workflows/graph/delivery">
            完整流程图 <ChevronRight />
          </a>
        ) : (
          <a href={"#workflows/versions/" + flow.id}>版本对比</a>
        )}
      </div>
      {task ? (
        <div className="bar">
          <strong>
            #{task.id}　{task.title}
          </strong>
          <span>
            {task.repo} · {task.agent} · {duration(task.total)} · {money(estimate(task, rates).cost)}
          </span>
          <button onClick={() => inspect(task.id)}>返回任务</button>
        </div>
      ) : (
        <p>示例定义 · 由 CLI 管理，点击节点查看输入、输出与恢复策略。</p>
      )}
      {task ? (
        <Topology
          flow={flow}
          replay={{ ...replayAt(steps, index), steps, jump: (i) => (location.hash = link(i)) }}
        />
      ) : (
        <div className="wf-canvas">
          {flow.steps.map((step, i) => (
            <React.Fragment key={step.name}>
              {i > 0 && <ArrowRight />}
              <a href={link(i)} aria-current={i === index ? "step" : undefined}>
                <Kind entry={byId[step.cap]} />
                <b>{step.name}</b>
                <small>{step.cap}</small>
                {step.branch && <small>{step.branch}</small>}
              </a>
            </React.Fragment>
          ))}
        </div>
      )}
      <div className="bar wf-stepbar">
        <strong>
          {index + 1}. {current.name}
        </strong>
        <a href={"#nodes/" + entry.id}>{entry.name} ↗</a>
      </div>
      <div className="wf-inspect">
        <section>
          {task ? (
            <>
              <b>节点日志</b>
              <div className="wf-lines">
                {records(task, steps)
                  .filter((line) => line.index === index)
                  .map((line) => (
                    <div key={line.time}>
                      <code>+{line.time}s</code>
                      <span className={line.error ? "s0" : ""}>{line.text}</span>
                    </div>
                  ))}
              </div>
              <div className="actions">
                <button onClick={() => inspect(task.id, 1)}>完整日志</button>
                <button onClick={() => inspect(task.id, 2)}>交付证据</button>
                <button onClick={() => inspect(task.id, 3)}>任务成本</button>
              </div>
            </>
          ) : (
            <>
              <b>能力契约</b>
              <p>{entry.description}</p>
              <h3>输入</h3>
              <code>{Object.keys(entry.inputs).join(" · ") || "—"}</code>
              <h3>输出</h3>
              <code>{Object.keys(entry.outputs).join(" · ") || "—"}</code>
            </>
          )}
        </section>
        <section>
          <b>{task ? "执行与恢复" : "恢复策略"}</b>
          {task && (
            <p>
              当前提交　<code>{task.sha}</code>
              <br />
              阶段用时　{duration(current.seconds)}
              <br />
              阶段分摊　{money(usageForStep(task, current, rates))}
            </p>
          )}
          {current.status === 0 && (
            <p className="wf-warning">
              证据来自 9cf32ab，与当前提交不符。需重新核对最新提交的验证结果，再从交付门禁继续。
            </p>
          )}
          <code>{entry.recovery}</code>
          {current.branch && <p>{current.branch}</p>}
          {current.cap === "wait.human_review" && (
            <p>批准后写入产物，退回则带反馈重新生成。等待期间不会自动继续。</p>
          )}
        </section>
      </div>
      <p>只读原型 · 不触发执行。</p>
    </section>
  );
}

function BuiltinVersions({ flow, scope }) {
  const comparison = flow.id === "delivery" && flow.revision === "builtin-v7";
  return (
    <section className="wf">
      <div className="bar">
        <a href={"#workflows" + (scope ? "/repo" + scope : "")}>← 工作流</a>
        <strong>
          {builtinNames[flow.id]} · {comparison ? "版本对比" : "版本信息"}
        </strong>
        <a href={"#workflows/graph/" + flow.id}>流程图</a>
      </div>
      <Grid
        heads={["版本", "节点", "条件", "来源"]}
        rows={[
          [flow.revision, flow.nodes.length, flow.edges.length, "当前内置模板"],
          ...(comparison ? [["builtin-v6", 12, 17, "Git · 619efa72"]] : []),
        ]}
      />
      {comparison ? (
        <>
          <h3>新增 PR 修复回路</h3>
          <p>
            监督节点可继续等待检查，或转到修复 PR。修复完成后重新等待检查。等待和监督节点各自的激活上限设为 20
            次。
          </p>
          <a href="#workflows/graph/delivery/supervisor">查看监督节点的分支 ↗</a>
        </>
      ) : (
        <p>当前原型仅收录此版本。</p>
      )}
    </section>
  );
}

export function Workflows() {
  const [mode, id, position] = usePath();
  const { rates, repos } = useConsole();
  const history = mode === "history";
  const definitionsSearch = usePageState("flows.query", "");
  const historySearch = usePageState("flows.history", "");
  const [query, search] = history ? historySearch : definitionsSearch,
    [state, filter] = usePageState("flows.status", "");
  const [lastRepo, rememberRepo] = usePageState("flows.scope", "");
  const repo = mode === "repo" || history ? repos.find((repo) => encodeURIComponent(repo) === id) || "" : "";
  const scope = repo ? "/" + encodeURIComponent(repo) : "";
  useEffect(() => {
    if (!mode || mode === "repo" || history) rememberRepo(scope);
  }, [mode, scope]);
  if (mode === "graph" || (mode === "definition" && builtinFlows.some((f) => f.id === id))) {
    const builtin = builtinFlows.find((definition) => definition.id === id) ?? builtinFlows[0];
    return (
      <Topology
        key={builtin.id}
        flow={builtin}
        scope={lastRepo}
        initial={mode === "graph" ? position : undefined}
      />
    );
  }
  const task = mode === "run" && tasks.find((row) => row.id === Number(id));
  const flow = task ? delivery : flows.find((row) => row.id === id);
  if (flow && ["run", "definition"].includes(mode)) {
    const last = (task ? task.times : flow.steps).length - 1;
    const index =
      Number.isInteger(+position) && +position >= 0 && +position <= last ? +position : task ? last : 0;
    return <Canvas scope={lastRepo} flow={flow} task={task} index={index} />;
  }
  if (mode === "versions" && builtinFlows.some((f) => f.id === id))
    return <BuiltinVersions flow={builtinFlows.find((f) => f.id === id)} scope={lastRepo} />;
  if (mode === "versions" && flow)
    return (
      <section className="wf">
        <div className="bar">
          <a href={"#workflows/definition/" + flow.id}>← 返回定义</a>
          <strong>{flow.name} · 版本对比</strong>
        </div>
        <div className="wf-versions">
          <Grid
            heads={["示例版本", "节点顺序"]}
            rows={[flow.version - 1, flow.version].map((v, i) => [
              "v" + v,
              flow.steps
                .filter((step) => i || step.cap !== flow.added)
                .map((step) => step.name)
                .join(" → "),
            ])}
          />
        </div>
        {flow.diff.map((text) => (
          <p key={text}>{text}</p>
        ))}
      </section>
    );

  const runs = tasks.filter((row) => !repo || row.repo === repo);
  const blocked = runs.find((row) => row.state === 0);
  const visible = runs.filter(
    (row) =>
      (!state || states[row.state] === state) &&
      matchesText(query, row.title, row.repo, "#" + row.id, row.agent, builtinNames.delivery),
  );
  return (
    <section className="wf">
      <Tabs
        names={["工作流", "运行历史"]}
        current={history ? "运行历史" : "工作流"}
        select={(label) =>
          (location.hash =
            label === "运行历史" ? "workflows/history" + scope : "workflows" + (repo ? "/repo" + scope : ""))
        }
      />
      <div className="bar">
        <Repo
          value={repo}
          change={(value) =>
            (location.hash =
              "workflows" +
              (history ? "/history" : value ? "/repo" : "") +
              (value ? "/" + encodeURIComponent(value) : ""))
          }
        />
        <Finder
          value={query}
          change={search}
          placeholder={history ? "搜索任务、仓库或执行器" : "搜索工作流或节点能力"}
        />
        {history && (
          <select value={state} aria-label="运行状态" onChange={(e) => filter(e.target.value)}>
            <option value="">全部状态</option>
            {states.map((label) => (
              <option key={label}>{label}</option>
            ))}
          </select>
        )}
        {(query || (state && history)) && (
          <button
            className="link"
            onClick={() => {
              search("");
              filter("");
            }}
          >
            清空筛选
          </button>
        )}
      </div>
      {history ? (
        <Grid
          heads={["任务 / 工作流", "仓库", "当前节点", "状态", "耗时", "估算成本"]}
          rows={visible.map((row) => [
            <a className="wf-title" href={"#workflows/run/" + row.id}>
              <b>
                #{row.id}　{row.title}
              </b>
              <small>
                {builtinNames.delivery} · {row.agent}
              </small>
            </a>,
            row.repo,
            runSteps(row).at(-1).name,
            <span className={"s" + row.state}>{states[row.state]}</span>,
            duration(row.total),
            money(estimate(row, rates).cost),
          ])}
        />
      ) : (
        <Grid
          heads={["工作流", "来源", "版本", "节点", "示例运行", "操作"]}
          rows={catalog
            .filter((f) =>
              matchesText(
                query,
                f.id,
                f.name,
                f.version,
                ...f.steps.flatMap((step) => [step.name, step.id, step.cap, byId[step.cap].name]),
              ),
            )
            .map((f) => {
              const href = "#workflows/" + (f.builtin ? "graph/" : "definition/") + f.id;
              return [
                <a className="wf-title" href={href}>
                  <b>{f.name}</b>
                  <small>{f.id}</small>
                </a>,
                f.builtin ? "内置" : "示例",
                f.builtin ? f.version : "v" + f.version,
                f.steps.length,
                f.id === delivery.id ? <a href={"#workflows/history" + scope}>{runs.length} 次</a> : "—",
                <div className="actions">
                  <a href={href}>流程图</a>
                  <a href={"#workflows/versions/" + f.id}>
                    {f.id === "discussion" ? "版本信息" : "版本对比"}
                  </a>
                </div>,
              ];
            })}
        />
      )}
      {!history && blocked && !query && (
        <div className="bar wf-blocked">
          <strong>交付门禁 · 证据与最新提交不一致</strong>
          <a href={"#workflows/run/" + blocked.id}>
            回放 #{blocked.id} <ChevronRight />
          </a>
        </div>
      )}
      <p>内置定义来自 KC 随包模板。仓库筛选仅影响示例运行，费用为估算值。</p>
    </section>
  );
}
