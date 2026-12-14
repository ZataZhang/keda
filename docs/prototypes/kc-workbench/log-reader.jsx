import React, { useState, useRef, useEffect } from "react";
import { Search, Copy, ArrowDown, ArrowUp, Pause, Play } from "lucide-react";
import { phases } from "./samples";

/** 由同一组阶段数据产生可定位、可回放的示例日志。 */
export function records(task, steps) {
  const messages = [
    ["Read issue #" + task.id, task.title, "Requirements ready"],
    ["Checkout issue-" + task.id, "Apply changes", "Commit " + task.sha],
    ["Collect tests", "Run checks", "Checks passed"],
    ["Load diff " + task.sha, "Review changes", "Review passed"],
    [
      "Compare evidence",
      "Expected " + task.sha,
      task.state === 0 ? "Actual 9cf32ab" : "Version matches",
      task.state === 0 ? "ERROR commit mismatch · 证据与最新提交不一致" : "Evidence stored",
    ],
  ];
  return steps.flatMap(({ start, seconds, index, status }) => {
    const lines = messages[index];
    const source = index === 1 || index === 3 ? task.agent : "Runner";
    return lines.map((text, i) => {
      const last = i === lines.length - 1;
      return {
        index,
        source,
        time: start + Math.round((seconds * i) / (lines.length - 1)),
        text: last && [1, 2].includes(status) ? "In progress…" : text,
        error: last && status === 0,
      };
    });
  });
}
export function LogReader({ task, steps, stage, selectStage }) {
  const [term, search] = useState(""),
    [source, pick] = useState(""),
    [cursor, move] = useState(0);
  const [follow, track] = useState(true),
    [tick, advance] = useState(0),
    [feedback, notify] = useState("");
  const box = useRef(null);
  const running = [1, 2].includes(task.state);
  const lines = records(task, steps);
  const last = lines.at(-1);
  for (let i = 1; i <= tick; i++)
    lines.push({
      ...last,
      time: last.time + i * 2,
      text: "[demo] " + phases[last.index] + " · waiting for output " + i,
    });
  const needle = term.trim().toLowerCase();
  const visible = lines
    .map((line, id) => ({ ...line, id }))
    .filter((line) => (stage < 0 || stage === line.index) && (!source || source === line.source));
  const hits = needle
    ? visible.filter((line) =>
        [line.text, line.source, phases[line.index]].join(" ").toLowerCase().includes(needle),
      )
    : [];
  const current = hits[cursor % hits.length];
  const error = lines.findIndex((line) => line.error);
  const visibleError = visible.some((line) => line.error);
  useEffect(() => {
    notify("");
  }, [term, source, stage, cursor]);
  useEffect(() => {
    if (!running || !follow || tick >= 60) return;
    const timer = setTimeout(() => advance((n) => n + 1), 2000);
    return () => clearTimeout(timer);
  }, [tick, follow, running]);
  useEffect(() => {
    const pane = box.current;
    if (current) pane.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
    else if (follow) pane.scrollTop = pane.scrollHeight;
  }, [current?.id, stage, source, follow, tick]);
  function find(value) {
    search(value);
    move(0);
    if (value) track(false);
  }
  function step(offset) {
    if (hits.length) move((cursor + offset + hits.length) % hits.length);
  }
  async function copy() {
    const focus = current?.id ?? (visibleError ? error : visible.at(-1)?.id);
    if (focus == null) return;
    const context = lines
      .slice(Math.max(0, focus - 3), focus + 3)
      .map((l) => "+" + l.time + "s " + l.source + " " + phases[l.index] + " " + l.text);
    try {
      await navigator.clipboard.writeText(
        [task.repo + "#" + task.id + " · " + task.sha, ...context].join("\n"),
      );
      notify("已复制 " + context.length + " 行上下文");
    } catch {
      notify("无法访问剪贴板，请手动选中日志复制");
    }
  }
  return (
    <div className="reader">
      <div className="log-tools">
        <select
          aria-label="日志阶段"
          value={stage}
          onChange={(e) => {
            selectStage(+e.target.value);
            move(0);
          }}
        >
          <option value="-1">全部阶段</option>
          {steps.map((s) => (
            <option value={s.index} key={s.index}>
              {phases[s.index]}
            </option>
          ))}
        </select>
        <select
          aria-label="日志来源"
          value={source}
          onChange={(e) => {
            pick(e.target.value);
            move(0);
          }}
        >
          <option value="">全部来源</option>
          {[...new Set(lines.map((l) => l.source))].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        {error >= 0 && (
          <button
            className="s0"
            onClick={() => {
              selectStage(-1);
              pick("");
              find("ERROR");
            }}
          >
            定位错误
          </button>
        )}
        {running && (
          <button
            onClick={() => {
              if (!follow) find("");
              track(!follow);
            }}
          >
            {follow ? <Pause /> : <Play />}
            {follow ? "暂停跟随" : "继续跟随"}
          </button>
        )}
      </div>
      <div className="log-search">
        <Search />
        <input
          type="search"
          placeholder="查找日志"
          aria-label="查找日志"
          value={term}
          onChange={(e) => find(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") step(e.shiftKey ? -1 : 1);
            if (e.key === "Escape") {
              e.stopPropagation();
              find("");
            }
          }}
        />
        <small>{needle ? (hits.length ? cursor + 1 : 0) + "/" + hits.length : visible.length + " 行"}</small>
        <button aria-label="上一处" disabled={!hits.length} onClick={() => step(-1)}>
          <ArrowUp />
        </button>
        <button aria-label="下一处" disabled={!hits.length} onClick={() => step(1)}>
          <ArrowDown />
        </button>
      </div>
      <div
        className="log-lines"
        tabIndex={0}
        ref={box}
        onWheel={(e) => {
          if (e.deltaY < 0) track(false);
        }}
      >
        {visible.map((l) => (
          <div key={l.id} aria-current={current?.id === l.id} className={l.error ? "s0" : ""}>
            <small>{l.id + 1}</small>
            <small>+{l.time}s</small>
            <span title={phases[l.index]}>{l.source}</span>
            <span>{l.text}</span>
          </div>
        ))}
        {!visible.length && <p>该阶段没有此来源的日志。</p>}
      </div>
      <div className="log-tools">
        <button onClick={copy} disabled={!visible.length || (!!needle && !current)}>
          <Copy />
          复制{!current && visibleError ? "错误" : ""}上下文
        </button>
        <small role="status">
          {feedback ||
            (running ? "模拟输出 · " + (tick >= 60 ? "已结束" : follow ? "跟随中" : "已暂停") : "历史日志")}
        </small>
      </div>
    </div>
  );
}
