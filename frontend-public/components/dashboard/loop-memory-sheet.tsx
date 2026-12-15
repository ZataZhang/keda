"use client";

import { useCallback, useState } from "react";
import { AlertTriangle, BookOpenText, Brain, RefreshCw, Save, ShieldCheck, Trash2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { ApiRequestError } from "@/lib/api/client";
import {
  deleteConsoleLoopMemoryEntry,
  fetchConsoleLoopMemory,
  patchConsoleLoopMemoryEntry,
  patchConsoleLoopMemorySettings,
} from "@/lib/api/console";
import type { ConsoleLoopEntry, ConsoleLoopMemoryEntry, ConsoleLoopMemory } from "@/lib/api/types";
import { formatLocalDateTime } from "@/lib/utils";

/** 在真实 loop 行内打开其管理 Sheet。 */
export function LoopMemoryControl({ loop }: { loop: ConsoleLoopEntry }) {
  return <LoopMemorySheet loop={loop} />;
}

/** 从定时任务行进入 loop 记忆管理，并通过生产 API 持久化更正。 */
function LoopMemorySheet({ loop }: { loop: ConsoleLoopEntry }) {
  const [open, setOpen] = useState(false);
  const [memory, setMemory] = useState<ConsoleLoopMemory | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [editEntry, setEditEntry] = useState<ConsoleLoopMemoryEntry | null>(null);
  const [deleteEntry, setDeleteEntry] = useState<ConsoleLoopMemoryEntry | null>(null);
  const [draftText, setDraftText] = useState("");
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      setMemory(await fetchConsoleLoopMemory(loop.id));
      setLoadError(null);
    } catch (error: unknown) {
      setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      setLoading(false);
    }
  }, [loop.id]);

  /** 打开面板时读取当前任务的记忆。 */
  function handleSheetOpenChange(nextOpen: boolean) {
    setOpen(nextOpen);
    if (nextOpen) void refresh();
  }

  /** 用打开时读取的 revision 提交条目更正，409 时保留草稿。 */
  async function saveEdit() {
    if (!memory || !editEntry) return;
    setSaving(true);
    setConflictMessage(null);
    try {
      setMemory(await patchConsoleLoopMemoryEntry(loop.id, editEntry.entry_id, {
        expected_revision: memory.revision,
        action: "update",
        text: draftText,
      }));
      setEditEntry(null);
    } catch (error: unknown) {
      setConflictMessage(errorMessage(error, "保存失败"));
    } finally {
      setSaving(false);
    }
  }

  /** 冲突后在弹窗内读取最新版本，保留用户输入供其核对。 */
  async function refreshEdit() {
    if (!editEntry) return;
    setLoading(true);
    try {
      const latest = await fetchConsoleLoopMemory(loop.id);
      setMemory(latest);
      const currentEntry = latest.entries.find((entry) => entry.entry_id === editEntry.entry_id && entry.state === "active");
      if (!currentEntry) {
        setConflictMessage("该经验已被更改或移除，请复制草稿后关闭弹窗。");
      } else {
        setEditEntry(currentEntry);
        setConflictMessage(null);
        setLoadError(null);
      }
    } catch (error: unknown) {
      setConflictMessage(errorMessage(error, "刷新失败"));
    } finally {
      setLoading(false);
    }
  }

  /** 按当前 revision 停用条目。 */
  async function disableEntry(entry: ConsoleLoopMemoryEntry) {
    if (!memory) return;
    setSaving(true);
    setConflictMessage(null);
    try {
      setMemory(await patchConsoleLoopMemoryEntry(loop.id, entry.entry_id, {
        expected_revision: memory.revision,
        action: "disable",
      }));
    } catch (error: unknown) {
      setConflictMessage(errorMessage(error, "停用失败"));
    } finally {
      setSaving(false);
    }
  }

  /** 在确认 Dialog 中执行逻辑删除。 */
  async function confirmDelete() {
    if (!memory || !deleteEntry) return;
    setSaving(true);
    setConflictMessage(null);
    try {
      setMemory(await deleteConsoleLoopMemoryEntry(loop.id, deleteEntry.entry_id, memory.revision));
      setDeleteEntry(null);
    } catch (error: unknown) {
      setConflictMessage(errorMessage(error, "删除失败"));
    } finally {
      setSaving(false);
    }
  }

  /** 更新一个记忆开关，不改动 loop 的调度状态。 */
  async function changeSetting(setting: "learning_enabled" | "use_enabled", value: boolean) {
    if (!memory) return;
    setSaving(true);
    setConflictMessage(null);
    try {
      setMemory(await patchConsoleLoopMemorySettings(loop.id, {
        expected_revision: memory.revision,
        [setting]: value,
      }));
    } catch (error: unknown) {
      setConflictMessage(errorMessage(error, "设置更新失败"));
    } finally {
      setSaving(false);
    }
  }

  const activeEntries = memory?.entries.filter((entry) => entry.state === "active") ?? [];
  const hasConflict = conflictMessage !== null;

  return (
    <>
      <Sheet open={open} onOpenChange={handleSheetOpenChange}>
        <SheetTrigger asChild>
          <Button size="sm" variant="ghost" className="px-2 text-xs" data-testid={`loop-memory-open-${loop.id}`}>
            <BookOpenText size={13} aria-hidden /> 记忆
          </Button>
        </SheetTrigger>
        <SheetContent side="right" className="w-full overflow-y-auto p-0 sm:max-w-2xl" data-testid="loop-memory-sheet">
          <SheetHeader className="border-b border-slate-200 pr-12 dark:border-slate-800">
            <div className="flex items-center gap-2 text-xs font-medium uppercase tracking-wide text-indigo-600 dark:text-indigo-300">
              <Brain size={14} aria-hidden /> 本机 Loop 记忆
            </div>
            <SheetTitle className="text-xl">{loop.id}</SheetTitle>
            <SheetDescription>
              {loop.repo_id} · 同一仓库的不同 loop 身份彼此隔离。记忆不会自动同步到其他机器。
            </SheetDescription>
          </SheetHeader>

          <div className="space-y-5 px-4 pb-8 sm:px-6">
            <div className="flex flex-wrap items-center gap-2 pt-4">
              <Button size="sm" variant="outline" disabled={loading} onClick={() => void refresh()}>
                <RefreshCw size={13} aria-hidden className={loading ? "animate-spin" : undefined} />
                刷新
              </Button>
              <Badge variant={memory?.worker_status === "running" ? "ready" : "blocked"}>
                学习进程：{workerLabel(memory?.worker_status)}
              </Badge>
              {memory ? <Badge variant="supervising">revision {memory.revision}</Badge> : null}
            </div>

            {loadError ? (
              <div className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-200" role="alert">
                记忆读取失败：{loadError}
                <Button size="sm" variant="outline" className="ml-2" onClick={() => void refresh()}>重试</Button>
              </div>
            ) : null}
            {conflictMessage ? (
              <div className="flex gap-2 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-100" role="alert" data-testid="loop-memory-conflict">
                <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden />
                <div className="min-w-0 flex-1">
                  <p className="font-medium">{hasConflict && conflictMessage.includes("409") ? "版本已变化，草稿仍保留" : "操作未完成"}</p>
                  <p className="mt-1 break-words text-xs">{conflictMessage}</p>
                  <Button size="sm" variant="outline" className="mt-2" onClick={() => void refresh()}>刷新当前版本</Button>
                </div>
              </div>
            ) : null}

            {memory ? (
              <>
                <section className="grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="记忆状态">
                  <StatusCell label="上轮结果" value={outcomeLabel(memory.last_outcome)} />
                  <StatusCell label="来源覆盖" value={coverageLabel(memory.source_coverage)} />
                  <StatusCell label="待整理" value={`${memory.pending_count}`} />
                  <StatusCell label="延期" value={`${memory.deferred_count}`} />
                </section>

                {memory.learning_status === "deferred" ? (
                  <p className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
                    没有可用的强只读执行器或任务已延期。可在本机运行 <code>kc memory process --once</code> 推进队列。
                  </p>
                ) : null}
                {memory.learning_status === "pending" ? (
                  <p className="rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-800 dark:border-sky-900 dark:bg-sky-950/30 dark:text-sky-200">
                    真实运行结果已保存；摘要可能稍后更新，当前轮次不会等待学习。
                  </p>
                ) : null}

                <section className="space-y-3 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
                  <div className="flex items-start gap-2">
                    <ShieldCheck size={16} className="mt-0.5 text-emerald-600 dark:text-emerald-300" aria-hidden />
                    <div>
                      <h3 className="text-sm font-semibold">交接摘要</h3>
                      <p className="mt-1 whitespace-pre-wrap text-sm leading-6 text-slate-700 dark:text-slate-300">
                        {memory.summary || "还没有整理后的摘要。新一轮仍会收到摘要游标之后的真实结果。"}
                      </p>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-500">
                    <span>已覆盖事件 {memory.covered_event_cursor}</span>
                    <span>最新事件 {memory.latest_event_cursor}</span>
                    {memory.has_older_events ? <span>还有较早来源等待整理</span> : null}
                  </div>
                </section>

                <section className="space-y-3" aria-label="记忆开关">
                  <h3 className="text-sm font-semibold">记忆开关</h3>
                  <MemoryToggle
                    label="后台学习"
                    description="暂停后继续保存真实结果，但不调用模型整理。"
                    checked={memory.settings.learning_enabled}
                    disabled={saving}
                    onChange={(value) => void changeSetting("learning_enabled", value)}
                  />
                  <MemoryToggle
                    label="下轮使用"
                    description="关闭后仍记录结果；下一轮不注入这份摘要与经验。"
                    checked={memory.settings.use_enabled}
                    disabled={saving}
                    onChange={(value) => void changeSetting("use_enabled", value)}
                  />
                  <p className="text-[11px] text-slate-500">暂停记忆不会暂停业务 loop。学习进程与业务调度独立。</p>
                </section>

                <section className="space-y-3" aria-label="经验条目">
                  <div className="flex items-center justify-between">
                    <h3 className="text-sm font-semibold">同 loop 经验</h3>
                    <span className="text-xs text-slate-500">{activeEntries.length} 条启用</span>
                  </div>
                  {activeEntries.length === 0 ? (
                    <div className="rounded-md border border-dashed border-slate-300 px-4 py-6 text-center text-sm text-slate-500 dark:border-slate-700" data-testid="loop-memory-empty">
                      当前没有启用中的经验。学习过程不会创建空 skill。
                    </div>
                  ) : activeEntries.map((entry) => (
                    <article key={entry.entry_id} className="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800" data-testid={`loop-memory-entry-${entry.entry_id}`}>
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={entry.origin === "human" ? "ready" : "secondary"}>{entry.origin === "human" ? "人工规则" : "自动整理"}</Badge>
                        <span className="text-[11px] text-slate-500">{entry.applicability || "同 loop"}</span>
                        {entry.observed_at ? <span className="ml-auto text-[11px] text-slate-500">观察于 {formatLocalDateTime(entry.observed_at)}</span> : null}
                      </div>
                      <p className="whitespace-pre-wrap text-sm leading-6">{entry.text}</p>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button size="sm" variant="outline" disabled={saving} onClick={() => { setDraftText(entry.text); setEditEntry(entry); setConflictMessage(null); }}>更正</Button>
                        <Button size="sm" variant="outline" disabled={saving} onClick={() => void disableEntry(entry)}>停用</Button>
                        <Button size="sm" variant="ghost" className="text-red-700 dark:text-red-300" disabled={saving} onClick={() => { setDeleteEntry(entry); setConflictMessage(null); }}>
                          <Trash2 size={13} aria-hidden /> 逻辑删除
                        </Button>
                      </div>
                    </article>
                  ))}
                </section>

                <section className="space-y-2" aria-label="近期来源">
                  <h3 className="text-sm font-semibold">近期来源</h3>
                  {memory.sources.length === 0 ? (
                    <p className="text-xs text-slate-500">暂无来源事件。</p>
                  ) : memory.sources.map((source) => (
                    <div key={source.event_id} className="flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
                      <Badge variant="outline">{source.kind}</Badge>
                      <code>{source.source_run_id}</code>
                      <time dateTime={source.occurred_at}>{formatLocalDateTime(source.occurred_at)}</time>
                    </div>
                  ))}
                </section>
              </>
            ) : loading ? (
              <div className="space-y-3" aria-label="记忆加载中">
                <div className="h-16 animate-pulse rounded-md bg-muted" />
                <div className="h-32 animate-pulse rounded-md bg-muted" />
              </div>
            ) : null}
          </div>
        </SheetContent>
      </Sheet>

      <Dialog open={editEntry !== null} onOpenChange={(nextOpen) => { if (!nextOpen && !saving) setEditEntry(null); }}>
        <DialogContent data-testid="loop-memory-edit-dialog">
          <DialogHeader>
            <DialogTitle>更正经验</DialogTitle>
            <DialogDescription>更正会创建新版本，上一条保留为已替代记录。</DialogDescription>
          </DialogHeader>
          <Textarea
            value={draftText}
            onChange={(event) => setDraftText(event.target.value)}
            aria-label="更正后的经验内容"
            className="min-h-32"
            data-testid="loop-memory-edit-text"
          />
          {conflictMessage ? (
            <div className="space-y-2 text-xs text-amber-700 dark:text-amber-300" role="alert">
              <p>{conflictMessage}。草稿保留；刷新后可按当前版本再次保存。</p>
              <Button size="sm" variant="outline" disabled={loading || saving} onClick={() => void refreshEdit()}>刷新当前版本</Button>
            </div>
          ) : null}
          <DialogFooter>
            <Button variant="outline" disabled={saving} onClick={() => setEditEntry(null)}>取消</Button>
            <Button disabled={saving || loading || hasConflict || !draftText.trim()} onClick={() => void saveEdit()}>
              <Save size={14} aria-hidden /> {saving ? "保存中…" : "保存新版本"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={deleteEntry !== null} onOpenChange={(nextOpen) => { if (!nextOpen && !saving) setDeleteEntry(null); }}>
        <DialogContent data-testid="loop-memory-delete-dialog">
          <DialogHeader>
            <DialogTitle>逻辑删除这条经验？</DialogTitle>
            <DialogDescription>后续上下文会排除该条，旧来源重放也不能自动恢复。原始运行记录与备份不会被物理清除。</DialogDescription>
          </DialogHeader>
          {deleteEntry ? <p className="rounded-md bg-muted p-3 text-sm">{deleteEntry.text}</p> : null}
          <DialogFooter>
            <Button variant="outline" disabled={saving} onClick={() => setDeleteEntry(null)}>取消</Button>
            <Button variant="destructive" disabled={saving} onClick={() => void confirmDelete()}>{saving ? "删除中…" : "确认逻辑删除"}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** 展示一项状态指标。 */
function StatusCell({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-md border border-slate-200 px-2.5 py-2 dark:border-slate-800">
      <p className="text-[10px] text-slate-500">{label}</p>
      <p className="mt-1 truncate text-sm font-medium" title={value}>{value}</p>
    </div>
  );
}

/** 使用原生 checkbox 表达独立的记忆开关。 */
function MemoryToggle({
  label,
  description,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  disabled: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <label className="flex cursor-pointer items-start gap-3 rounded-md border border-slate-200 p-3 dark:border-slate-800">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-1 size-4 accent-indigo-600"
      />
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium">{label}</span>
        <span className="mt-1 block text-xs leading-5 text-slate-500">{description}</span>
      </span>
      <Badge variant={checked ? "ready" : "blocked"}>{checked ? "开启" : "暂停"}</Badge>
    </label>
  );
}

/** 将 worker 与交接状态翻译为稳定中文文案。 */
function workerLabel(status: string | undefined): string {
  if (status === "running") return "运行中";
  if (status === "exited") return "已退出";
  if (status === "stopped") return "已停止";
  return "未知";
}

/** 将保存的真实终态映射为可见结果，不把提交状态解释成发布成功。 */
function outcomeLabel(outcome: string | null): string {
  const labels: Record<string, string> = {
    completed: "运行完成",
    published: "已发布",
    submitted_unpublished: "已提交，未发布",
    failed: "失败",
    blocked: "阻塞",
    cancelled: "取消",
  };
  return outcome ? (labels[outcome] ?? outcome) : "暂无结果";
}

/** 说明摘要覆盖程度。 */
function coverageLabel(coverage: string): string {
  if (coverage === "complete") return "已覆盖";
  if (coverage === "partial") return "部分覆盖";
  return "待整理";
}

/** API 冲突显示 409，保留调用者输入。 */
/** 将请求失败转换为保留编辑内容的用户可读提示。 */
function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiRequestError && error.status === 409) {
    return `409 版本冲突：${error.message}`;
  }
  return error instanceof Error ? error.message : fallback;
}
