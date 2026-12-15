"use client";

import { useEffect, useState, type ReactElement } from "react";
import { Tabs } from "radix-ui";
import { consoleTabClassName } from "@/components/layout/console-page";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import { fetchConsoleLoopDetail } from "@/lib/api/console";
import type { ConsoleLoopDetail, ConsoleLoopEntry } from "@/lib/api/types";
import { formatLocalDateTime } from "@/lib/utils";

/** 只标明确出现的标签，不从全局开关推断单次合并结果。 */
export function mergeHint(labels: string[], config?: ConsoleLoopDetail) {
  return [
    labels.includes(config?.auto_merge_label ?? "auto-merge") && "自动合并",
    labels.includes(config?.prd_auto_merge_label ?? "prd-auto-merge") && "PRD 自动合并",
  ]
    .filter(Boolean)
    .join(" · ");
}

/** 详情随侧栏挂载，每次打开重新读取配方。 */
export function LoopDetailSheet({ loop, children }: { loop: ConsoleLoopEntry; children: ReactElement }) {
  return (
    <Sheet>
      <SheetTrigger asChild>{children}</SheetTrigger>
      <SheetContent className="w-full gap-0 sm:max-w-2xl">
        <LoopDetails snapshot={loop} />
      </SheetContent>
    </Sheet>
  );
}

/** 用一致的键值布局展示长路径、表达式和诊断原文。 */
function Fields({ values }: { values: Record<string, string | null | undefined> }) {
  return (
    <dl className="divide-y text-sm">
      {Object.entries(values).map(([label, value]) => (
        <div key={label} className="grid grid-cols-[6rem_minmax(0,1fr)] gap-3 py-3">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="[overflow-wrap:anywhere] whitespace-pre-wrap tabular-nums">{value || "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

/** 接口暂不可用时仍允许核对列表中的注册配置。 */
function LoopDetails({ snapshot }: { snapshot: ConsoleLoopEntry }) {
  const [detail, setDetail] = useState<ConsoleLoopDetail>();
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    fetchConsoleLoopDetail(snapshot.id)
      .then((result) => {
        if (active) setDetail(result);
      })
      .catch(() => {
        if (active) setError(true);
      });
    return () => {
      active = false;
    };
  }, [snapshot.id]);
  const loop = detail?.loop ?? snapshot;
  const labels = [...new Set([...loop.labels, ...(detail?.recipe_labels ?? [])])];
  const hint = mergeHint(labels, detail);
  return (
    <>
      <SheetHeader className="px-5 pt-6 pr-12 sm:px-7 sm:pr-14">
        <SheetDescription className="break-all">
          {loop.repo_id} · {loop.enabled ? "启用中" : "已暂停"} · {loop.agent}
        </SheetDescription>
        <SheetTitle className="text-xl [overflow-wrap:anywhere]">{loop.id}</SheetTitle>
      </SheetHeader>
      <Tabs.Root defaultValue="任务内容" className="flex min-h-0 flex-1 flex-col">
        <Tabs.List aria-label="定时任务详情" className="flex border-b px-2 sm:px-4">
          {["任务内容", "执行配置", "触发记录"].map((name) => (
            <Tabs.Trigger
              key={name}
              value={name}
              className={
                consoleTabClassName(false) +
                " data-[state=active]:border-primary data-[state=active]:text-primary"
              }
            >
              {name}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        <Tabs.Content value="任务内容" className="min-h-0 space-y-5 overflow-y-auto p-5 sm:p-7">
          <div className="space-y-2 rounded-lg bg-muted/50 p-4 text-xs text-muted-foreground">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <strong className="text-sm text-foreground">
                {hint
                  ? "任务标签 · " + hint
                  : detail && !detail.recipe_error
                    ? "未指定自动合并标签"
                    : "合并策略待核对"}
              </strong>
              {detail && (
                <span>
                  全局自动合并 {detail.auto_merge ? "开" : "关"} · Autopilot {detail.autopilot ? "开" : "关"}
                </span>
              )}
            </div>
            <p>实际合并仍取决于 PR 检查、审批要求和分支保护。</p>
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold">任务模板</h3>
            <p className="mb-4 text-xs text-muted-foreground">
              显示当前配方原文，保留变量，未执行预处理命令。
            </p>
            {detail?.body ? (
              <pre className="font-sans text-sm leading-6 [overflow-wrap:anywhere] whitespace-pre-wrap">
                {detail.body}
              </pre>
            ) : (
              <p role="status" className="text-sm text-muted-foreground">
                {error
                  ? "无法加载详情，可在执行配置中查看注册信息，关闭后重试。"
                  : detail
                    ? detail.recipe_error || "模板正文为空"
                    : "正在读取任务模板…"}
              </p>
            )}
          </div>
        </Tabs.Content>
        <Tabs.Content value="执行配置" className="min-h-0 overflow-y-auto px-5 py-2 sm:px-7">
          <Fields
            values={{
              执行计划: loop.schedule_kind + " · " + loop.schedule_expression,
              计划时区: loop.timezone_name || "未指定",
              执行器: loop.agent,
              推进方式: loop.managed_by,
              产出: loop.output,
              任务类型: loop.issue_type,
              优先级: loop.priority,
              注册标签: loop.labels.join(" · "),
              配方标签: detail && !detail.recipe_error ? detail.recipe_labels.join(" · ") : "未读取",
              自动入队: loop.queue_ready ? "是" : "否",
              跳过条件: loop.skip_when,
              配方路径: loop.recipe_path,
            }}
          />
        </Tabs.Content>
        <Tabs.Content value="触发记录" className="min-h-0 overflow-y-auto p-5 sm:p-7">
          <p className="text-xs text-muted-foreground">仅展示最新记录和累计次数，时间按本地时区显示。</p>
          <Fields
            values={{
              累计触发: loop.fire_count + " 次",
              下次触发: loop.enabled ? formatLocalDateTime(loop.next_fire_at) : "已暂停",
              上次触发: loop.last_fire_at ? formatLocalDateTime(loop.last_fire_at) : "尚未触发",
              最近跳过: loop.last_skip_reason,
              最近错误: loop.last_error,
              创建时间: formatLocalDateTime(loop.created_at),
            }}
          />
        </Tabs.Content>
      </Tabs.Root>
    </>
  );
}
