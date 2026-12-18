import { useMemo } from "react";

type Tool = { command: string; start?: string; end?: string };
type Entry = { index: number; time: string } & ({ tools: Tool[] } | { message: string });

/** 将日志墙钟转为当日秒数，仅用于计算非负间隔。 */
function seconds(time: string) {
  const [hour, minute, second] = time.split(":").map(Number);
  return hour * 3600 + minute * 60 + second;
}

/** 仅在同一调用内按命令原文配对，重复执行的命令各保留一条。 */
function parseFeed(text: string) {
  const entries: Entry[] = [];
  const pending = new Map<string, Tool[]>();
  let group: Tool[] | undefined;
  let message: { message: string } | undefined;
  let skipContinuation = false;
  for (const [index, line] of text.split("\n").entries()) {
    if (/\[kc-invocation-(start|end)\]/.test(line)) {
      pending.clear();
      group = undefined;
      message = undefined;
      skipContinuation = !line.includes("[kc-invocation-start]");
      continue;
    }
    if (/^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d|^\[Runner\]/.test(line)) {
      message = undefined;
      skipContinuation = true;
      continue;
    }
    const stamp = line.match(/^\[(\d\d:\d\d:\d\d)\]\s*/);
    const time = stamp?.[1] ?? "";
    const body = line.slice(stamp?.[0].length ?? 0);
    const event = body.match(/^\[agent tool\]\s*(?:(command|command execution):\s*)?(.*)$/);
    if (event) {
      message = undefined;
      skipContinuation = true;
      const [, kind, command] = event;
      const queue = pending.get(command) ?? [];
      const ending = kind === "command execution";
      const previous = ending ? queue.shift() : undefined;
      if (previous) {
        previous.end = time;
        continue;
      }
      const tool = ending ? { command, end: time } : { command, start: time };
      if (kind === "command") {
        queue.push(tool);
        pending.set(command, queue);
      }
      if (!group) {
        group = [];
        entries.push({ index, time, tools: group });
      }
      group.push(tool);
      continue;
    }
    if (!line.trim()) continue;
    if (!stamp && !body.startsWith("[agent ")) {
      if (message) {
        message.message += "\n" + body;
        continue;
      }
      if (skipContinuation) continue;
    }
    group = undefined;
    skipContinuation = false;
    const entry = { index, time, message: body };
    message = entry;
    entries.push(entry);
  }
  return entries;
}

/** 结束标记不包含退出码，避免推断命令成功。 */
function ToolRow({ tool }: { tool: Tool }) {
  const elapsed = tool.start && tool.end ? seconds(tool.end) - seconds(tool.start) : -1;
  return (
    <div className="space-y-1 py-2">
      <div className="text-xs text-muted-foreground tabular-nums">
        {tool.start || tool.end} · {tool.end === undefined ? "未记录结束" : "已结束"}
        {elapsed >= 0 && ` · ${elapsed} 秒`}
      </div>
      <code className="block text-xs break-all whitespace-pre-wrap">{tool.command}</code>
    </div>
  );
}

/** 按写入顺序展示进度，工具详情只在展开或切换视图后显示。 */
export function AgentLogFeed({ text, toolsOnly }: { text: string; toolsOnly: boolean }) {
  const entries = useMemo(() => parseFeed(text), [text]);
  const visible = toolsOnly ? entries.filter((entry) => "tools" in entry) : entries;
  if (!visible.length) {
    return <p className="p-3 text-sm text-muted-foreground">
      {toolsOnly ? "暂无工具调用" : "暂无 Agent 动态"}，可在完整日志中查看原始记录。
    </p>;
  }
  return visible.map((entry) => {
    if ("message" in entry) {
      return (
        <div key={entry.index} className="flex gap-3 px-3 py-2 text-sm leading-6">
          <span className="text-xs leading-6 text-muted-foreground tabular-nums">{entry.time}</span>
          <p className="min-w-0 whitespace-pre-wrap [overflow-wrap:anywhere]">{entry.message}</p>
        </div>
      );
    }
    const rows = entry.tools.map((tool, i) => <ToolRow key={i} tool={tool} />);
    return toolsOnly ? <div key={entry.index} className="divide-y px-3">{rows}</div> : (
      <details key={entry.index} className="bg-muted/50 px-3">
        <summary className="cursor-pointer py-2 text-xs text-muted-foreground">
          {entry.time} · {entry.tools.length} 次工具调用
        </summary>
        <div className="divide-y">{rows}</div>
      </details>
    );
  });
}
