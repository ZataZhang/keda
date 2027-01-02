import "../assets/prototype-chrome.js";
import React, { useState, useMemo, useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { ThemeProvider } from "next-themes";
import { AppShell } from "@/components/layout/app-shell";
import {
  ConsolePage,
  ConsolePageHeader,
  ConsoleToolbar,
  consoleTabClassName,
} from "@/components/layout/console-page";
import { TaskWorkspace } from "@/components/dashboard/task-workspace";
import { Button } from "@/components/ui/button";
import {
  RefreshCw,
  Settings,
  CheckCircle2,
  AlertCircle,
  GitBranch,
} from "lucide-react";

const examples = [
  [
    "atlas",
    380,
    "下载聊天记录与生成文件",
    "blocked",
    "verifier",
    "确认异常处理边界",
    "断网时旧文件完好。写入、清空和删除都被拒绝时，可能留下临时文件。",
  ],
  [
    "atlas",
    802,
    "跨仓库协调合并",
    "failed",
    "supervisor",
    "选择审计来源",
    "还缺少能证明写入凭据独占的可信记录。",
  ],
  [
    "lumen",
    380,
    "在测试站验证组织技能",
    "blocked",
    "fix",
    "补充测试权限",
    "当前身份不能读取组织空间或上传技能。",
  ],
  [
    "atlas",
    381,
    "查询定时任务和运行记录",
    "waiting",
    "implementation",
    "",
    "等待上游 #380",
  ],
  [
    "atlas",
    382,
    "检索文件、历史版本与知识库",
    "waiting",
    "implementation",
    "",
    "等待上游 #381",
  ],
  [
    "atlas",
    383,
    "提交和跟踪工作台任务",
    "waiting",
    "implementation",
    "",
    "等待上游 #382",
  ],
  ["lumen", 51, "灰度发布组织技能", "waiting", "publish", "", "等待测试站评测"],
  ["lumen", 66, "复核接口文档中的示例", "running", "review", "", "正在审核"],
  [
    "atlas",
    67,
    "重放中断恢复测试",
    "running",
    "implementation",
    "",
    "正在核对回执",
  ],
  ["atlas", 68, "记录上次验收结果", "completed", "closeout", "", "已合入主线"],
];
const questions = {
  "atlas#380": {
    q: "系统无法清理临时文件时，允许保留残留并报告失败吗？",
    tried:
      "5 轮修复后，网页和命令行下载的表格内容一致。模拟断网时旧文件未改动。独立复核仍有 1 项阻塞。",
    options: ["保留旧文件并报告残留", "维持零残留要求", "补充处理意见"],
    detail: [
      "返回失败，提示临时文件位置和可能残留的数据。提交结果不明时先核对，禁止盲目重试。",
      "保持阻塞，等待能在该环境下保证清理的方案。",
      "记录补充要求，交还需求负责人核对。",
    ],
    next: "生成范围调整建议，在原需求中核准后重新验证。",
    links: [
      "#381 定时任务 · 直接等待",
      "#382 文件检索 · 等待 #381",
      "#383 工作台 · 等待 #382",
    ],
  },
  "atlas#802": {
    q: "由谁提供跨仓合并的审计证明？",
    tried: "仓库保护和提交来源已核对，仍无法证实旧请求已结束。",
    options: ["由仓库管理员提供审计记录", "接入受信任的审计服务", "维持阻塞"],
    detail: [
      "等待管理员提供可核实的记录。缺项时继续拒绝写入。",
      "须先核实服务身份和证据来源。",
      "暂不选择来源，继续停写。",
    ],
    next: "记录来源选择，等待实际凭证核验。",
    links: [],
  },
  "lumen#380": {
    q: "测试账号缺少哪些权限？",
    tried:
      "已核对登录状态。缺少 workspaces:read 和 skills:write，尚未上传或执行评测。",
    links: ["#51 灰度发布 · 仍需独立授权"],
  },
};
const time = "2027-01-02T08:00:00+08:00";
/** 根据模拟回执派生列表，不改动真实任务或执行状态。 */
function makeTask(entry, receipts) {
  const [repo, id, title, status, phase, label, reason] = entry;
  const key = repo + "#" + id;
  return {
    repo_id: repo,
    repo_display_name: repo,
    issue_number: id,
    task_key: key,
    issue_title: title,
    status,
    pipeline_stage: status === "waiting" ? null : phase,
    executor_is_local: true,
    labels: repo === "atlas" ? ["source/prd"] : [],
    agent: "Codex",
    executor_host: "本机",
    started_at: status === "waiting" ? null : time,
    updated_at: time,
    duration_seconds: status === "waiting" ? null : 472,
    dependency_issues: status === "waiting" ? [id === 51 ? 380 : id - 1] : [],
    waiting_reason: status === "waiting" ? "dependency" : null,
    last_outcome: ["failed", "blocked"].includes(status) ? "failed" : null,
    status_reason: reason,
    blocking_reason: status === "blocked" ? reason : null,
    needsDecision: !!label && (!receipts[key] || receipts[key].stale),
    actionLabel: receipts[key]?.stale ? "需重新核对" : label,
    trace: questions[key]?.tried || reason,
    head_sha: "a71bd62f".repeat(5),
  };
}
/** 决策仅在当前版本预览，已受理不代表已执行或已验收。 */
function Decision({ task, receipt, save }) {
  const [pick, setPick] = useState(-1),
    [review, preview] = useState(false),
    [note, write] = useState(""),
    [drift, change] = useState(false),
    [busy, wait] = useState(false);
  const timer = useRef();
  const step = useRef();
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    step.current?.focus({ preventScroll: true });
    step.current?.scrollIntoView({ block: "nearest" });
  }, [review, receipt]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const info = questions[task.task_key];
  if (!info) return <p className="text-sm">{task.status_reason}</p>;
  function confirm() {
    wait(true);
    timer.current = setTimeout(() => {
      wait(false);
      preview(false);
      drift
        ? save({ stale: true })
        : save({
            option: info.options[pick],
            note,
            next: pick === 0 ? info.next : info.detail[pick],
          });
    }, 450);
  }
  return (
    <div className="space-y-4 pb-10 text-sm leading-6" data-decision-panel="">
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          {task.task_key} · {receipt?.stale ? "原版本" : "版本"} a71bd62
        </span>
        <span>仅演示 · 不会写入仓库</span>
      </div>
      <div className="space-y-3 rounded-lg border p-4">
        <div className="flex items-center gap-2 text-xs font-medium text-primary">
          <AlertCircle size={15} />
          {task.actionLabel}
        </div>
        <h3 className="text-base font-semibold">{info.q}</h3>
        <p className="text-muted-foreground">{info.tried}</p>
        {!!info.links.length && (
          <details>
            <summary className="font-medium text-primary">
              <GitBranch className="mr-1 inline size-4" />
              影响 {info.links.length} 项下游任务
            </summary>
            <ul className="mt-2 border-l pl-4 text-muted-foreground">
              {info.links.map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
          </details>
        )}
      </div>
      <div ref={step} tabIndex={-1} className="outline-none">
        {receipt && !receipt.stale ? (
          <section
            role="status"
            className="space-y-2 rounded-lg border bg-muted/40 p-4"
          >
            <b className="flex items-center gap-2">
              <CheckCircle2 size={17} />
              已记录 · {receipt.option}
            </b>
            {receipt.note && <p className="break-all">{receipt.note}</p>}
            <p>{receipt.next}</p>
            <p>尚未验收或合并，下游继续等待。</p>
          </section>
        ) : !info.options ? (
          <div>
            <b>需管理员授权</b>
            <p>
              请在原测试站核对账号范围。看板不能代为授予权限，也不会发布生产版本。
            </p>
          </div>
        ) : receipt?.stale ? (
          <div role="alert" className="rounded-lg border p-4">
            <b>版本已变化，本次决定未提交</b>
            <p>当前版本 c9248f1。请重新读取证据，再做决定。没有触发返工。</p>
          </div>
        ) : review ? (
          <section className="space-y-3 rounded-lg border p-4">
            <b>确认你的选择</b>
            <div>{info.options[pick]}</div>
            {note && <p className="break-all">{note}</p>}
            <p>{pick === 0 ? info.next : info.detail[pick]}</p>
            <p className="text-muted-foreground">
              仅限 {task.task_key} 的当前版本。不会放宽门禁或自动合并。
            </p>
            <label className="block text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={!!drift}
                onChange={(e) => change(e.target.checked)}
              />{" "}
              模拟提交前版本变化
            </label>
            <div className="flex justify-end gap-2">
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => {
                  preview(false);
                  change(false);
                }}
              >
                返回修改
              </Button>
              <Button disabled={busy} onClick={confirm}>
                {busy ? "正在核对…" : "确认提交"}
              </Button>
            </div>
          </section>
        ) : (
          <fieldset className="space-y-2">
            <legend className="mb-2 font-semibold">你的决定</legend>
            {info.options.map((o, i) => (
              <label
                key={o}
                className={
                  "flex cursor-pointer items-start gap-3 rounded-lg border p-3 " +
                  (pick === i
                    ? "border-primary bg-primary/5"
                    : "hover:bg-muted/40")
                }
              >
                <input
                  className="mt-1.5 accent-primary"
                  type="radio"
                  name="resolution"
                  checked={pick === i}
                  onChange={() => {
                    setPick(i);
                    write("");
                  }}
                />
                <span>
                  <span className="font-medium">{o}</span>
                  {i === 0 && (
                    <span className="ml-2 rounded bg-primary/10 px-1.5 py-0.5 text-xs text-primary">
                      推荐
                    </span>
                  )}
                  <span className="block text-xs leading-5 text-muted-foreground">
                    {info.detail[i]}
                  </span>
                </span>
              </label>
            ))}
            {pick === 2 && task.issue_number === 380 && (
              <textarea
                aria-label="补充处理意见"
                value={note}
                onChange={(e) => write(e.target.value)}
                className="w-full rounded-lg border p-3"
                placeholder="写下需要核对的要求"
              />
            )}
            <div className="flex justify-end pt-2">
              <Button
                onClick={() => preview(true)}
                disabled={
                  pick < 0 ||
                  (pick === 2 && task.issue_number === 380 && !note.trim())
                }
              >
                预览决定
              </Button>
            </div>
          </fieldset>
        )}
      </div>
    </div>
  );
}
/** 复用生产看板外壳、工作台、列表、列宽和抽屉，不连接服务。 */
function Demo() {
  const [receipts, update] = useState({}),
    [selection, choose] = useState(null);
  const summary = useMemo(
    () => ({ tasks: examples.map((row) => makeTask(row, receipts)) }),
    [receipts],
  );
  const task =
    summary.tasks.find((row) => row.task_key === selection?.task_key) || null;
  return (
    <AppShell>
      <ConsolePage className="runtime-console gap-2">
        <div className="board-heading flex flex-wrap items-center gap-3">
          <ConsolePageHeader title="任务中心" />
          <span className="text-xs text-muted-foreground">
            <span className="text-emerald-600">●</span> Runner · gh 正常 · 2
            个仓库
          </span>
          <span className="text-xs text-muted-foreground">
            演示数据 · 本地快照
          </span>
          <div className="ml-auto flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
            上次同步 09:40 · 每 30 分钟同步
            <Button variant="outline" size="sm" disabled>
              <RefreshCw />
              立即远端同步
            </Button>
            <Settings size={15} />
          </div>
        </div>
        <ConsoleToolbar className="border-b border-border">
          {["值守看板", "仓库监控", "定时任务"].map((v, i) => (
            <button key={v} className={consoleTabClassName(!i)} disabled>
              {v}
            </button>
          ))}
          <span className="ml-auto text-xs text-muted-foreground">
            开启独立窗口
          </span>
        </ConsoleToolbar>
        <TaskWorkspace
          summary={summary}
          selected={task}
          choose={choose}
          onIssueSynced={async () => false}
        >
          {task && (
            <Decision
              key={task.task_key}
              task={task}
              receipt={receipts[task.task_key]}
              save={(value) =>
                update((old) => ({ ...old, [task.task_key]: value }))
              }
            />
          )}
        </TaskWorkspace>
      </ConsolePage>
    </AppShell>
  );
}
window.fetch = () => Promise.reject(new Error("演示页面没有后端连接"));
// zview 将入口的父目录隔离在预览范围之外，使用说明代替越界导航。
if (location.pathname.startsWith("/preview/")) {
  const hub = document.querySelector("[data-prototype-chrome] a");
  hub.hidden = true;
  const guide = hub.nextElementSibling;
  guide.href = "#help";
  guide.onclick = (event) => {
    event.preventDefault();
    document.querySelector("#help").showModal();
  };
}
const mount = createRoot(document.querySelector("#prototype"));
let version = 0;
function reset() {
  mount.render(
    <ThemeProvider
      attribute="class"
      defaultTheme="light"
      storageKey="prototype-theme"
    >
      <Demo key={++version} />
    </ThemeProvider>,
  );
}
document.addEventListener("prototype:reset", reset);
reset();
