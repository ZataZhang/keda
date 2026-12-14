import type { ModelTokenUsageStats, ModelTokenPricing } from "@/lib/api/types"
import { estimateModelUsageCost, formatUsdCost, type ModelCostEstimate } from "@/lib/model-pricing"

/** 没有有效计价覆盖时不展示虚假的零成本。 */
function amount(estimate: ModelCostEstimate) {
  return estimate.pricedTokenCount
    ? formatUsdCost(estimate.costUsd) + (estimate.unpricedModelIds.length ? " *" : "")
    : "—"
}

/** 对同一批本机调用分别应用已存单价与草稿，不写入价格或重算历史账单。 */
export function PricePreview({
  usage,
  saved,
  draft,
}: {
  usage: ModelTokenUsageStats
  saved: ModelTokenPricing[]
  draft: ModelTokenPricing[]
}) {
  const rows = [["全部执行器", usage.by_model], ...Object.entries(usage.by_agent ?? {})] as const
  return (
    <section className="space-y-2 rounded-lg border p-4 text-xs" aria-label="价格草稿试算">
      <strong className="text-sm">近一年本机用量试算</strong>
      <div className="overflow-auto">
        <table className="w-full text-right whitespace-nowrap tabular-nums">
          <thead>
            <tr className="text-muted-foreground">
              <th className="py-2 text-left">执行器</th>
              <th>已保存</th>
              <th>当前草稿</th>
              <th>计价覆盖</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([name, byModel]) => {
              const before = estimateModelUsageCost(byModel, saved),
                after = estimateModelUsageCost(byModel, draft)
              return (
                <tr key={name} className="border-t">
                  <td className="py-2 text-left">{name}</td>
                  <td>{amount(before)}</td>
                  <td className="font-medium">{amount(after)}</td>
                  <td>
                    {after.tokenCount
                      ? ((after.pricedTokenCount / after.tokenCount) * 100).toFixed(1) + "%"
                      : "—"}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="text-muted-foreground">
        仅含已上报且能计价的用量。* 表示部分计价，— 表示暂无估价。{usage.truncated && "账本已截断。"}
        {Object.keys(usage.missing_usage_by_agent ?? {}).length > 0 && "部分调用缺少用量。"}
      </p>
    </section>
  )
}
