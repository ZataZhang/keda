import React, { useState } from "react";
import { CircleAlert, CircleCheck, CircleDot, CircleMinus, CirclePause } from "lucide-react";
import { Panel, useConsole } from "./shared";

const statuses = {
  running: ["运行中", CircleDot, "s3"],
  failed: ["异常退出", CircleAlert, "s0"],
  stopped: ["手动停止", CirclePause, ""],
  done: ["正常结束", CircleCheck, ""],
  idle: ["未启动", CircleMinus, ""],
};

export function jobState(job) {
  if (!job) return "idle";
  return job.running ? "running" : job.stopped ? "stopped" : job.exitCode ? "failed" : "done";
}
export const exitCode = (job) => (job.running ? "—" : job.stopped ? 143 : (job.exitCode ?? 0));

export function ProcessState({ job }) {
  const [name, Icon, tone] = statuses[jobState(job)];
  return (
    <span className={"job-status " + tone}>
      <Icon />
      {name}
    </span>
  );
}

export function StatusFilters({ records, selected, change, repository = false }) {
  const keys = repository
    ? ["running", "failed", "stopped", "idle"]
    : ["running", "failed", "stopped", "done"];
  return (
    <div className="count-filters">
      {["all", ...keys].map((key) => {
        const count = key === "all" ? records.length : records.filter((job) => jobState(job) === key).length;
        return (
          <button key={key} aria-pressed={selected === key} onClick={() => change(key)}>
            {key === "all" ? "全部" : statuses[key][0]}
            <small>{count}</small>
          </button>
        );
      })}
    </div>
  );
}

function ProcessLog({ job, close, retry, active }) {
  const [query, search] = useState("");
  const lines = [
    "[runner] repo=" + job.repo + " · " + job.kind,
    "[runner] PID " + job.pid,
    ...(job.error
      ? ["[queue] connecting", "[error] " + job.error]
      : job.running
        ? ["[queue] waiting for work"]
        : job.stopped
          ? ["[runner] stopped by user"]
          : ["[runner] completed"]),
    ...(!job.running ? ["[runner] exit code " + exitCode(job)] : []),
  ];
  const visible = lines.filter((line) => line.toLowerCase().includes(query.toLowerCase().trim()));
  return (
    <Panel title={job.repo + " · PID " + job.pid} close={close}>
      <div className="bar">
        <ProcessState job={job} />
        <code>{job.kind}</code>
      </div>
      <label className="log-filter">
        筛选示例日志
        <input
          type="search"
          placeholder="搜索日志内容"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
      </label>
      {visible.length ? (
        <pre className="job-log">
          {visible.map((line) => (
            <span className={line.startsWith("[error]") ? "s0" : ""} key={line}>
              {line + "\n"}
            </span>
          ))}
        </pre>
      ) : (
        <p>没有匹配的日志</p>
      )}
      {job.kind === "daemon" &&
        !job.running &&
        (active ? (
          <p>当前已有 daemon 运行 · PID {active.pid}</p>
        ) : (
          <button className="primary" onClick={retry}>
            重新启动 daemon
          </button>
        ))}
    </Panel>
  );
}

/** 仓库页和进程页共用确认、去重和日志逻辑。历史记录按最近启动在前排列。 */
export function useProcessControls(onChange) {
  const { jobs, setJobs, repos } = useConsole();
  const [log, view] = useState(null),
    [pending, confirm] = useState(null);
  const daemon = (name) => jobs.find((job) => job.repo === name && job.kind === "daemon");
  const available = repos.filter((name) => !daemon(name)?.running);
  function launch(names, kind) {
    const targets = kind === "daemon" ? names.filter((name) => available.includes(name)) : names;
    if (!targets.length) return;
    confirm({
      title: "启动 " + kind,
      summary: targets.join("、"),
      skip: names.filter((name) => !targets.includes(name)),
      apply: () => {
        const created = targets.map((repo, i) => ({
          pid: 8200 + jobs.length + i,
          repo,
          kind,
          running: true,
          started: Date.now(),
        }));
        setJobs([...created, ...jobs]);
        onChange(targets);
      },
    });
  }
  function stop(job) {
    confirm({
      title: "停止进程",
      summary: job.repo + " · PID " + job.pid,
      apply: () => {
        setJobs(jobs.map((record) => (record === job ? { ...job, running: false, stopped: true } : record)));
        onChange([job.repo]);
      },
    });
  }
  const active = log && daemon(log.repo);
  const panels = pending ? (
    <Panel title={pending.title} close={() => confirm(null)}>
      <h2>{pending.summary}</h2>
      {pending.skip?.length > 0 && <p>已运行，跳过 {pending.skip.join("、")}</p>}
      <p>仅模拟进程状态变化，不会运行本机命令。</p>
      <div className="actions">
        <button onClick={() => confirm(null)}>取消</button>
        <button
          className="primary"
          onClick={() => {
            pending.apply();
            confirm(null);
            view(null);
          }}
        >
          确认模拟
        </button>
      </div>
    </Panel>
  ) : (
    log && (
      <ProcessLog
        job={log}
        active={active?.running ? active : null}
        close={() => view(null)}
        retry={() => launch([log.repo], "daemon")}
      />
    )
  );
  return { daemon, available, launch, stop, view, panels };
}
