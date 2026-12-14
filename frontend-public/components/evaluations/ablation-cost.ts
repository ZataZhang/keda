import type { ModelTokenPricing } from "@/lib/api/types"
import { estimateModelUsageCost } from "@/lib/model-pricing"

interface Usage {
  input_tokens?: number
  output_tokens?: number
  cache_read_input_tokens?: number
  cache_creation_input_tokens?: number
  cached_input_tokens?: number
  cache_write_input_tokens?: number
}

export interface BenchmarkCall {
  model?: string
  cost_usd?: number
  usage?: Usage
  turn_usages?: Usage[]
}

function nonnegative(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
}

/** 与 kc eval 的矩阵统计一致，原生逐轮输入含缓存，Keda 汇总输入已扣除缓存。 */
export function benchmarkCost(calls: BenchmarkCall[], prices: ModelTokenPricing[]) {
  let total = 0
  let estimated = false
  for (const call of calls) {
    if (call.cost_usd != null) {
      if (!nonnegative(call.cost_usd)) return null
      total += call.cost_usd
      continue
    }
    const samples = call.usage ? [call.usage] : call.turn_usages
    if (!call.model || !samples?.length) return null
    estimated = true
    for (const sample of samples) {
      const input = sample.input_tokens
      const output = sample.output_tokens
      const read = (call.usage ? sample.cache_read_input_tokens : sample.cached_input_tokens) ?? 0
      const write = (call.usage ? sample.cache_creation_input_tokens : sample.cache_write_input_tokens) ?? 0
      if (
        !nonnegative(input) ||
        !nonnegative(output) ||
        ![input, output, read, write].every((value) => nonnegative(value) && Number.isSafeInteger(value))
      )
        return null
      const uncached = call.usage ? input : input - read
      if (uncached < 0) return null
      const estimate = estimateModelUsageCost(
        {
          [call.model]: {
            input_tokens: uncached,
            output_tokens: output,
            cache_read_input_tokens: read,
            cache_creation_input_tokens: write,
            total_tokens: uncached + output + read + write,
            usage_count: 1,
          },
        },
        prices
      )
      if (estimate.unpricedModelIds.length || !nonnegative(estimate.costUsd)) return null
      total += estimate.costUsd
    }
  }
  return calls.length && nonnegative(total) ? { total, estimated } : null
}
