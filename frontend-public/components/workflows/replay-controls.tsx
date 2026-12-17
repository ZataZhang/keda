"use client"

import { useEffect, useEffectEvent, useState } from "react"
import { ChevronLeft, ChevronRight, List, Pause, Play, SkipBack, SkipForward } from "lucide-react"
import { Button } from "@/components/ui/button"
import type { replaySteps } from "./replay-steps"
import { stateName, workflowName } from "./workflow-data"

type Steps = ReturnType<typeof replaySteps>

/** 按所属运行的冻结定义解析节点名称。 */
function stepName({ owner, step }: Steps[number]) {
  return owner.run.frozen_definition.nodes.find((node) => node.id === step.node_id)?.name ?? step.node_id
}

/** 弹层打开时让键盘操作留在弹层内。 */
function hasOverlay() {
  return !!document.querySelector(
    '[role="dialog"]:not([data-state="closed"]), [role="alertdialog"], [role="menu"], [role="listbox"], dialog[open]'
  )
}

/** 画布与节点详情共用回放位置，手动跳转时暂停计时。 */
export function ReplayControls({
  entries,
  index,
  jump,
  contract,
  full,
  duration,
}: {
  entries: Steps
  index: number
  jump: (next: number) => void
  contract: () => void
  full: boolean
  duration: string
}) {
  const [playing, setPlaying] = useState(false)
  const last = entries.length - 1
  const current = entries[index]
  const move = (next: number) => {
    setPlaying(false)
    if (next >= 0 && next <= last) jump(next)
  }
  const toggle = () => {
    if (!playing && index === last) jump(0)
    setPlaying(!playing)
  }
  const advance = useEffectEvent(() => {
    if (document.hidden || hasOverlay() || index >= last) return setPlaying(false)
    jump(index + 1)
    if (index + 1 === last) setPlaying(false)
  })
  useEffect(() => {
    if (!playing) return
    const timer = window.setTimeout(advance, 2000)
    return () => window.clearTimeout(timer)
  }, [playing, index])
  const onKey = useEffectEvent((event: KeyboardEvent) => {
    if (
      event.defaultPrevented ||
      event.isComposing ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      hasOverlay()
    )
      return
    const target = event.target
    if (
      target instanceof Element &&
      target.closest(
        'input, textarea, select, [contenteditable], [role="slider"], [role="combobox"], [role="tablist"]'
      )
    )
      return
    if (event.key === " ") {
      if (last < 1 || (target instanceof Element && target.closest('button, a, summary, [role="button"]')))
        return
      event.preventDefault()
      if (!event.repeat) toggle()
      return
    }
    const destinations: Record<string, number> = {
      ArrowLeft: index - 1,
      ArrowRight: index + 1,
      Home: 0,
      End: last,
    }
    if (Object.hasOwn(destinations, event.key)) {
      event.preventDefault()
      move(destinations[event.key])
    }
  })
  useEffect(() => {
    const handle = (event: KeyboardEvent) => onKey(event)
    window.addEventListener("keydown", handle)
    return () => window.removeEventListener("keydown", handle)
  }, [])
  const controls = [
    [SkipBack, "第一步", "Home", 0],
    [ChevronLeft, "上一步", "←", index - 1],
    [playing ? Pause : Play, playing ? "暂停" : "播放", "空格", null],
    [ChevronRight, "下一步", "→", index + 1],
    [SkipForward, "最后一步", "End", last],
  ] as const
  return (
    <div
      aria-label="工作流回放"
      role="group"
      className={"@container z-10 shrink-0 border-b bg-background py-2 " + (full ? "" : "sticky top-[46px]")}
    >
      <div className="flex flex-wrap items-center gap-1">
        {controls.map(([Icon, label, key, destination]) => (
          <Button
            key={key}
            type="button"
            variant={destination === null ? "default" : "ghost"}
            size="icon"
            className="size-8 rounded-full"
            aria-label={label}
            title={label + " (" + key + ")"}
            disabled={
              destination === null ? !last : destination === index || destination < 0 || destination > last
            }
            onClick={() => (destination === null ? toggle() : move(destination))}
          >
            <Icon className="size-4" />
          </Button>
        ))}
        <span className="mx-1 text-sm font-medium tabular-nums">
          {index + 1} <span className="text-muted-foreground">/ {entries.length}</span>
        </span>
        <span className="ml-auto hidden text-xs text-muted-foreground @[34rem]:inline">
          ← → 切换 · 空格播放 / 暂停
        </span>
        <label className="relative ml-auto flex items-center gap-1 rounded-md px-2 py-1.5 text-xs focus-within:ring-2 hover:bg-muted @[34rem]:ml-2">
          <List className="size-4" />
          步骤列表
          <select
            aria-label="回放阶段"
            className="absolute inset-0 w-full cursor-pointer opacity-0"
            value={index}
            onFocus={() => setPlaying(false)}
            onChange={(e) => move(Number(e.target.value))}
          >
            {entries.map((entry, i) => (
              <option key={entry.step.execution_id} value={i}>
                {i + 1}/{entries.length} ·{" "}
                {entry.branch && workflowName("system:" + entry.owner.run.workflow_id) + " / "}
                {stepName(entry)} · 激活 {entry.step.activation_index} · {stateName(entry.step.state)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="relative flex h-6 items-center gap-px rounded focus-within:ring-2 focus-within:ring-ring">
        {entries.map(({ step }, i) => (
          <span
            key={step.execution_id}
            className={
              "h-1.5 flex-1 rounded-sm " +
              (step.state === "failed"
                ? "bg-destructive"
                : step.state === "succeeded"
                  ? "bg-emerald-500"
                  : step.state === "running"
                    ? "bg-primary"
                    : "bg-muted-foreground/50") +
              (i > index ? " opacity-35" : "")
            }
          />
        ))}
        <span
          className="pointer-events-none absolute size-3.5 -translate-x-1/2 rounded-full border-2 border-background bg-primary shadow ring-1 ring-primary"
          style={{ left: ((index + 0.5) / entries.length) * 100 + "%" }}
        />
        <input
          type="range"
          min={0}
          max={last}
          value={index}
          disabled={!last}
          aria-label="回放进度"
          aria-valuetext={index + 1 + " / " + entries.length + " " + stepName(current)}
          className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
          onKeyDown={(event) => {
            if (event.key === " " && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
              event.preventDefault()
              if (!event.repeat) toggle()
            }
          }}
          onPointerDown={() => setPlaying(false)}
          onChange={(e) => move(Number(e.target.value))}
        />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        <strong className="text-sm">{stepName(current)}</strong>
        <span>{stateName(current.step.state)}</span>
        <span className="text-muted-foreground">
          {current.branch ? workflowName("system:" + current.owner.run.workflow_id) : "主工作流"} · 第{" "}
          {current.step.activation_index} 次 · {duration}
        </span>
        <Button
          variant="link"
          size="sm"
          className="ml-auto h-6 px-1"
          onClick={() => {
            setPlaying(false)
            contract()
          }}
        >
          节点契约
        </Button>
      </div>
    </div>
  )
}
