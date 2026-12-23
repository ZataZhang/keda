"use client"
import { useState, useEffect, useRef, type ReactNode } from "react"
import { ChevronDown, ChevronUp, Maximize2, RefreshCw, X, Table2, Columns2 } from "lucide-react"
import { toast } from "sonner"
import { updateIssueLabels } from "@/lib/api/console"
import { confirmAction } from "@/lib/confirm-action"
import { displayStatus, HUMAN_TAKEN_OVER } from "./runtime-task-presentation"
import { refreshIssueSnapshot } from "@/lib/api/agentRunner"
import { Sheet, SheetContent, SheetHeader, SheetDescription, SheetTitle } from "@/components/ui/sheet"
import { Button } from "@/components/ui/button"
import { usePersistedBoolean } from "@/lib/console-ui-prefs"
import type { RuntimeTaskEntry, RuntimeTaskSummary } from "@/lib/api/types"
import { RuntimeTaskList, runtimeTaskKey } from "./runtime-task-list"
import { rememberTask } from "./task-tools"
import { TaskInspector, type TaskPanel } from "./task-inspector"

interface WorkspaceProps {
  summary: RuntimeTaskSummary
  selected: RuntimeTaskEntry | null
  choose: (task: RuntimeTaskEntry | null) => void
  summaryFailureKey?: string
  onIssueSynced: (key: string) => Promise<boolean | undefined>
  children: ReactNode
}

const sizeKey = "iar.console.taskPaneWidth"
/** 在实际可用宽度内调整，给两栏保留最低阅读宽度。 */
const clamp = (value: number) => Math.max(32, Math.min(50, value))

