import type { BacklogDependency } from "@/lib/api/types"

/** 只识别服务端投影的完整 GitHub Issue 链接。 */
export function deliveryTitle(url: string) {
  const match =
    /^https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/issues\/([1-9]\d*)$/.exec(url)
  return match ? match[1] + " #" + match[2] : null
}

/** 列表和详情使用同一条件与检查结果，受限来源没有链接。 */
export function DeliveryEdge({ edge }: { edge: BacklogDependency }) {
  const title = deliveryTitle(edge.to_path)
  return title ? (
    <a
      href={edge.to_path}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex max-w-full flex-wrap items-center gap-x-2 rounded-md border px-2 py-1 text-xs hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
    >
      <span className="break-all text-primary underline">{title} ↗</span>
      <span className="text-muted-foreground">{edge.detail}</span>
    </a>
  ) : (
    <span className="text-xs text-muted-foreground">
      {edge.detail || edge.to_path}
    </span>
  )
}
