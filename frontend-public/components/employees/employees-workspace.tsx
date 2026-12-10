"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { ResourceErrorAlert } from "@/components/agent-runner/resource-error-alert";
import { cn, formatLocalDateTime } from "@/lib/utils";
import {
  channelEventsUrl,
  artifactUrl,
  createEmployee,
  fetchChannelMessages,
  fetchEmployees,
  sendEmployeeMessage,
  type EmployeeListItem,
  type EmployeeMessage,
} from "@/lib/api/employees";

const ACTOR_BADGE: Record<
  EmployeeListItem["actor_state"],
  { label: string; variant: "blocked" | "running" | "review" }
> = {
  sleeping: { label: "休眠", variant: "blocked" },
  running: { label: "执行中", variant: "running" },
  waiting: { label: "待确认", variant: "review" },
};

const EMPTY_CREATE_INPUT = {
  employee_id: "",
  name: "",
  default_workflow_id: "",
  repository_id: "",
  persona: "",
};

interface ChannelHistory {
  channelId: string | null;
  messages: EmployeeMessage[];
}

const EMPTY_HISTORY: ChannelHistory = { channelId: null, messages: [] };

/**
 * 解析 SSE 消息体；无法解析时返回 null 而不是抛错中断流。
 *
 * @param raw - `event.data` 原文。
 * @returns 频道消息，或 null。
 */
