import { estimateModelUsageCost, formatUsdCost } from "@/lib/model-pricing"
import type { RunInvocationDetailEntry, ModelTokenPricing } from "@/lib/api/types"

/** 实际报告优先，分别标记下发与配置来源，别名不参与配置估价。 */
export function describeCall(run: RunInvocationDetailEntry, prices?: ModelTokenPricing[] | null) {
  const config = run.model_config_snapshot
  const model =
    run.reported_model ||
    (run.requested_model
      ? run.requested_model + " · 下发"
      : config
        ? config.model_id + (config.is_alias ? " · 别名" : " · 配置")
        : "")
  const effort = run.requested_reasoning_effort
    ? run.requested_reasoning_effort + " · 下发"
    : config?.reasoning_effort
      ? config.reasoning_effort + " · 配置"
      : ""
  const modelId =
    run.reported_model || run.requested_model || (config?.is_alias === false ? config.model_id : null)
  const usage = run.token_usage
  const estimate = usage && modelId && prices ? estimateModelUsageCost({ [modelId]: usage }, prices) : null
  const cost = estimate && !estimate.unpricedModelIds.length ? estimate.costUsd : undefined
  const fee =
    cost != null
      ? formatUsdCost(cost)
      : !usage
        ? "无用量记录"
        : !modelId
          ? "模型未知"
          : prices === null
            ? "价格读取失败"
            : prices
              ? "未计价"
              : "读取价格中…"
  const caption =
    !run.reported_model && run.requested_model && run.requested_reasoning_effort
      ? "下发 " + run.requested_model + " · " + run.requested_reasoning_effort
      : !run.reported_model && !run.requested_model && config && !run.requested_reasoning_effort
        ? [(config.is_alias ? "别名 " : "配置 ") + config.model_id, config.reasoning_effort]
            .filter(Boolean)
            .join(" · ")
        : [model, effort].filter(Boolean).join(" · ")
  return { model, effort, cost, fee, caption }
}
