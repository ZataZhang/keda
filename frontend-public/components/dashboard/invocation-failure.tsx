"use client"

import { useCallback } from "react"
import { fetchIssueLog } from "@/lib/api/console"
import type { RunInvocationDetailEntry } from "@/lib/api/types"
import { useResource } from "@/lib/use-console-resource"

const categories: Record<string, string> = {
  timeout: "执行超时。",
  agent_unavailable: "执行器不可用，请检查安装和配置。",
  os_error: "操作系统无法执行该命令。",
  runtime_error: "执行期间发生运行时错误。",
  quota_limit: "上游服务达到用量上限或触发限流，请等待额度窗口重置或切换执行器。",
  balance_exhausted: "上游服务账户余额不足，请充值或切换执行器。",
}

/** 从限流错误行中提取恢复时间，仅返回清理后的短文本。 */
function extractResetAt(message: string): string | null {
  const match = message.match(/resets\s+at\s+(\S+)|try again\s+at\s+([^\n]+)/i)
  const raw = (match?.[1] ?? match?.[2] ?? "").trim().replace(/[.,;)]+$/, "")
  return raw || null
}

/** 只展示可识别的诊断，避免把错误行里的凭据和提示词放到详情页。 */
function describeError(message: string) {
  if (/OAuth session expired and could not be refreshed/i.test(message))
    return "OAuth 登录已过期，自动刷新失败。请在执行任务的机器上重新登录该执行器。"
  if (/failed to authenticate|authentication failed|invalid api key|unauthorized/i.test(message))
    return "身份验证失败，请检查执行器的登录状态或 API 密钥。"
  if (/insufficient\s+balance|credit(?:s)?\s+(?:exhausted|insufficient)/i.test(message))
    return categories.balance_exhausted
  if (
    /usage limit|quota exceeded|insufficient[_\s]quota|daily count exceeded|spend limit|resource.exhausted|已达到\s*Token Plan\s*用量上限|request rejected \(429\)|rate.?limit|too many requests|\boverloaded\b/i.test(
      message,
    )
  ) {
    const resetAt = extractResetAt(message)
    return resetAt
      ? `上游服务达到用量上限或触发限流（预计恢复时间：${resetAt}），请等待重置或切换执行器。`
      : categories.quota_limit
  }
  if (/timed out|timeout/i.test(message)) return "请求超时。"
  if (/connection refused|connection reset/i.test(message)) return "连接被拒绝或中断。"
  if (/permission denied/i.test(message)) return "权限不足。"
  return null
}

/** 严格限定在当前尝试的完整调用区间内，遇到交错调用就放弃判断。 */
async function readFailure(repoId: string, issueNumber: number, attemptId: string, invocation: string) {
  let offset = 0
  let pending = ""
  let inside = false
  let reason: string | null = null
  while (offset < 8 * 1024 * 1024) {
    const chunk = await fetchIssueLog({ repoId, issueNumber, attemptId, offset })
    if (chunk.status !== "ok" || chunk.attempt_id !== attemptId) break
    const lines = (pending + chunk.content).split("\n")
    pending = chunk.eof ? "" : lines.pop() ?? ""
    for (const line of lines) {
      const marker = line.match(/\[kc-invocation-(start|end)\] invocation=(\S+)/)
      if (marker) {
        if (inside) return marker[1] === "end" && marker[2] === invocation ? reason : null
        inside = marker[1] === "start" && marker[2] === invocation
      } else if (inside) {
        const trimmed = line.trim()
        if (!trimmed || /^(?:\[\d\d:\d\d:\d\d\] )?\[agent (?:tool|thinking)\]/.test(trimmed)) {
          continue
        }
        const error = trimmed.match(/^(?:\[\d\d:\d\d:\d\d\] )?\[agent error\] (.+)/)
        reason = describeError(error ? error[1] : trimmed) ?? reason
      }
    }
    if (chunk.eof || chunk.next_offset <= offset) break
    offset = chunk.next_offset
  }
  return null
}

/** 只有选中的失败调用才读取日志，缺少证据时保留退出码和查阅入口。 */
export function InvocationFailure({ repo, issue, run }: {
  repo: string
  issue: number
  run: RunInvocationDetailEntry
}) {
  const { invocation_id: invocation, log_attempt_id: attempt } = run
  const load = useCallback(
    async () => attempt ? readFailure(repo, issue, attempt, invocation) : null,
    [repo, issue, attempt, invocation]
  )
  const result = useResource(load, JSON.stringify([repo, issue, attempt, invocation]))
  const fallback = categories[run.failure_category ?? ""] ?? "未能识别具体原因，请查看本次日志。"
  return (
    <div className="rounded-md bg-destructive/10 px-3 py-2 text-xs leading-5 text-destructive" role="status">
      <strong>失败原因{run.exit_code != null && ` · 退出码 ${run.exit_code}`}</strong>
      <p>{!result ? "正在读取本次日志…" : result.value || fallback}</p>
    </div>
  )
}
