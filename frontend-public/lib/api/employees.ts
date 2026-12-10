import { apiGet, apiPatch, apiPost, apiDelete } from "./client";

const BASE_PATH = "/v1";

/** 数字员工配置与 Actor 运行状态。 */
export interface EmployeeProfile {
  employee_id: string;
  name: string;
  persona: string;
  repository_id: string | null;
  default_workflow_id: string | null;
  preset: string | null;
  memory_scope: string;
  actor_state: "sleeping" | "running" | "waiting";
  active_run_id: string | null;
  status: "active" | "disabled";
  created_at: string;
  updated_at: string;
}

/** 员工列表项：附带已有私聊频道 ID（尚未对话时为空）。 */
export interface EmployeeListItem extends EmployeeProfile {
  channel_id: string | null;
}

/** 频道消息引用的本地产物。 */
export interface MessageAttachment {
  attachment_id: string;
  name: string;
  path: string;
  mime_type: string;
  size_bytes: number | null;
}

/** 频道内一条文本、状态、里程碑或人工审阅消息。 */
export interface EmployeeMessage {
  message_id: string;
  channel_id: string;
  employee_id: string;
  sequence: number;
  sender: "human" | "employee" | "system";
  event_type: "text" | "status" | "milestone" | "human_review" | "error";
  text: string;
  payload: Record<string, unknown>;
  attachments: MessageAttachment[];
  created_at: string;
}

/** 创建员工的请求字段。 */
export interface EmployeeCreateInput {
  employee_id: string;
  name: string;
  persona?: string;
  repository_id?: string | null;
  default_workflow_id?: string | null;
  preset?: string | null;
}

/**
 * 读取全部数字员工。
 *
 * @returns 员工及其私聊频道 ID。
 */
export async function fetchEmployees(): Promise<EmployeeListItem[]> {
  const response = await apiGet<{ employees: EmployeeListItem[] }>(`${BASE_PATH}/employees`);
  return response.employees;
}

/**
 * 创建数字员工。
 *
 * @param input - 员工配置。
 * @returns 新建员工的配置。
 */
export async function createEmployee(input: EmployeeCreateInput): Promise<EmployeeProfile> {
  const response = await apiPost<{ employee: EmployeeProfile }>(`${BASE_PATH}/employees`, input);
  return response.employee;
}

/**
 * 更新员工配置或启停状态。
 *
 * @param employeeId - 员工 ID。
 * @param patch - 要更新的字段。
 * @returns 更新后的员工配置。
 */
export async function updateEmployee(
  employeeId: string,
  patch: Partial<Pick<EmployeeProfile, "name" | "persona" | "default_workflow_id" | "preset">> & {
    active?: boolean;
  },
): Promise<EmployeeProfile> {
  const response = await apiPatch<{ employee: EmployeeProfile }>(
    `${BASE_PATH}/employees/${encodeURIComponent(employeeId)}`,
    patch,
  );
  return response.employee;
}

/**
 * 读取员工私聊频道的历史消息。
 *
 * @param channelId - 频道 ID。
 * @param afterSequence - 只读此序号之后的消息。
 * @returns 按序号升序的消息。
 */
export async function fetchChannelMessages(
  channelId: string,
  afterSequence = 0,
): Promise<EmployeeMessage[]> {
  const response = await apiGet<{ messages: EmployeeMessage[] }>(
    `${BASE_PATH}/channels/${encodeURIComponent(channelId)}/messages?after_sequence=${afterSequence}`,
  );
  return response.messages;
}

/**
 * 向员工私聊发送消息并唤醒其 Actor。
 *
 * @param employeeId - 员工 ID。
 * @param text - 消息内容；`/approve`、`/rework <意见>` 为显式指令。
 * @returns 已写入的人类消息。
 */
export async function sendEmployeeMessage(
  employeeId: string,
  text: string,
): Promise<EmployeeMessage> {
  const response = await apiPost<{ message: EmployeeMessage }>(
    `${BASE_PATH}/employees/${encodeURIComponent(employeeId)}/messages`,
    { text },
  );
  return response.message;
}

/**
 * 打开频道实时消息流的 SSE 地址。
 *
 * @param channelId - 频道 ID。
 * @param afterSequence - 从此序号之后开始推送。
 * @returns 可直接交给 EventSource 的同源地址。
 */
export function channelEventsUrl(channelId: string, afterSequence = 0): string {
  return `/api${BASE_PATH}/channels/${encodeURIComponent(channelId)}/events?after_sequence=${afterSequence}`;
}

/**
 * 读取频道产物的预览或下载地址。
 *
 * @param channelId - 频道 ID。
 * @param attachmentId - 附件 ID。
 * @returns 同源产物地址。
 */
export function artifactUrl(channelId: string, attachmentId: string): string {
  return `/api${BASE_PATH}/channels/${encodeURIComponent(channelId)}/artifacts/${encodeURIComponent(attachmentId)}`;
}

/** Webhook 订阅（不含密钥）。 */
export interface WebhookSubscription {
  hook_id: string;
  employee_id: string | null;
  channel_id: string | null;
  direction: "outgoing" | "inbound";
  url: string | null;
  active: boolean;
  created_at: string;
}

/**
 * 登记出站或入站 Webhook。
 *
 * @param input - 订阅字段。
 * @returns 订阅与仅返回一次的签名密钥。
 */
export async function createWebhook(input: {
  employee_id: string | null;
  direction: "outgoing" | "inbound";
  url?: string | null;
  channel_id?: string | null;
}): Promise<{ webhook: WebhookSubscription; secret: string }> {
  return apiPost<{ webhook: WebhookSubscription; secret: string }>(`${BASE_PATH}/webhooks`, input);
}

/**
 * 读取 Webhook 订阅列表。
 *
 * @param employeeId - 可选，按员工过滤。
 * @returns 订阅列表。
 */
export async function fetchWebhooks(employeeId?: string): Promise<WebhookSubscription[]> {
  const query = employeeId ? `?employee_id=${encodeURIComponent(employeeId)}` : "";
  const response = await apiGet<{ webhooks: WebhookSubscription[] }>(
    `${BASE_PATH}/webhooks${query}`,
  );
  return response.webhooks;
}

/**
 * 删除 Webhook 订阅。
 *
 * @param hookId - 订阅 ID。
 */
export async function deleteWebhook(hookId: string): Promise<void> {
  await apiDelete(`${BASE_PATH}/webhooks/${encodeURIComponent(hookId)}`);
}
