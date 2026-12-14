import { formatLocalDateTime } from "@/lib/utils";
import React, { useState } from "react";
import { Plus } from "lucide-react";
import { tasks } from "./samples";
import { usePageState, Grid, Finder, Repo, Panel, useConsole } from "./shared";
import { jobState, ProcessState, StatusFilters, useProcessControls, exitCode } from "./process-controls";

export function Processes({ request }) {
  const { jobs, repos } = useConsole();
  const [repo, pick] = usePageState("Processes.repo", "keda"),
    [kind, choose] = usePageState("Processes.kind", "daemon"),
    [scope, limit] = usePageState("Processes.scope", ""),
    [query, search] = usePageState("Processes.query", ""),
    [filter, select] = usePageState("Processes.state", "all");
  function reset(name) {
    limit(name);
    search("");
    select("all");
  }
  React.useEffect(() => {
    if (request?.term) {
      reset(request.term);
      pick(request.term);
      choose("daemon");
    }
  }, [request]);
  const { available, launch, stop, view, panels } = useProcessControls((names) =>
    reset(names.includes(scope) ? scope : ""),
  );
  const matching = jobs.filter(
    (job) =>
      (!scope || job.repo === scope) &&
      [job.repo, job.kind, job.pid].join(" ").toLowerCase().includes(query.trim().toLowerCase()),
  );
  const visible = matching.filter((job) => filter === "all" || jobState(job) === filter);
  return (
    <>
      <div className="bar">
        <Repo value={repo} all={false} change={pick} />
        <select aria-label="进程类型" value={kind} onChange={(e) => choose(e.target.value)}>
          <option value="daemon">daemon · 实现队列</option>
          <option value="run_once">run_once · 单次运行</option>
        </select>
        <button
          className="primary"
          disabled={kind === "daemon" && !available.includes(repo)}
          onClick={() => launch([repo], kind)}
        >
          启动进程
        </button>
        {kind === "daemon" && (
          <button disabled={!available.length} onClick={() => launch(repos, kind)}>
            全部仓库启动 daemon
          </button>
        )}
      </div>
      <p>批量启动会跳过已有 daemon 的仓库。当前可启动 {available.length} 个。</p>
      <div className="bar job-tools">
        <StatusFilters records={matching} selected={filter} change={select} />
        <Finder value={query} change={search} placeholder="搜索仓库、PID 或类型" />
      </div>
      {scope && (
        <div className="bar">
          <strong>仓库 · {scope}</strong>
          <button onClick={() => reset("")}>显示全部仓库</button>
        </div>
      )}
      <Grid
        heads={["仓库", "类型", "PID", "状态", "退出码", "启动时间", "操作"]}
        rows={visible.map((job) => [
          job.repo,
          <code>{job.kind}</code>,
          job.pid,
          <ProcessState job={job} />,
          exitCode(job),
          formatLocalDateTime(new Date(job.started ?? tasks[0].observed - job.pid * 1000).toISOString()),
          <div className="actions">
            <button onClick={() => view(job)}>日志</button>
            {job.running && <button onClick={() => stop(job)}>停止</button>}
          </div>,
        ])}
      />
      {!visible.length && <button onClick={() => reset("")}>清空筛选</button>}
      {panels}
    </>
  );
}

export function Repositories({ request }) {
  const { repos, register, jobs, go } = useConsole();
  const [filter, select] = usePageState("Repositories.state", "all");
  const { daemon, view, panels, launch } = useProcessControls(() => select("all"));
  const [query, search] = usePageState("Repositories.query", ""),
    [panel, setPanel] = useState(null),
    [name, edit] = useState(""),
    [root, path] = useState("~/code"),
    [scanned, scan] = useState(false);
  const matching = repos.filter((r) => r.includes(query.trim().toLowerCase()));
  const visible = matching.filter((r) => filter === "all" || jobState(daemon(r)) === filter);
  const valid = /^[a-z0-9]+(-[a-z0-9]+)*$/.test(name) && !repos.includes(name);
  function add(id) {
    register([...repos, id]);
    select("all");
    search("");
    setPanel(null);
    edit("");
  }
  React.useEffect(() => {
    if (request?.term) {
      search(request.term);
      select("all");
    }
  }, [request]);
  return (
    <>
      <div className="bar">
        <Finder value={query} change={search} />
        <button
          onClick={() => {
            scan(false);
            setPanel("扫描目录");
          }}
        >
          扫描目录
        </button>
        <button className="primary" onClick={() => setPanel("注册仓库")}>
          <Plus />
          注册仓库
        </button>
      </div>
      <div className="bar job-tools">
        <strong>仓库 daemon</strong>
        <StatusFilters repository records={matching.map(daemon)} selected={filter} change={select} />
      </div>
      <Grid
        heads={["仓库", "本地路径", "daemon 状态", "运行进程", "任务数", "操作", "配置"]}
        rows={visible.map((r) => {
          const latest = daemon(r);
          return [
            <button className="link" onClick={() => setPanel(r)}>
              {r}
            </button>,
            <code>~/code/{r}</code>,
            <ProcessState job={latest} />,
            jobs.filter((job) => job.repo === r && job.running).length,
            tasks.filter((t) => t.repo === r).length,
            <div className="actions">
              {latest && <button onClick={() => view(latest)}>日志</button>}
              <button onClick={() => go("processes", r)}>进程</button>
              {!latest?.running && <button onClick={() => launch([r], "daemon")}>启动</button>}
            </div>,
            <div className="actions">
              <a href="../configurable-workflows/index.html">生命周期 ↗</a>
              <a href={"#workflows/repo/" + encodeURIComponent(r)}>工作流</a>
            </div>,
          ];
        })}
      />
      {!visible.length && (
        <button
          onClick={() => {
            search("");
            select("all");
          }}
        >
          清空筛选
        </button>
      )}
      {panels}
      {panel && (
        <Panel title={panel} close={() => setPanel(null)}>
          {panel === "扫描目录" ? (
            <>
              <p>只展示示例路径，不会读取磁盘。</p>
              <input
                aria-label="扫描根目录"
                value={root}
                onChange={(e) => {
                  path(e.target.value);
                  scan(false);
                }}
              />
              <button disabled={!root.trim()} onClick={() => scan(true)}>
                扫描
              </button>
              {scanned && root !== "~/code" && <p>此示例目录没有可用仓库。</p>}
              {scanned &&
                root === "~/code" &&
                ["keda", "api", "docs"].map((r) => (
                  <div className="bar" key={r}>
                    <code>
                      {root}/{r}
                    </code>
                    <button disabled={repos.includes(r) || root !== "~/code"} onClick={() => add(r)}>
                      {repos.includes(r) ? "已注册" : "注册"}
                    </button>
                  </div>
                ))}
            </>
          ) : panel === "注册仓库" ? (
            <>
              <label>
                仓库 ID
                <input
                  placeholder="小写字母、数字或连字符"
                  value={name}
                  onChange={(e) => edit(e.target.value.trim())}
                />
              </label>
              <p>示例路径　~/code/{name}</p>
              {name && !valid && <p className="s0">请检查格式或重复的仓库 ID。</p>}
              <button className="primary" disabled={!valid} onClick={() => add(name)}>
                添加示例仓库
              </button>
            </>
          ) : (
            <>
              <code>~/code/{panel}</code>
              <p>已注册 · 本地示例</p>
              <button className="primary" onClick={() => go("processes", panel)}>
                管理托管进程 →
              </button>
            </>
          )}
        </Panel>
      )}
    </>
  );
}
