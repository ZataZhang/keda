import type { IssueCostStatsIssue, IssueModelUsage } from "@/lib/api/types"
import { sumTokenUsageTotals } from "@/lib/token-usage"
import { formatLocalDateTime } from "@/lib/utils"

/** 选中日期或执行器后从对应执行重新合计，避免将整条 Issue 的费用归给单个执行器。 */
export function sliceIssues(issues: IssueCostStatsIssue[], day: string, agent: string) {
  if (!day && !agent) return issues
  return issues.flatMap((issue) => {
    const executions = issue.executions.filter(
      (run) =>
        (!day || formatLocalDateTime(run.started_at).slice(0, 10) === day) &&
        (!agent || (run.agent || "未知") === agent)
    )
    if (!executions.length) return []
    const models = new Map<string, IssueModelUsage>()
    for (const run of executions)
      for (const usage of run.model_usage) {
        const prev = models.get(usage.model_id)
        models.set(
          usage.model_id,
          prev
            ? {
                ...usage,
                totals: sumTokenUsageTotals([prev.totals, usage.totals]),
                configuration_fallback_count:
                  prev.configuration_fallback_count + usage.configuration_fallback_count,
                unresolved_model_alias_count:
                  prev.unresolved_model_alias_count + usage.unresolved_model_alias_count,
              }
            : usage
        )
      }
    const model_usage = [...models.values()]
    return [
      {
        ...issue,
        executions,
        model_usage,
        period_run_count: executions.length,
        totals: sumTokenUsageTotals(model_usage.map((model) => model.totals)),
        missing_usage_count: executions.reduce((sum, row) => sum + row.missing_usage_count, 0),
      },
    ]
  })
}
