"use client"
import { createContext, useContext } from "react"
import type {
  EvaluationRunDetail,
  EvaluationPresetSnapshot,
  EvaluationResult,
  EvaluationScore,
  ModelTokenPricing,
} from "@/lib/api/types"
import { Input } from "@/components/ui/input"
import { formatUsdCost } from "@/lib/model-pricing"
import { benchmarkCost } from "./ablation-cost"

export const EvaluationPrices = createContext<ModelTokenPricing[]>([])
export type Budget = {
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
  limit_usd?: number
}
export const emptyBudget: Budget = {
  input_tokens: 0,
  output_tokens: 0,
  cache_read_input_tokens: 0,
  cache_creation_input_tokens: 0,
}

/** 仅在四类用量与总量吻合时使用快照或当前价。 */
function amount(
  snapshot: EvaluationPresetSnapshot | undefined,
  usage: Record<string, unknown> | null,
  prices: ModelTokenPricing[]
) {
  if (snapshot?.kind === "calibration") return 0
  if (!snapshot?.model || !usage) return null
  const input = usage.input_tokens,
    output = usage.output_tokens
  const read = usage.cache_read_input_tokens ?? usage.cache_read_tokens ?? 0
  const write = usage.cache_creation_input_tokens ?? usage.cache_creation_tokens ?? 0
  if (
    typeof input !== "number" ||
    typeof output !== "number" ||
    typeof read !== "number" ||
    typeof write !== "number"
  )
    return null
  // 历史记录可能只有含缓存总量，不能推断读写比例。
  if (usage.total_tokens != null && usage.total_tokens !== input + output + read + write) return null
  return (
    benchmarkCost(
      [
        {
          model: snapshot.model,
          usage: {
            input_tokens: input,
            output_tokens: output,
            cache_read_input_tokens: read,
            cache_creation_input_tokens: write,
          },
        },
      ],
      snapshot.price_snapshot ? [snapshot.price_snapshot] : prices
    )?.total ?? null
  )
}

/** 金额不完整时不将部分和作为总费用。 */
export function sumCosts(values: (number | null)[]) {
  return values.length && values.every((v) => v !== null)
    ? values.reduce<number>((sum, v) => sum + (v ?? 0), 0)
    : null
}

/** 候选和评审分别匹配各自的冻结价格。 */
export function evaluationCost(
  detail: EvaluationRunDetail,
  entry: EvaluationResult | EvaluationScore,
  prices: ModelTokenPricing[]
) {
  const snapshot =
    "judge_preset_id" in entry
      ? detail.run.judge_preset_snapshots.find((p) => p.preset_name === entry.judge_preset_id)
      : detail.run.execution_preset_snapshots.find((p) => p.preset_name === entry.execution_preset_id)
  return amount(snapshot, entry.usage_summary, prices)
}

/** 费用缺失与明确的零金额分开显示。 */
export function usd(cost: number | null) {
  return cost === null ? "—" : formatUsdCost(cost)
}

/** 按每个候选与全部已选评审的调用次数预估。 */
function forecast(
  plan: { executors: EvaluationPresetSnapshot[]; judges: EvaluationPresetSnapshot[]; rounds: number },
  budget: Budget,
  prices: ModelTokenPricing[]
) {
  const execution = sumCosts(plan.executors.map((model) => amount(model, budget, prices)))
  const judging = plan.judges.length ? sumCosts(plan.judges.map((model) => amount(model, budget, prices))) : 0
  return execution === null || judging === null
    ? null
    : plan.rounds * (execution + plan.executors.length * judging)
}

/** 仅在用户输入假设后给出预算，不把未知用量默认成真实零费用。 */
export function BudgetEditor({
  plan,
  budget,
  change,
}: {
  plan: Parameters<typeof forecast>[0]
  budget: Budget
  change: (budget: Budget) => void
}) {
  const prices = useContext(EvaluationPrices)
  const estimate =
    plan.rounds && Object.keys(emptyBudget).some((key) => budget[key as keyof Budget])
      ? forecast(plan, budget, prices)
      : null
  return (
    <section className="space-y-3 rounded-lg border p-4 text-sm" aria-label="评测预算">
      <div className="flex flex-wrap justify-between gap-2">
        <strong>费用预估</strong>
        <span>
          预计 {usd(estimate)}{" "}
          {budget.limit_usd && estimate != null && estimate > budget.limit_usd ? " · 超出提醒金额" : ""}
        </span>
      </div>
      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
        {(Object.keys(emptyBudget) as (keyof typeof emptyBudget)[]).concat("limit_usd").map((key, index) => (
          <label key={key} className="space-y-1 text-xs">
            {["未缓存输入", "输出", "缓存读取", "缓存写入", "预算提醒（USD）"][index]}
            <Input
              type="number"
              min={0}
              step={key === "limit_usd" ? "any" : 1}
              placeholder="选填"
              value={budget[key] || ""}
              onChange={(e) =>
                change({
                  ...budget,
                  [key]:
                    key === "limit_usd"
                      ? Math.max(0, Number(e.target.value)) || undefined
                      : Math.min(1e9, Math.max(0, Math.floor(Number(e.target.value)))),
                })
              }
            />
          </label>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        前四项为单次调用的 Token 假设，空项按 0
        计算。按所有候选和已选评审均执行估算，授权前不会发送评审。缺模型单价时请先设置价格。提醒金额不限制实际扣费。
      </p>
    </section>
  )
}

/** 运行费用包含可计价的候选和已执行的评审，不将待授权或拒绝外发计入调用。 */
export function RunCosts({ detail }: { detail: EvaluationRunDetail }) {
  const prices = useContext(EvaluationPrices)
  const { run, results, scores } = detail
  const executors = run.execution_preset_snapshots,
    judges = run.judge_preset_snapshots
  const rounds = run.case_ids.length * run.repeats
  const calls = [
    ...results,
    ...scores.filter((s) => s.score_status !== "unauthorized" && s.score_status !== "cancelled"),
  ]
  const costs = calls.map((entry) => evaluationCost(detail, entry, prices))
  const budget = executors[0]?.budget
  const predicted =
    budget &&
    Object.keys(emptyBudget).some((key) => budget[key as keyof Budget]) &&
    [...executors, ...judges].every((p) => p.price_snapshot)
      ? forecast({ executors, judges, rounds }, budget, prices)
      : null
  const total =
    results.length === rounds * executors.length && run.status === "completed" ? sumCosts(costs) : null
  const known = costs.filter((v): v is number => v !== null)
  const spend = sumCosts(known)
  return (
    <span className="flex flex-wrap gap-x-4 gap-y-1">
      <span>
        {total === null ? "已知费用" : "总费用估算"} {usd(spend)} · 已计价 {known.length}/{calls.length}
      </span>
      <span>
        {[...executors, ...judges].every((p) => p.price_snapshot) ? "创建时价格" : "缺快照时使用当前价"}
      </span>
      {costs.length > known.length && <span>部分调用缺少模型、单价或完整用量</span>}
      {predicted !== null && (
        <span>
          预算估算 {usd(predicted)}
          {total !== null ? " · 差额 " + usd(total - predicted) : ""}
        </span>
      )}
      {budget?.limit_usd && (
        <span>
          提醒金额 {usd(budget.limit_usd)}
          {spend !== null && spend > budget.limit_usd ? " · 已超出" : ""}
        </span>
      )}
    </span>
  )
}
