# 数字员工（ADE）

`kc` 可以作为数字员工底座（ADE）：每个数字员工是一个拥有独立身份和记忆命名空间的 Virtual Actor。它平时休眠、不消耗 Token，收到私聊消息或 Webhook 事件后被唤醒，在后台串行处理。

它只提供「有身份、可寻址、有记忆」的常驻执行通道，不提供员工之间的群组协作；跨角色协作通过任务单与交付物传递。

## 创建员工

```bash
kc employee create --id video-editor --name "剪辑助手" --repo-id keda --workflow video-pipeline
kc employee list --json
kc employee show video-editor
```

| 参数 | 说明 |
| --- | --- |
| `--id` | 唯一的员工 ID（小写字母、数字、`.`、`_`、`-`）。 |
| `--name` | 显示名称。 |
| `--persona` | 岗位人设，用于直接对话回复。 |
| `--repo-id` | 执行任务所在的已注册仓库 ID。 |
| `--workflow` | 收到任务时启动的工作流 ID，需已存在于该仓库的 `.kedacode/workflows/`。省略时员工直接对话回复。 |
| `--preset` | 回复所用的模型预设名。 |

每个员工使用独立的记忆命名空间 `employee:<id>`，完成的任务会写入该员工的岗位记忆。

## 私聊派活与人工审阅

```bash
kc employee send video-editor "把素材剪成 30 秒竖屏"
kc employee history video-editor --limit 50
```

- 绑定了工作流的员工会把消息作为任务启动一次工作流运行，并把节点里程碑、本地产物附件和 `wait.human_review` 等待位置汇报到私聊频道。
- 员工停在人工审阅时，回复修改意见会按 `rework` 返工，回复 `/approve` 放行，也可以用 `/rework <意见>` 显式要求返工。
- `kc employee send` 默认等待员工处理完当前消息；加 `--detach` 只入队。
- 向不存在的员工发消息返回退出码 `3`，重复创建返回 `5`。

## Console

Console 的「Employees」页面（`/app/employees`）提供员工列表、状态徽章（休眠 / 执行中 / 待确认）、私聊图文消息流、产物预览和放行 / 返工按钮。页面只调用下面的公开接口。

## HTTP 与 SSE 接口

所有接口位于 `/api/v1`，时间戳为带偏移的 UTC。

| 方法与路径 | 用途 |
| --- | --- |
| `POST /employees`、`GET /employees`、`GET /employees/{id}`、`PATCH /employees/{id}` | 创建、列出、读取和更新员工；`PATCH` 传 `{"active": false}` 或 `DELETE /employees/{id}` 表示停用。 |
| `POST /employees/{id}/messages` | 发送消息：`{"text": "..."}`，返回 `202` 和已写入的消息。 |
| `GET /channels`、`GET /channels/{channel_id}/messages?after_sequence=N` | 列出频道并按序号读取消息历史。 |
| `GET /channels/{channel_id}/events?after_sequence=N` | SSE 事件流，每条 `message` 事件的 `data` 是一条频道消息。 |
| `GET /channels/{channel_id}/artifacts/{attachment_id}` | 读取消息引用的本地产物，路径限定在员工所属工作区内。 |
| `POST /webhooks`、`GET /webhooks`、`DELETE /webhooks/{hook_id}` | 登记、列出（可按 `employee_id` 过滤）和删除 Webhook 订阅；创建响应一次性返回 `secret`。 |
| `GET /webhooks/{hook_id}/deliveries` | 查看出站订阅的投递记录与失败原因。 |

消息的 `event_type` 取值：`text`、`status`、`milestone`、`human_review`、`error`。

## 双向 Webhook

```bash
kc employee webhook add video-editor --direction outgoing --url https://example.com/hook
kc employee webhook add video-editor --direction inbound
kc employee webhook list video-editor
kc employee webhook remove <hook_id>
```

创建时返回的 `secret` 只显示一次。

### 出站（kc → 外部）

注册 `outgoing` Webhook 后，员工的聊天 / 状态 / 回复消息（payload `type` 为 `message.created`）、`human_review.requested`、`workflow.completed` 和 `workflow.failed` 事件会以 HTTP POST JSON 推送到目标地址；节点里程碑消息（含产物附件）与错误消息**不推送**。payload 形如 `{"event_id", "type", "occurred_at", "message"}`：

- 请求头 `X-Keda-Signature-256: sha256=<HMAC-SHA256(请求体)>`，`X-Keda-Event-Id` 为幂等键。
- 非 2xx 响应或网络错误按指数退避重试，共尝试 3 次（首次投递 + 2 次重试）后标记 `failed`；失败只记录在投递记录中，不阻塞员工执行。
- `GET /webhooks/{hook_id}/deliveries` 查看投递状态与失败原因。

### 入站（外部 → kc）

向 `POST /api/v1/webhooks/inbound/{hook_id}` 发送 `{"text": "..."}`：

- 鉴权：请求头 `X-Keda-Signature-256: sha256=<HMAC-SHA256(原始请求体)>`，或 `Authorization: Bearer <secret>`。
- 请求体上限 1 MB，超过返回 `413`。
- 请求头 `X-Keda-Event-Id` 必填，重复的事件 ID 被幂等忽略（返回 `{"accepted": false}`）。
- 验签通过后消息写入目标员工的 Mailbox 并唤醒 Actor。员工等待审阅时，事件文本同样可以是修改意见或 `/approve`。
