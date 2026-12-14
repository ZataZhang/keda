"use client"

import { useMemo, useState } from "react"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { NativeSelect } from "@/components/ui/native-select"
import { useLogSearch } from "./log-search"

export type LogScope = {
  invocation?: string
  attempt?: string
  phase?: string
  agent?: string
  runner?: string
  commit?: string
}
const errorPattern =
  /\b(?:error|exception|fatal|failed|failure|panic|timeout|traceback)\b|错误|失败|异常|超时/i

/** 在原始日志中保留行号，反序或过滤后仍能复制命中点前后的原文。 */
export function useLogContext({
  raw,
  scope,
  identity,
  latest,
  showFull,
}: {
  raw: string
  scope?: LogScope
  identity: string
  latest: number
  showFull: () => void
}) {
  const [phase, setPhase] = useState(scope?.phase ?? "")
  const [source, setSource] = useState("")
  const lines = useMemo(() => raw.split("\n").map((text, index) => ({ text, index })), [raw])
  const phases = new Set<string>(scope?.phase ? [scope.phase] : [])
  for (const { text } of lines) {
    const value = text.match(/\bphase["']?\s*[:=]\s*["']?([\w.-]+)/i)?.[1]
    if (value) phases.add(value)
  }
  const sources = [
    ...new Set(["Runner", scope?.agent, scope?.runner].filter((name): name is string => !!name)),
  ]
  const contains = (line: string, token: string) => line.toLowerCase().includes(token.toLowerCase())
  const matched = scope?.invocation && (phase === scope.phase || !scope.phase) ? scope.invocation : null
  const [showAll, setAll] = useState(false)
  const marker = matched && !showAll ? "invocation=" + matched + " " : ""
  const start = marker ? lines.findIndex((row) => row.text.includes("[kc-invocation-start] " + marker)) : -1
  const end = marker ? lines.findIndex((row) => row.text.includes("[kc-invocation-end] " + marker)) : -1
  const bounded = start >= 0 && end >= start
  const selected = bounded ? lines.slice(start, end + 1) : lines
  const filtered = selected.filter(
    ({ text }) => (bounded || contains(text, phase)) && contains(text, source)
  )
  const visible = latest
    ? filtered
        .filter((row) => row.text)
        .slice(-latest)
        .reverse()
    : filtered
  const text = visible.map((row) => row.text).join("\n")
  const search = useLogSearch(text)
  const error = lines.findLast((row) => errorPattern.test(row.text))
  const index =
    search.offset === undefined
      ? undefined
      : visible[text.slice(0, search.offset).split("\n").length - 1]?.index
  const focus = index ?? error?.index
  const locate = () => {
    if (!error) return
    setAll(true)
    setPhase("")
    setSource("")
    showFull()
    const term = error.text.match(errorPattern)![0]
    const count =
      raw
        .slice(0, raw.lastIndexOf(error.text) + error.text.indexOf(term))
        .toLowerCase()
        .split(term.toLowerCase()).length - 1
    search.locate(term, count)
  }
  const copy = async () => {
    if (focus === undefined) return
    const commit =
      scope?.commit ?? raw.match(/\b(?:commit|head_sha|commit_sha)["']?[\s:=]+["']?([\da-f]{7,40})\b/i)?.[1]
    const context = lines.slice(Math.max(0, focus - 2), focus + 3).map((row) => row.text)
    try {
      await navigator.clipboard.writeText(
        [identity + (commit ? " · " + commit : ""), ...context].join("\n")
      )
      toast.success("已复制日志上下文")
    } catch {
      toast.error("无法写入剪贴板")
    }
  }
  return {
    ...search,
    output: !text && raw && (phase || source) ? "此范围没有匹配行，请切回全部日志。" : search.output,
    controls: (
      <>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          {!!phases.size && (
            <NativeSelect
              aria-label="日志阶段"
              value={phase}
              onChange={(e) => {
                setAll(!e.target.value)
                setPhase(e.target.value)
              }}
            >
              <option value="">全部阶段</option>
              {[...phases].map((name) => (
                <option key={name}>{name}</option>
              ))}
            </NativeSelect>
          )}
          <NativeSelect aria-label="日志来源" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">全部来源</option>
            {sources.map((name) => (
              <option key={name}>{name}</option>
            ))}
          </NativeSelect>
          <Button variant="ghost" size="sm" disabled={!error} onClick={locate}>
            定位错误
          </Button>
          <Button variant="ghost" size="sm" disabled={focus === undefined} onClick={copy}>
            复制上下文
          </Button>
          {(phase || source || marker) && (
            <button
              className="text-primary"
              onClick={() => {
                setAll(true)
                setPhase("")
                setSource("")
                showFull()
              }}
            >
              全部日志
            </button>
          )}
        </div>
        {(phase || source || marker) && (
          <p className="text-xs break-all text-muted-foreground">
            {bounded
              ? "已定位调用 " + matched + " 的起止标记，区间内可能含并发输出。"
              : marker
                ? "未找到完整调用区间，当前按可用阶段标记筛选。可切回全部日志。"
                : "仅匹配含阶段或来源标记的原始日志行。"}
          </p>
        )}
        {search.controls}
      </>
    ),
  }
}
