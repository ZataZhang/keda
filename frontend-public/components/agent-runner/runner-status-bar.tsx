// Dashboard 顶部 runner 状态条：配置摘要 + gh CLI 健康探测（只读，FR-2）。

import { useEffect, useState } from "react";

import { Popover } from "radix-ui";
import { ChevronDown } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchRunnerHealth, fetchRunnerStatus } from "@/lib/api/agentRunner";
import type { RunnerHealthStatus, RunnerStatusSummary } from "@/lib/api/types";

type StatusState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; status: RunnerStatusSummary; health: RunnerHealthStatus | null };

/**
 * runner 状态条：数据来自既有 `/agent-runner/status` 与 `/health` 端点。
 *
 * 读取失败时降级为一行提示而非白屏，不阻塞下方监控主视图。
 */
export function RunnerStatusBar() {
  const [state, setState] = useState<StatusState>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        const status = await fetchRunnerStatus();
        if (controller.signal.aborted) return;
        let health: RunnerHealthStatus | null = null;
        try {
          health = await fetchRunnerHealth();
        } catch {
          // 健康探测失败按降级展示处理，不掩盖 status 主体。
        }
        if (controller.signal.aborted) return;
        setState({ kind: "ready", status, health });
      } catch (error: unknown) {
        if (controller.signal.aborted) return;
        setState({
          kind: "error",
          message: error instanceof Error ? error.message : "无法读取 runner 状态。",
        });
      }
    })();
    return () => {
      controller.abort();
    };
  }, []);

  if (state.kind === "loading") {
    return <Skeleton className="h-7 w-32" data-testid="runner-status-bar" />;
  }
  if (state.kind === "error") {
    return (
      <div
        className="flex items-center gap-2 rounded-md border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300"
        data-testid="runner-status-bar"
      >
        <span>runner 状态不可用：{state.message}</span>
      </div>
    );
  }

  const { status, health } = state;
  const ghOk = health?.gh_cli_available ?? false;
  const degraded = health !== null && health.status === "degraded";
  const enabledRepos = status.repositories.filter((repo) => repo.enabled);

  const healthy = ghOk && !degraded;
  const healthText = !health ? "健康探测失败" : healthy ? "gh 正常" : "gh 降级";
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button
          type="button"
          data-testid="runner-status-bar"
          className="inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-muted aria-expanded:bg-muted"
        >
          <span
            aria-hidden
            className={
              healthy
                ? "size-1.5 rounded-full bg-emerald-600 dark:bg-emerald-400"
                : "size-1.5 rounded-full bg-amber-600 dark:bg-amber-400"
            }
          />
          Runner · {healthText} · {enabledRepos.length} 个仓库
          <ChevronDown className="size-3.5" />
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          align="start"
          sideOffset={6}
          collisionPadding={12}
          aria-label="Runner 状态"
          className="z-50 w-80 max-w-[calc(100vw-24px)] rounded-lg border bg-popover p-4 text-sm text-popover-foreground shadow-md"
        >
          <strong>Runner 状态</strong>
          <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-right text-xs break-all [&>dt]:text-left [&>dt]:text-muted-foreground">
            <dt>运行模式</dt>
            <dd>{status.daemon_mode ? "daemon 模式" : "前台模式"}</dd>
            <dt>默认并行上限</dt>
            <dd>{status.config.max_concurrent_issues}</dd>
            <dt>默认 Agent</dt>
            <dd>
              <code>{status.config.default_agent}</code>
            </dd>
            <dt>标签</dt>
            <dd>
              <code>
                {status.config.ready_label} → {status.config.running_label}
              </code>
            </dd>
            <dt>全局自动合并</dt>
            <dd>{status.config.auto_merge ? "开" : "关"}</dd>
            <dt>autopilot</dt>
            <dd>{status.config.autopilot_enabled ? "开" : "关"}</dd>
            <dt>远端分支</dt>
            <dd>
              <code>
                {status.config.remote}:{status.config.base_branch}
              </code>
            </dd>
          </dl>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
