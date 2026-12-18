import { useEffect, useState } from "react"
import { fetchModelPricingSettings } from "@/lib/api/console"
import type {
  ModelTokenPricing,
  RunInvocationDetailEntry,
} from "@/lib/api/types"
import { formatUsdCost } from "@/lib/model-pricing"

/** 仅对带用量的调用读取报价。 */
export function useCallPrices(invocations: RunInvocationDetailEntry[] | null) {
  const [prices, setPrices] = useState<ModelTokenPricing[] | null>()
  const hasUsage = invocations?.some((run) => !!run.token_usage)
  useEffect(() => {
    if (!hasUsage) return
    let active = true
    fetchModelPricingSettings()
      .then((settings) => {
        if (active) setPrices(settings.models)
      })
      .catch(() => {
        if (active) setPrices(null)
      })
    return () => {
      active = false
    }
  }, [hasUsage])
  return prices
}

/** 单轮与跨轮汇总使用相同的用量覆盖和计价规则。 */
export function CallSummary({
  rows,
  metrics,
}: {
  rows: { run: RunInvocationDetailEntry; cost?: number }[]
  metrics: Record<string, string>
}) {
  const used = rows.filter((row) => row.run.token_usage)
  const priced = rows.filter((row) => row.cost != null)
  const count = (n: number) =>
    n && n !== rows.length ? " (" + n + "/" + rows.length + ")" : ""
  const facts = {
    ...metrics,
    ["Token" + count(used.length)]: used.length
      ? used
          .reduce(
            (sum, row) => sum + (row.run.token_usage?.total_tokens ?? 0),
            0
          )
          .toLocaleString("en-US")
      : "—",
    ["估算费用" + count(priced.length)]: priced.length
      ? formatUsdCost(priced.reduce((sum, row) => sum + (row.cost ?? 0), 0))
      : "—",
  }
  return (
    <div className="@container space-y-2">
      <dl className="grid grid-cols-2 gap-3 rounded-lg bg-muted/50 p-3 tabular-nums @[27rem]:grid-cols-4">
        {Object.entries(facts).map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="mt-1 text-sm font-semibold">{value}</dd>
          </div>
        ))}
      </dl>
      {(used.length !== rows.length || priced.length !== rows.length) && (
        <p className="text-xs text-muted-foreground">
          用量已记录 {used.length}/{rows.length} 次 · 已计价 {priced.length}/
          {rows.length} 次，仅汇总已知值。
        </p>
      )}
    </div>
  )
}
