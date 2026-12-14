"use client"
import { useEffect, useMemo, useRef, useState } from "react"
import { ChevronUp, ChevronDown } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

/** 仅渲染当前命中的标记，长日志也不需要为每次匹配生成 DOM 节点。 */
export function useLogSearch(text: string) {
  const [query, search] = useState("")
  const [position, move] = useState(0)
  const marker = useRef<HTMLElement>(null)
  const matches = useMemo(() => {
    if (!query) return []
    const pattern = new RegExp(query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi")
    return Array.from(text.matchAll(pattern), (match) => match.index)
  }, [query, text])
  const current = Math.min(position, matches.length - 1)
  const offset = matches[current]
  const jump = (delta: number) => {
    if (matches.length) move((current + delta + matches.length) % matches.length)
  }
  useEffect(() => {
    if (offset !== undefined) marker.current?.scrollIntoView({ block: "nearest" })
  }, [offset, query])
  return {
    query,
    offset,
    locate: (term: string, index: number) => {
      search(term)
      move(index)
    },
    output:
      offset === undefined ? (
        text
      ) : (
        <>
          {text.slice(0, offset)}
          <mark className="bg-amber-200 text-slate-900" ref={marker}>
            {text.slice(offset, offset + query.length)}
          </mark>
          {text.slice(offset + query.length)}
        </>
      ),
    controls: (
      <div className="flex min-w-0 items-center gap-1 text-xs text-muted-foreground">
        <Input
          type="search"
          className="h-8 min-w-0 flex-1"
          value={query}
          placeholder="查找当前日志"
          aria-label="查找当前日志"
          onChange={(event) => {
            search(event.target.value)
            move(0)
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing) {
              event.preventDefault()
              jump(event.shiftKey ? -1 : 1)
            }
          }}
        />
        {query && (
          <>
            <span className="px-1 tabular-nums" role="status">
              {current + 1} / {matches.length}
            </span>
            <Button
              size="icon-sm"
              variant="ghost"
              disabled={!matches.length}
              aria-label="上一个匹配"
              onClick={() => jump(-1)}
            >
              <ChevronUp />
            </Button>
            <Button
              size="icon-sm"
              variant="ghost"
              disabled={!matches.length}
              aria-label="下一个匹配"
              onClick={() => jump(1)}
            >
              <ChevronDown />
            </Button>
          </>
        )}
      </div>
    ),
  }
}
