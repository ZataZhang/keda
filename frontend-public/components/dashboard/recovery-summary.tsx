import type { RuntimeTaskEntry } from "@/lib/api/types"

type RecoverySummary = {
  title: string
  count: string
  evidence: string
  next: string
  raw: string
}

/** 只解析 Runner 的恢复记录。旧版追加尝试的计数和证据来自不同轮次，不能当作本轮结论。 */
export function recoverySummary(
  task: RuntimeTaskEntry
): RecoverySummary | null {
  const raw = task.last_error_summary?.trim()
  if (task.status !== "failed" || !raw || task.failure_reason) return null
  const marker = raw.lastIndexOf("[kc-recovery-decision] action=")
  if (marker < 0) return null
  const header = raw.slice(0, marker)
  const decision = raw.slice(marker)
  const reason = decision.match(/^原因：(.+)$/m)?.[1]?.trim()
  if (!reason) return null
  const legacy = reason.startsWith("诊断建议的追加修复仍失败")
  const extra = reason.startsWith("诊断后追加 1 次尝试")
  const attempts = header.match(
    /Failed after (\d+) attempts?\.|累计 (\d+) 次尝试/
  )
  const total = attempts?.[1] ?? attempts?.[2]
  const count =
    total && !legacy ? `累计 ${total} 次${extra ? "（含追加 1 次）" : ""}` : ""
  const observation = legacy
    ? ""
    : (decision.match(/^证据：([\s\S]*?)\n下一步：/m)?.[1]?.trim() ?? "")
  const next = decision.match(/^下一步：([\s\S]*)/m)?.[1]?.trim() ?? ""
  const timeout = (extra ? observation : header).match(
    /Realistic Validation item (\d+) timed out when keda re-ran its command \(>(\d+)s\)/
  )
  const command =
    timeout && observation.match(/re-ran its command \(>\d+s\): `(.+?)`\./)?.[1]
  const evidence = command ? `验收命令 · ${command}` : observation
  let title = reason
  if (legacy) title = "追加尝试失败，旧记录未确认最新原因"
  else if (timeout) title = `RV-${timeout[1]} 验收超时（${timeout[2]} 秒）`
  else if (header.startsWith("相同验收项连续")) title = header.split("。")[0]
  else if (extra && evidence) title = evidence.split(" · ").slice(-1)[0]
  return { title, count, evidence, next, raw }
}

/** 聚合失败的可读标题与累计次数，供任务表和详情共用。 */
export function recoveryHeadline(summary: RecoverySummary): string {
  return [summary.title, summary.count].filter(Boolean).join(" · ")
}

/** 原始诊断按需展开，避免长命令和历史日志遮住下一步。 */
export function RecoveryDetails({ summary }: { summary: RecoverySummary }) {
  return (
    <section
      className="space-y-2 text-sm break-words"
      data-testid="recovery-details"
    >
      <p className="font-medium">{recoveryHeadline(summary)}</p>
      {summary.evidence && summary.evidence !== summary.title && (
        <p className="whitespace-pre-wrap text-muted-foreground">
          {summary.evidence}
        </p>
      )}
      {summary.next && (
        <p className="whitespace-pre-wrap">下一步 · {summary.next}</p>
      )}
      <details>
        <summary className="cursor-pointer text-xs text-muted-foreground">
          原始诊断
        </summary>
        <p className="mt-2 whitespace-pre-wrap text-muted-foreground">
          {summary.raw}
        </p>
      </details>
    </section>
  )
}