/** 保留同一列表和筛选状态，窄窗口自动改用原有详情抽屉。 */
export function TaskWorkspace({ summary, selected, choose, summaryFailureKey, onIssueSynced, children }: WorkspaceProps) {
  const [split, setSplit] = usePersistedBoolean("iar.console.runtimeSplit")
  const [wide, setWide] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const [target, setTarget] = useState<{
    key: string
    invocation?: string
    event?: string
    top?: number
  } | null>(null)
  const [panel, select] = useState<TaskPanel>("执行过程")
  const [visible, setVisible] = useState<RuntimeTaskEntry[]>([])
  const [width, resize] = useState(() => {
    try {
      return clamp(Number(localStorage.getItem(sizeKey)) || 38)
    } catch {
      return 38
    }
  })
  const container = useRef<HTMLDivElement>(null)
  const dismissed = useRef(false)
  const taskId = selected ? runtimeTaskKey(selected) : ""
  // 手动同步期间仍可切换任务，各自保留加载与失败状态。
  const [syncs, setSyncs] = useState<Record<string, "pending" | { error: string }>>({})
  const sync = syncs[taskId]
  const syncing = sync === "pending"
  /** 从远端同步选中任务并刷新看板。 */
  async function syncIssue(task: RuntimeTaskEntry) {
    const key = runtimeTaskKey(task)
    setSyncs((current) => ({ ...current, [key]: "pending" }))
    try {
      await refreshIssueSnapshot(task.repo_id, task.issue_number)
      const loaded = await onIssueSynced(key)
      setSyncs((current) => {
        const next = { ...current }
        delete next[key]
        return next
      })
      if (loaded) toast.success(`${task.repo_display_name || task.repo_id} #${task.issue_number} 已同步`)
    } catch (error) {
      const message = (error instanceof Error && error.message) || "单条同步失败。"
      setSyncs((current) => ({ ...current, [key]: { error: message } }))
    }
  }
  /** 只变更接管标签，保留任务的执行状态与授权。 */
  async function changeControl(task: RuntimeTaskEntry) {
    const returning = displayStatus(task) === "taken_over"
    const explanation = returning
      ? "恢复原有调度和自动合并授权。失败或阻塞的任务仍需单独重试或解阻。"
      : "暂停后续调度、恢复和自动合并。正在运行的命令不会立即终止，请确认已停再修改工作树。"
    const confirmed = await confirmAction(
      `${task.repo_id} #${task.issue_number} · ${returning ? "交还 Keda" : "人工接管"}？\n${explanation}`
    )
    if (!confirmed) return
    const key = runtimeTaskKey(task)
    setSyncs((current) => ({ ...current, [key]: "pending" }))
    try {
      await updateIssueLabels(task.repo_id, task.issue_number, {
        add: returning ? [] : [HUMAN_TAKEN_OVER],
        remove: returning ? [HUMAN_TAKEN_OVER] : [],
      })
      await syncIssue(task)
    } catch (error) {
      const message = error instanceof Error ? error.message : "操作失败，请同步任务后重试。"
      setSyncs((current) => ({ ...current, [key]: { error: message } }))
      toast.error(message)
    }
  }
  const previous = useRef("")
  useEffect(() => {
    if (taskId) rememberTask(taskId)
    else if (previous.current) {
      const last = previous.current
      requestAnimationFrame(() =>
        document
          .querySelector<HTMLElement>('[data-task-key="' + CSS.escape(last) + '"]')
          ?.focus({ preventScroll: true })
      )
    }
    previous.current = taskId
  }, [taskId])
  useEffect(() => {
    const apply = () => {
      const url = new URL(location.href)
      const view = url.searchParams.get("view")
      if (view === "table" || view === "split") {
        setSplit(view === "split")
        // TaskJump 可能已消费任务编号，仍有面板定位请求时保留该任务。
        if (view === "table" && !url.searchParams.has("task") && !url.searchParams.has("panel")) choose(null)
      }
      const requested = url.searchParams.get("panel")
      const destinations = new Map<string, TaskPanel>([
        ["config", "执行配置"],
        ["logs", "日志"],
        ["cost", "成本"],
        ["evidence", "交付证据"],
        ["overview", "执行过程"],
        ["timeline", "执行过程"],
      ])
      const destination = requested && destinations.get(requested)
      if (destination) {
        setExpanded(requested !== "overview")
        const invocation = url.searchParams.get("invocation")
        const event = url.searchParams.get("timelineEvent")
        const top = parseInt(url.searchParams.get("timelineTop") ?? "", 10)
        setTarget(
          invocation || event
            ? {
                key: url.searchParams.get("task") ?? url.searchParams.get("logTask") ?? "",
                invocation: invocation || undefined,
                event: event || undefined,
                top: Number.isFinite(top) && top >= 0 ? top : undefined,
              }
            : null
        )
        url.searchParams.delete("timelineEvent")
        url.searchParams.delete("timelineTop")
        url.searchParams.delete("invocation")
        url.searchParams.delete("logTask")
        select(destination)
        url.searchParams.delete("panel")
      }
      if (url.searchParams.get("queue") === "blocked") {
        window.dispatchEvent(new Event("kc:blocked"))
        url.searchParams.delete("queue")
      }
      if (url.href !== location.href) window.history.replaceState(null, "", url)
    }
    const timer = window.setTimeout(apply, 0)
    window.addEventListener("kc:task-command", apply)
    return () => {
      window.clearTimeout(timer)
      window.removeEventListener("kc:task-command", apply)
    }
  }, [setSplit, choose])
  useEffect(() => {
    const media = window.matchMedia("(min-width: 1024px)")
    const sync = () => setWide(media.matches)
    sync()
    const preference = new URLSearchParams(location.search).get("view")
    if (preference === "split" || preference === "table") setSplit(preference === "split")
    media.addEventListener("change", sync)
    return () => media.removeEventListener("change", sync)
  }, [setSplit])
  const alongside = wide && split
  const inline = alongside && !expanded
  const index = selected ? visible.findIndex((task) => runtimeTaskKey(task) === runtimeTaskKey(selected)) : -1
  useEffect(() => {
    if (inline && !selected && !dismissed.current && visible[0]) choose(visible[0])
  }, [inline, selected, visible, choose])
  useEffect(() => {
    if (!selected || !wide) return
    const keydown = (event: KeyboardEvent) => {
      if (
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        event.isComposing ||
        event.defaultPrevented ||
        (event.target as Element)?.closest?.(
          'input,textarea,select,[contenteditable],video,[role="separator"],[role="dialog"]:not([data-testid="runtime-task-detail-sheet"])'
        ) ||
        document.querySelector('[role="dialog"]:not([data-testid="runtime-task-detail-sheet"])')
      )
        return
      if (event.key === "Escape" && inline) {
        dismissed.current = true
        choose(null)
        return
      }
      if (
        event.key.startsWith("Arrow") &&
        (event.target as Element)?.closest("pre,[role=menu],button[aria-haspopup]")
      )
        return
      const delta = ["j", "ArrowDown"].includes(event.key) ? 1 : ["k", "ArrowUp"].includes(event.key) ? -1 : 0
      if (!delta || index < 0 || !visible[index + delta]) return
      event.preventDefault()
      choose(visible[index + delta])
    }
    window.addEventListener("keydown", keydown)
    return () => window.removeEventListener("keydown", keydown)
  }, [selected, visible, index, inline, wide, choose])
  useEffect(() => {
    if (inline && selected?.task_key)
      container.current?.querySelector('button[aria-current="true"]')?.scrollIntoView({ block: "nearest" })
  }, [inline, selected?.task_key])
  /** 只在交互结束时写入偏好。 */
  function saveWidth(value: number) {
    resize(clamp(value))
    try {
      localStorage.setItem(sizeKey, String(clamp(value)))
    } catch {}
  }
  /** 收回展开的详情时保留分栏选择。 */
  function close() {
    setExpanded(false)
    if (!alongside) {
      dismissed.current = true
      select("执行过程")
      choose(null)
    }
  }
  const navigation = selected && (
    <div className="flex flex-wrap items-center gap-1 border-b px-4 py-2 text-xs text-muted-foreground">
      <span className="min-w-0 flex-1 truncate">
        {selected.repo_display_name || selected.repo_id}　/　Issue #{selected.issue_number}
      </span>
      {selected.status !== "closed" && selected.status !== "completed" && (
        <div className="mr-2 border-r pr-3">
          <Button size="sm" variant="outline" disabled={syncing} onClick={() => void changeControl(selected)}>
            {displayStatus(selected) === "taken_over" ? "交还 Keda" : "人工接管"}
          </Button>
        </div>
      )}
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label="同步此任务"
        title={syncing ? "同步中…" : "同步此任务"}
        aria-busy={syncing}
        disabled={syncing}
        data-testid="dashboard-refresh-selected-issue"
        onClick={() => void syncIssue(selected)}
      >
        <RefreshCw className={syncing ? "motion-safe:animate-spin" : undefined} />
      </Button>
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label="上一项任务"
        title="上一项任务 (K)"
        disabled={index <= 0}
        onClick={() => choose(visible[index - 1])}
      >
        <ChevronUp />
      </Button>
      <span className="tabular-nums">{index < 0 ? "筛选外" : index + 1 + " / " + visible.length}</span>
      <Button
        size="icon-sm"
        variant="ghost"
        aria-label="下一项任务"
        title="下一项任务 (J)"
        disabled={index < 0 || index >= visible.length - 1}
        onClick={() => choose(visible[index + 1])}
      >
        <ChevronDown />
      </Button>
      {inline && (
        <>
          <Button variant="ghost" size="icon-sm" aria-label="展开详情" onClick={() => setExpanded(true)}>
            <Maximize2 />
          </Button>
          <Button variant="ghost" size="icon-sm" aria-label="关闭详情" onClick={close}>
            <X />
          </Button>
        </>
      )}
      {!sync && summaryFailureKey === taskId && (
        <span role="alert" className="basis-full text-destructive">
          Issue 已同步，但任务摘要读取失败。暂时保留上次数据，稍后自动重试。
        </span>
      )}
      {typeof sync === "object" && (
        <span role="alert" className="basis-full break-words text-destructive">
          同步失败，保留上次数据：{sync.error}
        </span>
      )}
    </div>
  )
  const inspector = selected && (
    <TaskInspector
      key={JSON.stringify([
        selected.repo_id,
        selected.issue_number,
        selected.invocation_run_id,
        selected.started_at,
      ])}
      task={selected}
      timelineTarget={target?.key === taskId ? target : undefined}
      panel={panel}
      select={select}
    >
      {children}
    </TaskInspector>
  )
  const viewButtons =
    wide &&
    ["表格", "分栏"].map((label, i) => (
      <Button
        size="sm"
        variant={split === !!i ? "secondary" : "ghost"}
        key={label}
        aria-pressed={split === !!i}
        onClick={() => {
          const url = new URL(location.href)
          url.searchParams.delete("view")
          window.history.replaceState(null, "", url)
          dismissed.current = false
          setSplit(!!i)
          setExpanded(false)
          if (!i) choose(null)
        }}
      >
        {i ? <Columns2 /> : <Table2 />}
        {label}
      </Button>
    ))
  return (
    <section className="min-w-0" ref={container}>
      <RuntimeTaskList
        viewButtons={viewButtons}
        paneWidth={width}
        restorePane={(split, width) => {
          setSplit(split)
          saveWidth(width)
          setExpanded(false)
          const url = new URL(location.href)
          url.searchParams.delete("view")
          window.history.replaceState(null, "", url)
        }}
        tasks={summary.tasks}
        selectedKey={selected ? runtimeTaskKey(selected) : null}
        onVisible={setVisible}
        onSelect={(task) => {
          setExpanded(false)
          select("执行过程")
          choose(task)
        }}
        unavailableSources={summary.unavailable_sources}
        syncStatus={summary.sync_status}
        missingRepoIds={summary.missing_repo_ids}
        truncated={summary.truncated}
        compact={alongside}
      >
        {alongside && (
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="调整任务分栏"
            tabIndex={0}
            aria-valuemin={32}
            aria-valuemax={50}
            aria-valuenow={Math.round(width)}
            className="cursor-col-resize touch-none border-x bg-muted/50 hover:bg-primary/30 focus:bg-primary/30"
            onDoubleClick={() => saveWidth(38)}
            onPointerDown={(event) => event.currentTarget.setPointerCapture(event.pointerId)}
            onPointerMove={(event) => {
              if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
              const box = container.current!.getBoundingClientRect()
              resize(clamp(((event.clientX - box.left) / box.width) * 100))
            }}
            onPointerUp={() => saveWidth(width)}
            onKeyDown={(event) => {
              if (["ArrowLeft", "ArrowRight"].includes(event.key)) {
                event.preventDefault()
                saveWidth(width + (event.key === "ArrowLeft" ? -2 : 2))
              }
            }}
          />
        )}
        {inline && (
          <section aria-label="分栏任务详情" className="flex min-h-0 min-w-0 flex-col">
            {selected ? (
              <>
                {navigation}
                <div
                  data-task-scroll="overview"
                  key={runtimeTaskKey(selected)}
                  className="min-h-0 flex-1 overflow-auto [scrollbar-gutter:stable]"
                >
                  {inspector}
                </div>
              </>
            ) : (
              <p className="m-auto p-8 text-sm text-muted-foreground">
                选择左侧任务，查看执行过程和交付证据。
              </p>
            )}
          </section>
        )}
      </RuntimeTaskList>
      {!!selected && !inline && (
        <Sheet
          open
          onOpenChange={(open) => {
            if (!open) close()
          }}
        >
          <SheetContent
            side="right"
            className="w-[min(760px,96vw)] gap-0 p-0 sm:max-w-[760px]"
            data-testid="runtime-task-detail-sheet"
          >
            <SheetHeader className="sr-only">
              <SheetTitle>任务详情</SheetTitle>
              <SheetDescription>任务状态、阶段说明与实时输出</SheetDescription>
            </SheetHeader>
            <div className="pr-10">{navigation}</div>
            <div
              data-task-scroll="timeline"
              key={runtimeTaskKey(selected)}
              className="min-h-0 flex-1 overflow-y-auto p-4 [scrollbar-gutter:stable]"
            >
              {inspector}
            </div>
          </SheetContent>
        </Sheet>
      )}
    </section>
  )
}
