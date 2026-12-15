import { Popover } from "radix-ui"
import type { RuntimeTaskEntry } from "@/lib/api/types"
import { MatchedText } from "./task-browser"

/** 列表优先展示命中搜索的标签，展开后保留仓库原色和完整名称。 */
export function TaskLabels({ task, query }: { task: RuntimeTaskEntry; query: string }) {
  const labels = task.labels
  if (!labels.length) return <>—</>
  const terms = query.toLowerCase().split(/\s+/).filter(Boolean)
  const primary =
    labels.find((label) => terms.some((term) => label.toLowerCase().includes(term))) ??
    labels.find((label) => label.startsWith("priority/")) ??
    labels[0]
  const summary = terms.length ? primary : primary.replace(/^type\/(?=.+)/, "")
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <button
          type="button"
          className="flex max-w-full min-w-0 items-center gap-1 rounded-md border bg-muted/40 px-1.5 py-0.5 text-[11px] leading-4 hover:bg-muted hover:text-foreground"
          aria-label={`查看全部 ${labels.length} 个标签，${primary}`}
          title={labels.join(" · ")}
        >
          <span className="truncate">
            <MatchedText text={summary} query={query} />
          </span>
          {labels.length > 1 && (
            <span className="shrink-0 font-medium text-foreground tabular-nums">+{labels.length - 1}</span>
          )}
        </button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          sideOffset={6}
          collisionPadding={12}
          align="start"
          aria-label="任务标签"
          onClick={(event) => event.stopPropagation()}
          className="z-50 flex max-h-[var(--radix-popover-content-available-height)] w-72 max-w-[calc(100vw-24px)] flex-wrap gap-1.5 overflow-y-auto rounded-lg border bg-popover p-3 text-popover-foreground shadow-md"
        >
          <strong className="w-full text-xs">任务标签 · {labels.length}</strong>
          {task.labels.map((label) => {
            const color = task.label_colors?.[label]
            const backgroundColor = color && /^[0-9a-f]{6}$/i.test(color) ? `#${color}` : undefined
            return (
              <span
                key={label}
                title={label}
                className="max-w-full rounded-full border bg-muted px-2 py-0.5 text-[11px] leading-4 font-medium break-all"
                style={
                  backgroundColor
                    ? {
                        backgroundColor,
                        color: labelTextColor(backgroundColor),
                      }
                    : undefined
                }
              >
                <MatchedText text={label} query={query} />
              </span>
            )
          })}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

/** 根据标签底色的相对亮度选择对比度更高的文字。 */
function labelTextColor(hex: string): string {
  const [red, green, blue] = [1, 3, 5].map((offset) => {
    const channel = parseInt(hex.slice(offset, offset + 2), 16) / 255
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.179 ? "#000" : "#fff"
}