function parseStreamMessage(raw: string): EmployeeMessage | null {
  try {
    const parsed = JSON.parse(raw) as EmployeeMessage;
    return typeof parsed.sequence === "number" ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * 渲染消息引用的产物：图片直接预览，其余类型提供新窗口打开链接。
 *
 * @param channelId - 频道 ID。
 * @param message - 带附件的消息。
 * @returns 产物预览节点。
 */
function MessageAttachments({
  channelId,
  message,
}: {
  channelId: string;
  message: EmployeeMessage;
}) {
  return (
    <>
      {message.attachments.map((attachment) => (
        <div key={attachment.attachment_id} className="mt-2">
          {attachment.mime_type.startsWith("image/") ? (
            // 产物来自本机 API 的动态地址，无法在构建期分析尺寸。
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={artifactUrl(channelId, attachment.attachment_id)}
              alt={attachment.name}
              className="max-h-64 max-w-full rounded-md border"
            />
          ) : null}
          <a
            href={artifactUrl(channelId, attachment.attachment_id)}
            target="_blank"
            rel="noreferrer"
            className="text-xs text-sky-700 underline dark:text-sky-300"
            data-testid="employee-artifact-link"
          >
            {attachment.name}
          </a>
        </div>
      ))}
    </>
  );
}

/**
 * 提取可展示的错误文案。
 *
 * @param error - 捕获到的异常。
 * @param fallback - 异常不是 Error 时使用的文案。
 * @returns 错误文案。
 */
function messageTextError(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}

/**
 * 数字员工工作区：员工列表、创建表单与私聊图文消息流。
 *
 * @returns Console「数字员工」页面主体。
 */
export function EmployeesWorkspace() {
  const [employees, setEmployees] = useState<EmployeeListItem[] | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [history, setHistory] = useState<ChannelHistory>(EMPTY_HISTORY);
  const [draft, setDraft] = useState("");
  const [createInput, setCreateInput] = useState(EMPTY_CREATE_INPUT);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [streamRetry, setStreamRetry] = useState(0);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);

  const selected = employees?.find((item) => item.employee_id === selectedId) ?? null;
  const channelId = selected?.channel_id ?? null;
  const messages = history.channelId === channelId ? history.messages : [];
  const lastMessageSequence = messages.at(-1)?.sequence ?? 0;

  const loadEmployees = useCallback(async () => {
    const loaded = await fetchEmployees();
    setEmployees(loaded);
    return loaded;
  }, []);

  const appendMessage = useCallback((message: EmployeeMessage) => {
    setHistory((current) => {
      const baseMessages = current.channelId === message.channel_id ? current.messages : [];
      if (baseMessages.some((item) => item.message_id === message.message_id)) {
        return { channelId: message.channel_id, messages: baseMessages };
      }
      return {
        channelId: message.channel_id,
        messages: [...baseMessages, message].sort((a, b) => a.sequence - b.sequence),
      };
    });
  }, []);

  useEffect(() => {
    let isCancelled = false;
    void (async () => {
      try {
        const loaded = await loadEmployees();
        if (!isCancelled) {
          setSelectedId((current) => current ?? loaded[0]?.employee_id ?? null);
        }
      } catch (error: unknown) {
        if (!isCancelled) {
          setLoadError(messageTextError(error, "数字员工加载失败"));
        }
      }
    })();
    return () => {
      isCancelled = true;
    };
  }, [loadEmployees]);

  useEffect(() => {
    if (!channelId) {
      return;
    }
    let isCancelled = false;
    void (async () => {
      try {
        const loaded = await fetchChannelMessages(channelId);
        if (!isCancelled) {
          setHistory({ channelId, messages: loaded });
        }
      } catch (error: unknown) {
        if (!isCancelled) {
          setActionError(messageTextError(error, "会话历史加载失败"));
        }
      }
    })();
    return () => {
      isCancelled = true;
    };
  }, [channelId]);

  useEffect(() => {
    if (!channelId) {
      return;
    }
    // 从头订阅并按消息 ID 去重：频道刚建立时历史可能晚于连接到达，游标不可靠。
    const source = new EventSource(channelEventsUrl(channelId, 0));
    source.addEventListener("message", (event) => {
      const incoming = parseStreamMessage((event as MessageEvent<string>).data);
      if (incoming) {
        appendMessage(incoming);
      }
    });
    source.onerror = () => {
      source.close();
      window.setTimeout(() => setStreamRetry((tick) => tick + 1), 2000);
    };
    return () => source.close();
  }, [channelId, streamRetry, appendMessage]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ block: "nearest" });
  }, [lastMessageSequence]);

  const handleSend = async (text: string) => {
    const trimmed = text.trim();
    if (!selected || !trimmed) {
      return;
    }
    setBusy(true);
    setActionError(null);
    try {
      appendMessage(await sendEmployeeMessage(selected.employee_id, trimmed));
      setDraft("");
      await loadEmployees();
    } catch (error: unknown) {
      setActionError(messageTextError(error, "消息发送失败"));
    } finally {
      setBusy(false);
    }
  };

  const handleCreate = async () => {
    if (!createInput.employee_id.trim() || !createInput.name.trim()) {
      setActionError("请填写员工 ID 与名称。");
      return;
    }
    setBusy(true);
    setActionError(null);
    try {
      const created = await createEmployee({
        employee_id: createInput.employee_id.trim(),
        name: createInput.name.trim(),
        persona: createInput.persona.trim(),
        repository_id: createInput.repository_id.trim() || null,
        default_workflow_id: createInput.default_workflow_id.trim() || null,
      });
      setCreateInput(EMPTY_CREATE_INPUT);
      await loadEmployees();
      setSelectedId(created.employee_id);
    } catch (error: unknown) {
      setActionError(messageTextError(error, "员工创建失败"));
    } finally {
      setBusy(false);
    }
  };

  const latestReview = [...messages]
    .reverse()
    .find((message) => message.event_type === "human_review");

  return (
    <div className="grid min-w-0 gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
      {loadError ? (
        <div className="col-span-full">
          <ResourceErrorAlert message={loadError} testId="employees-load-error" />
        </div>
      ) : null}
      <aside className="flex min-w-0 flex-col gap-3">
        <section
          className="flex flex-col gap-2 rounded-lg border p-3"
          data-testid="employee-create-form"
        >
          <h2 className="text-sm font-semibold">新建数字员工</h2>
          <Input
            aria-label="员工 ID"
            placeholder="员工 ID，如 video-editor"
            value={createInput.employee_id}
            onChange={(event) =>
              setCreateInput({ ...createInput, employee_id: event.target.value })
            }
          />
          <Input
            aria-label="员工名称"
            placeholder="名称，如 剪辑助手"
            value={createInput.name}
            onChange={(event) => setCreateInput({ ...createInput, name: event.target.value })}
          />
          <Input
            aria-label="岗位人设"
            placeholder="岗位人设（可选）"
            value={createInput.persona}
            onChange={(event) => setCreateInput({ ...createInput, persona: event.target.value })}
          />
          <Input
            aria-label="仓库 ID"
            placeholder="所属仓库 ID（可选）"
            value={createInput.repository_id}
            onChange={(event) =>
              setCreateInput({ ...createInput, repository_id: event.target.value })
            }
          />
          <Input
            aria-label="默认工作流"
            placeholder="默认工作流 ID（可选）"
            value={createInput.default_workflow_id}
            onChange={(event) =>
              setCreateInput({ ...createInput, default_workflow_id: event.target.value })
            }
          />
          <Button size="sm" onClick={handleCreate} disabled={busy} data-testid="employee-create-submit">
            创建
          </Button>
        </section>
        <ul className="flex flex-col gap-1" data-testid="employee-list">
          {employees?.map((item) => (
            <li key={item.employee_id}>
              <button
                type="button"
                onClick={() => setSelectedId(item.employee_id)}
                className={cn(
                  "flex w-full items-center justify-between gap-2 rounded-md border px-3 py-2 text-left text-sm",
                  item.employee_id === selectedId
                    ? "border-primary bg-primary/5"
                    : "border-transparent hover:bg-muted",
                )}
              >
                <span className="flex min-w-0 flex-col">
                  <span className="truncate font-medium">{item.name}</span>
                  <span className="truncate text-xs text-muted-foreground">{item.employee_id}</span>
                </span>
                {item.status === "disabled" ? (
                  <Badge variant="blocked">已停用</Badge>
                ) : (
                  <Badge variant={ACTOR_BADGE[item.actor_state].variant}>
                    {ACTOR_BADGE[item.actor_state].label}
                  </Badge>
                )}
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <section className="flex min-h-[32rem] min-w-0 flex-col rounded-lg border">
        {actionError ? (
          <ResourceErrorAlert message={actionError} testId="employee-action-error" />
        ) : null}
        {employees === null && !loadError ? (
          <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
            加载中…
          </div>
        ) : null}
        {employees !== null && employees.length === 0 ? (
          <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
            还没有数字员工，先在左侧创建一个。
          </div>
        ) : null}
        {selected ? (
          <>
            <header className="flex items-center justify-between border-b px-4 py-3">
              <div className="min-w-0">
                <h2 className="truncate text-sm font-semibold">{selected.name}</h2>
                <p className="truncate text-xs text-muted-foreground">
                  {selected.default_workflow_id
                    ? `默认工作流：${selected.default_workflow_id}`
                    : "未绑定工作流，将直接对话回复"}
                </p>
              </div>
              <Badge variant={ACTOR_BADGE[selected.actor_state].variant}>
                {ACTOR_BADGE[selected.actor_state].label}
              </Badge>
            </header>
            <div
              className="flex flex-1 flex-col gap-3 overflow-y-auto p-4"
              data-testid="employee-message-list"
            >
              {messages.map((message) => (
                <div
                  key={message.message_id}
                  className={cn(
                    "flex max-w-[85%] flex-col rounded-lg border px-3 py-2 text-sm",
                    message.sender === "human"
                      ? "self-end border-primary/40 bg-primary/10"
                      : "self-start bg-card",
                    message.event_type === "human_review"
                      ? "border-blue-300 dark:border-blue-900"
                      : "",
                    message.event_type === "error" ? "border-red-300 dark:border-red-900" : "",
                  )}
                  data-testid={`employee-message-${message.event_type}`}
                >
                  <span className="text-xs text-muted-foreground">
                    {message.sender === "human" ? "我" : message.sender === "system" ? "系统" : selected.name}{" "}
                    · {formatLocalDateTime(message.created_at)}
                  </span>
                  <p className="whitespace-pre-wrap break-words">{message.text}</p>
                  <MessageAttachments channelId={channelId ?? ""} message={message} />
                </div>
              ))}
              {channelId ? null : (
                <div className="text-sm text-muted-foreground">
                  发送第一条消息即可开始对话。
                </div>
              )}
              <div ref={messagesEndRef} />
            </div>
            {latestReview && selected.actor_state === "waiting" ? (
              <div className="flex items-center gap-2 border-t px-4 py-2">
                <Button
                  size="sm"
                  onClick={() => handleSend("/approve")}
                  disabled={busy}
                  data-testid="employee-approve"
                >
                  放行
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() =>
                    handleSend(draft.trim() ? `/rework ${draft.trim()}` : "/rework")
                  }
                  disabled={busy}
                  data-testid="employee-rework"
                >
                  按意见返工
                </Button>
              </div>
            ) : null}
            <div className="flex items-end gap-2 border-t px-4 py-3">
              <Textarea
                aria-label="消息内容"
                placeholder={
                  selected.actor_state === "waiting"
                    ? "回复修改意见会触发返工；/approve 直接放行"
                    : "描述要交给员工的任务"
                }
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    void handleSend(draft);
                  }
                }}
                className="min-h-10"
              />
              <Button
                size="sm"
                onClick={() => handleSend(draft)}
                disabled={busy || !draft.trim()}
                data-testid="employee-send"
              >
                发送
              </Button>
            </div>
          </>
        ) : null}
      </section>
    </div>
  );
}
