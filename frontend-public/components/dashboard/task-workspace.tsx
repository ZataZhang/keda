"use client"
import { useState, useEffect, useRef, type ReactNode } from "react"
import { ChevronDown, ChevronUp, Maximize2, X, Table2, Columns2 } from "lucide-react"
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
  children: ReactNode
  desktopControls: ReactNode
}

const sizeKey = "iar.console.taskPaneWidth"
/** 在实际可用宽度内调整，给两栏保留最低阅读宽度。 */
const clamp = (value: number) => Math.max(32, Math.min(50, value))

/** 保留同一列表和筛选状态，窄窗口自动改用原有详情抽屉。 */
export function TaskWorkspace({ summary, selected, choose, children, desktopControls }: WorkspaceProps) {
  const [split, setSplit] = usePersistedBoolean("iar.console.runtimeSplit")
  const [wide, setWide] = useState(false)
  const [expanded, expand] = useState(false)
  const [target, setTarget] = useState<{ key: string; invocation: string } | null>(null)
  const [panel, select] = useState<TaskPanel>("执行过程")
  const [visible, setVisible] = useState<RuntimeTaskEntry[]>([])
  const [width, resize] = useState(() => {
    try {
      return clamp(Number(localStorage.getItem(sizeKey)) || 38)
    } catch {
      return 38
    }
  })
  const [controls, showControls] = useState(false)
  const container = useRef<HTMLDivElement>(null)
  const dismissed = useRef(false)
  const taskId = selected ? runtimeTaskKey(selected) : ""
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
        if (view === "table" && !url.searchParams.has("task")) choose(null)
      }
      const requested = url.searchParams.get("panel")
      const destinations = new Map<string, TaskPanel>([
        ["logs", "日志"],
        ["cost", "成本"],
        ["evidence", "交付证据"],
        ["overview", "执行过程"],
      ])
      const destination = requested && destinations.get(requested)
      if (destination) {
        if (requested !== "overview") expand(true)
        const invocation = url.searchParams.get("invocation")
        setTarget(
          invocation
            ? { key: url.searchParams.get("task") ?? url.searchParams.get("logTask") ?? "", invocation }
            : null
        )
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
    const media = window.matchMedia("(min-width: 1180px)")
    const sync = () => setWide(media.matches)
    sync()
    const preference = new URLSearchParams(location.search).get("view")
    if (preference === "split" || preference === "table") setSplit(preference === "split")
    media.addEventListener("change", sync)
    return () => media.removeEventListener("change", sync)
  }, [setSplit])
  const alongside = wide && split
  const inline = alongside && !expanded
  const index = selected
    ? visible.findIndex((task) => runtimeTaskKey(task) === runtimeTaskKey(selected))
    : -1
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
      const delta = ["j", "ArrowDown"].includes(event.key)
        ? 1
        : ["k", "ArrowUp"].includes(event.key)
          ? -1
          : 0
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
    if (expanded && alongside) expand(false)
    else {
      dismissed.current = true
      expand(false)
      choose(null)
    }
  }
  const navigation = selected && (
    <div className="flex flex-wrap items-center gap-1 border-b px-4 py-2 text-xs text-muted-foreground">
      <span className="mr-auto min-w-0 truncate">
        {selected.repo_display_name || selected.repo_id}　/　Issue #{selected.issue_number}
      </span>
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
      {!alongside && (
        <Button size="sm" variant="outline" onClick={() => expand(!expanded)}>
          {expanded ? "任务操作" : "详细视图"}
        </Button>
      )}
      {inline && (
        <>
          <Button variant="ghost" size="icon-sm" aria-label="展开详情" onClick={() => expand(true)}>
            <Maximize2 />
          </Button>
          <Button variant="ghost" size="icon-sm" aria-label="关闭详情" onClick={close}>
            <X />
          </Button>
        </>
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
      invocation={target?.key === runtimeTaskKey(selected) ? target.invocation : undefined}
      panel={panel}
      select={select}
    >
      {children}
    </TaskInspector>
  )
  return (
    <section className="min-w-0 space-y-3" data-task-focus={alongside && !controls ? "true" : undefined}>
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="mr-1 text-base font-semibold">任务中心</h1>
        {wide &&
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
                expand(false)
                if (!i) choose(null)
              }}
            >
              {i ? <Columns2 /> : <Table2 />}
              {label}
            </Button>
          ))}
        {alongside && (
          <Button
            className="ml-auto"
            size="sm"
            variant="ghost"
            aria-expanded={controls}
            onClick={() => showControls(!controls)}
          >
            {controls ? "收起看板控制" : "看板控制"}
            <ChevronDown />
          </Button>
        )}
        {(!alongside || controls) && desktopControls}
      </div>
      <div
        ref={container}
        style={
          alongside ? { gridTemplateColumns: "minmax(310px," + width + "%) 7px minmax(0,1fr)" } : undefined
        }
        className={
          alongside
            ? "grid min-h-[480px] overflow-hidden rounded-lg border bg-card " +
              (controls ? "h-[calc(100dvh-16rem)]" : "h-[calc(100dvh-6rem)]")
            : ""
        }
      >
        <div className={alongside ? "min-w-0 overflow-auto" : ""}>
          <RuntimeTaskList
            paneWidth={width}
            restorePane={(split, width) => {
              setSplit(split)
              saveWidth(width)
              expand(false)
              const url = new URL(location.href)
              url.searchParams.delete("view")
              window.history.replaceState(null, "", url)
            }}
            tasks={summary.tasks}
            selectedKey={selected ? runtimeTaskKey(selected) : null}
            onVisible={setVisible}
            onSelect={(task) => {
              select("执行过程")
              choose(task)
            }}
            unavailableSources={summary.unavailable_sources}
            syncStatus={summary.sync_status}
            missingRepoIds={summary.missing_repo_ids}
            truncated={summary.truncated}
            compact={alongside}
          />
        </div>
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
                <div key={runtimeTaskKey(selected)} className="min-h-0 flex-1 overflow-auto">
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
      </div>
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
            <div key={runtimeTaskKey(selected)} className="min-h-0 flex-1 overflow-y-auto p-4">
              {expanded ? inspector : children}
            </div>
          </SheetContent>
        </Sheet>
      )}
    </section>
  )
}
