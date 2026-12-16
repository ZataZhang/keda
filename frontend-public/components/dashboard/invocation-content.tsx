"use client"

import { useCallback, useState, type ReactNode } from "react"
import { fetchInvocationContent } from "@/lib/api/console"
import { readRun, useResource } from "@/components/workflows/workflow-data"

/** 统一折叠区，只在展开时启动读取。 */
function ContentSection({
  title,
  onOpen,
  children,
}: {
  title: string
  onOpen: () => void
  children: ReactNode
}) {
  return (
    <details
      className="min-w-0 border-t pt-3 text-xs"
      onToggle={(event) => {
        if (event.currentTarget.open) onOpen()
      }}
    >
      <summary className="cursor-pointer font-medium">{title}</summary>
      <div className="mt-2 min-w-0 space-y-2 text-muted-foreground">{children}</div>
    </details>
  )
}

/** 以纯文本呈现会话内容，保留原有换行。 */
function Transcript({ text }: { text: string }) {
  return (
    <pre className="max-h-80 overflow-auto rounded-md bg-muted/60 p-3 leading-5 [overflow-wrap:anywhere] whitespace-pre-wrap text-foreground">
      {text}
    </pre>
  )
}

/** 首次展开后读取该进程的可见消息；切换调用时销毁原有内容。 */
export function InvocationContent({
  repo,
  issue,
  invocation,
  finished,
}: {
  repo: string
  issue: number
  invocation: string
  finished?: string | null
}) {
  const [enabled, setEnabled] = useState(false)
  const load = useCallback(
    async () =>
      enabled
        ? fetchInvocationContent({ repo_id: repo, issue_number: issue, invocation_id: invocation })
        : null,
    [enabled, repo, issue, invocation]
  )
  const snapshot = useResource(
    load,
    enabled ? JSON.stringify([repo, issue, invocation, finished]) : undefined
  )
  const record = snapshot?.value
  const notice = snapshot?.error
    ? "无法读取本机会话，请检查本机 Console 和调用记录。"
    : record?.notice || (!record ? "正在读取会话…" : null)
  const open = () => setEnabled(true)
  return (
    <>
      <ContentSection title="实际输入 Prompt" onOpen={open}>
        {notice || (record?.prompt ? <Transcript text={record.prompt} /> : "未记录可确认的提示词。")}
      </ContentSection>
      <ContentSection title="Agent 最终回复" onOpen={open}>
        {notice || (record?.reply ? <Transcript text={record.reply} /> : "未找到可确认的最终回复。")}
      </ContentSection>
      <ContentSection
        title={"工具调用记录" + (record?.tool_count != null ? " · " + record.tool_count + " 次" : "")}
        onOpen={open}
      >
        {notice ||
          (record?.tools?.length ? (
            <div className="max-h-80 divide-y overflow-auto rounded-md border px-3">
              {record.tools.map((tool, index) => (
                <details key={index} className="py-2">
                  <summary className="cursor-pointer [overflow-wrap:anywhere] text-foreground">
                    {index + 1}. {tool.name}
                  </summary>
                  <Transcript text={tool.arguments || "无参数"} />
                </details>
              ))}
              {(record.tool_count ?? 0) > record.tools.length && (
                <p className="py-2">仅展示前 {record.tools.length} 次。</p>
              )}
            </div>
          ) : (
            "未记录工具调用。"
          ))}
      </ContentSection>
    </>
  )
}

/** 仅按运行和激活标识读取节点快照，不用节点名称或时间推断。 */
export function NodeContent({ run, execution }: { run?: string | null; execution?: string | null }) {
  const [enabled, setEnabled] = useState(false)
  const snapshot = useResource(readRun, enabled && execution ? run || undefined : undefined)
  const step = snapshot?.value?.executions.find((candidate) => candidate.execution_id === execution)
  if (!run || !execution) return null
  return (
    <ContentSection title="工作流节点输入输出" onOpen={() => setEnabled(true)}>
      {snapshot?.error ? (
        "节点记录读取失败。"
      ) : !snapshot?.value ? (
        "正在读取节点…"
      ) : !step ? (
        "未找到这次节点执行。"
      ) : (
        <>
          {(["inputs", "outputs"] as const).map((key) => (
            <div className="space-y-1" key={key}>
              <strong className="font-medium text-foreground">
                {key === "inputs" ? "节点输入" : "节点输出与产物"}
              </strong>
              {Object.keys(step[key]).length ? (
                <Transcript text={JSON.stringify(step[key], null, 2)} />
              ) : (
                <p>本次节点未记录{key === "inputs" ? "输入" : "输出"}字段。</p>
              )}
            </div>
          ))}
          {step.result && <p>节点结果 · {step.result}</p>}
        </>
      )}
    </ContentSection>
  )
}
