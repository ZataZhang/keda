# PRD: 数字员工 ADE 底座、Virtual Actor 与单员工对话闭环（MVP）

- GitHub Issue: https://github.com/ZataZhang/keda/issues/561

> ⛔ **交付前置**：排在 [P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md](P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md)（`#555`）之后开工；先实施会迫使本功能猜测无 Issue `WorkflowRun` 与 `wait.human_review` 契约并重复造轮子。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。
> ⏸️ **验收状态**：验证阻塞 — 执行侧验证尚未完成，前置契约与后续工作见 §13 Final Reconciliation。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

Part A 供需求方审阅行为与选择。Part B 供执行器实施。§1 与 §2 的确认框属于用户，确认后即可进入实施。

## Feature Overview (功能一览)

本节投影自 §10 Functional Requirements。行为验收以 §1 样例和 §7.6 为准。

- **独立数字员工注册与隔离记忆**（FR-1）支持创建、查询、更新和停用独立数字员工（`EmployeeProfile`），每个员工拥有独立身份、人设/技能/工具权限、默认工作流和独立 Loop Memory 命名空间。
- **Virtual Actor 逻辑常驻与按需唤醒**（FR-2）每个数字员工维护持久化的收件箱（Mailbox）与长对话上下文；无事时休眠零 Token 消耗，收到私聊消息、托管工作流事件或定时唤醒时自动恢复上下文执行。
- **统一频道原语与图文消息流**（FR-3）提供无 UI 耦合的 `Channel / Thread` 消息流，支持文本、结构化状态卡片、本地图片/文件产物附件；私聊作为首个频道形态，并原生预留多员工群组扩展字段（供切面 2 复用）。
- **桥接 `#555` 工作流与中途插话纠偏**（FR-4）数字员工在对话中可发起并托管 `#555` 独立工作流，将阶段里程碑、产物截图和 `wait.human_review` 请求转成频道消息；人在对话中回复即可驱动放行、带意见返工或触发 `kc handoff`。
- **ADE 双向兼容契约（HTTP / SSE / CLI / 双向 Webhook）**（FR-5）对外提供稳定无 UI 耦合的 HTTP REST + SSE 事件流、`kc employee` JSON CLI，以及**双向 Webhook**——支持 **Incoming Webhook**（外部系统/数字员工产品推送事件直接入队唤醒员工 Actor）与 **Outgoing Webhook**（带 HMAC 签名与退避重试的主动推送），供第三方数字员工产品与自有客户端同等接入。
- **Console 第一方参考客户端**（FR-6）在 `frontend-public/`（`kc Console`）新增「数字员工 / 对话」视图，严格通过上述公开 HTTP/SSE API 渲染员工列表、私聊图文流、产物预览与审批/插话输入，不走任何私有后门。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

当前 `kc` 已具备 `kc handoff` 中途改派、后台 Loop Memory 和（正在 `#555` 落地的）脱离 GitHub Issue 的通用工作流底座，但仍缺少面向「数字员工」的 ADE（Agent Development Environment）运行时抽象：

1. **缺少独立员工与常驻会话模型**：每次任务都是一次性 `WorkflowRun` 或 CLI 调用，没有「同一个数字员工跨任务持续在线、保留上下文与岗位记忆」的载体。
2. **缺少异步图文协作流**：任务执行中缺少面向人的阶段性图文反馈入口，无法像发消息一样随时插话纠偏或审片放行。
3. **缺少面向外部产品的标准接入面**：`kc` 的核心定位是 ADE——既要支撑我们自己的数字员工界面，也要让其他数字员工产品（或飞书/自建 IM）能通过标准 API + Webhook 主动推送直接把 `kc` 当底座使用。

### Interpretation (解读回显)

#### 行为样例（验收标准直接转录自下表；改错任何一格即同步改验收口径）

| 场景 | 输入 / 操作 | 预期可观察结果 |
|---|---|---|
| 创建数字员工 | 执行 `kc employee create --id video-editor --name "剪辑助手" --workflow video-pipeline` 或调用对应 HTTP API | 员工持久化落盘，拥有独立记忆命名空间；休眠状态零后台 Token 消耗；CLI 与 Console 员工列表均可见 |
| 私聊派发任务与按需唤醒 | 在 Console 私聊框或通过 `kc employee send video-editor "把素材剪成 30 秒竖屏"` 发送消息 | 消息写入员工 Mailbox 并唤醒 Virtual Actor；员工在私聊频道回复确认并启动对应的 `WorkflowRun`，频道内实时出现进度事件 |
| 图文里程碑与人工审片放行 | 托管的 `WorkflowRun` 产出本地截图/视频并停在 `wait.human_review` | 频道内自动生成带产物附件/预览的汇报消息；同时向已注册的 Webhook 推送 `human_review.requested` 事件；人在私聊回复「片头太长，剪掉 3 秒」后，自动触发工作流返工并继续推进 |
| 外部数字员工产品双向 Webhook 接入 | 注册 Outgoing Webhook 并配置 Incoming Webhook 触发端点；外部产品/脚本向 Incoming Webhook 推入任务事件 | `kc` 验签/鉴权后将入站事件写入目标员工 Mailbox 并唤醒 Actor；员工产出回复或停在 `wait.human_review` 时，外部端点收到带 HMAC 签名与幂等 `event_id` 的 Outgoing 回调，外部产品再经 Incoming Webhook 或 HTTP API 回传人工决定即可无缝续跑 |
| 异常与休眠恢复 | 外部 Webhook 端点返回 `500` 或超时；重启 `kc` 进程后查询私聊历史 | Webhook 按退避策略重试并记录失败原因，不阻塞员工主流程；进程重启后历史图文消息与员工上下文完整保留，再次发消息可继续衔接 |
| 负向边界 | 向不存在的 `employee_id` 发消息，或使用无效签名/未授权来源调用外部管理接口 | 返回明确 4xx 错误与非零 CLI 退出码，不创建孤儿频道或脏记录 |

#### 我默默定了这些

- **Virtual Actor 落盘即常驻**：使用 SQLite 持久化员工 Profile、Mailbox 队列、Channel/Message 历史与 `actor_state`，不强制每个员工常驻独立 OS 进程，避免内存与 Token 空转。
- **第一方前端零特权**：`frontend-public/` 新增的「数字员工」页面只调用公开的 `/api/v1/employees/*`、`/api/v1/channels/*` HTTP/SSE 接口，验证 ADE 契约对外部产品同样完备。
- **两层记忆复用现有机制**：员工的日常/岗位经验直接写入其专属 `loop_memory` 命名空间（免逐次审批自动生效）；全仓正式 Skill 仍走原有高门槛流程，不静默覆盖。
- **频道模型向前兼容群组**：单员工私聊底层使用 `Channel(kind="dm", members=[...])`，字段与事件格式原生兼容切面 2 的 `project_group` 与 `task_group`，后续无需推翻表结构。

#### 读作范围之外

- 多员工常驻项目群、员工自主拉临时内部小群讨论、老板透明旁观与群完结归档（已单列至切面 2 PRD：[P2-FEAT-20261209-114100-digital-employee-group-collaboration.md](P2-FEAT-20261209-114100-digital-employee-group-collaboration.md)）。
- 飞书/企微/Slack 等特定 IM 平台的官方 Bot 适配插件（首期提供通用 Webhook 推送 + HTTP 回调契约，任何外部产品或薄适配器均可直接对接）。
- 面向公网多租户 SaaS 的账号计费体系（首期沿用现有本地 loopback / API Token 鉴权边界）。

> 请确认以上解读与行为样例是否符合预期（可直接修改文字后勾选）：
> - [x] 我已确认 §1 解读、行为样例与范围边界

---

## 2. Human Decisions

### 决策 1：双向 Webhook（入站触发 + 出站推送）的投递与鉴权契约

- [x] **（推荐）统一 HMAC-SHA256 签名 + 幂等键**：
  - **Incoming（外部 → `kc`）**：为员工/频道提供受控入站端点 `POST /api/v1/webhooks/inbound/{hook_id}`，校验 `X-Keda-Signature-256`（或 Bearer Token）与 `X-Keda-Event-Id` 去重后直接写入员工 Mailbox 唤醒 Actor。
  - **Outgoing（`kc` → 外部）**：标准 HTTP POST JSON + `X-Keda-Signature-256`（HMAC-SHA256）+ `X-Keda-Event-Id` 幂等键 + 指数退避重试（默认最多 3 次）。
- [ ] 仅做无签名本地 HTTP POST（无重试、无入站去重），把验签与可靠性留给调用方。

*验收*：外部模拟端通过 Incoming Webhook 推入事件成功唤醒员工（重复 `event_id` 自动幂等忽略），并收到带合法 HMAC 签名的 Outgoing 消息与审片事件，模拟 500 时可见退避重试记录且不阻塞员工执行。

### 决策 2：员工对话中如何区分「普通闲聊/问答」与「启动工作流/驱动返工」

- [x] **（推荐）Actor 统一决策 + 显式指令兜底**：员工处于 `wait.human_review` 等待态时，人的回复默认路由给当前等待的工作流节点（通过 LLM 轻量意图判定 `approved` / `rework`，也支持显式 `/approve`、`/rework` 前缀零歧义直达）；空闲态收到消息时，由 Actor 根据配置决定直接回复或启动绑定的 `#555` 工作流。
- [ ] 所有回复必须带显式命令前缀（如 `/run`、`/approve`、`/rework`），不做自然语言路由。

*验收*：在私聊中用自然语言回复修改意见可触发工作流返工，同时 `/approve` 显式指令可零歧义直接放行。

---

## 3. Executor + Automated Gates

以下事项由执行器按仓库规范自动完成并通过自动化验证，无需人工逐项确认：

- 遵守后端四层依赖方向（`api/ -> core/ -> engines/ -> infrastructure/`），SQLite 持久化表与列注释满足架构守卫检查。
- 复用 `#555` 的 `WorkflowRun` / `wait.human_review` 与 `kc handoff` 能力，不重复造工作流引擎。
- 同步更新随包 `kedacode-operator` skill 与 `docs/`、`mkdocs.yml`。
- `frontend-public/` 遵循 `docs/ai-standards/frontend-design.md`（暗色模式、间距、字号、时间本地时区展示）并通过 `pnpm typecheck` / `pnpm lint` / `pnpm build`。
- 运行 `just test` 与 `just lint` 通过。

---

# Part B · 构建层 (Build Layer)

## 7. Technical Plan & Validation

### 7.1 Repository Context & Frontend Impact

- **Existing Path**：
  - 工作流编排与无 Issue 运行（`#555`）：`src/backend/core/use_cases/workflow_execution.py`、`src/backend/api/routes/agent_runner_workflows.py`
  - 中途改派：`src/backend/core/use_cases/agent_runner_handoff.py`
  - 分层记忆：`src/backend/core/use_cases/loop_memory.py`
  - Console 前端：`frontend-public/`（Next.js 16 + React 19 + TypeScript + pnpm；运行 `pnpm dev` / `pnpm build`，检查 `pnpm typecheck` / `pnpm lint`）
- **Reuse Candidates**：
  - 直接复用 `WorkflowExecutionService` 启动/查询/响应工作流，不新建第二套任务执行状态机。
  - 直接复用 `LoopMemory` 机制，为每个 `employee_id` 分配隔离的 `memory_scope = f"employee:{employee_id}"`。
  - 直接复用 `frontend-public/lib/api/client.ts` 与现有 `frontend-public/app/(app)/` 导航壳层。
- **Architecture Constraints**：
  - 严格遵守 `api/ -> core/ -> engines/ -> infrastructure/`；Webhook HTTP 投递必须封装在 `src/backend/infrastructure/`，不得在 `core/` 中直接发网络请求。
  - 机器输出（API JSON / CLI JSON / Webhook Payload）时间戳保持 UTC 带偏移；Console 前端按浏览器本地时区渲染（见 `docs/ai-standards/time-display.md`）。
- **Frontend Impact**：**Full-stack**
  - 涉及 `frontend-public/`：新增 `frontend-public/lib/api/employees.ts`、`frontend-public/app/(app)/employees/page.tsx` 及对话流/产物预览组件，严格调用公开 HTTP/SSE API。
- **Existing PRD Relationship**：强依赖 `tasks/pending/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md`（`#555`）；为下游 `tasks/pending/P2-FEAT-20261209-114100-digital-employee-group-collaboration.md` 提供 `EmployeeProfile`、`VirtualActor` 与 `Channel` 原语。
- **Potential Redundancy Risks**：禁止在 `EmployeeActor` 内重实现工作流调度器；禁止为 Console 编写私有 BFF 接口绕过对外 ADE API。

### 7.2 Change Impact Tree

- `src/backend/core/shared/models/digital_employee.py`（新增）
  - 定义 `EmployeeProfile`、`Channel`（含 `kind: dm | project_group | task_group`、`members`）、`ChannelMessage`（含文本、结构化事件类型、本地产物附件列表 `attachments`）、`ActorMailboxItem`、`WebhookSubscription`。
- `src/backend/infrastructure/persistence/console_store_employees.py`（新增）
  - SQLite 持久化表：`digital_employees`、`employee_channels`、`channel_messages`、`actor_mailbox`、`webhook_subscriptions`、`webhook_deliveries`（含完整表/列注释与幂等建表）。
- `src/backend/infrastructure/webhook_dispatcher.py`（新增）
  - 异步 HTTP POST 投递、HMAC-SHA256 签名（`X-Keda-Signature-256`）、`X-Keda-Event-Id` 幂等键、指数退避重试与投递日志落盘。
- `src/backend/core/use_cases/digital_employee_actor.py`（新增）
  - Virtual Actor 调度器：按 `employee_id` 串行消费 Mailbox（逻辑常驻、无消息休眠）、加载员工记忆与最近对话窗口、桥接 `#555` `WorkflowExecutionService`（发起运行、监听 `wait.human_review` 写入图文汇报消息、路由人工回复到 `respond` / `kc handoff`）、发布频道事件到 SSE 与 Webhook。
- `src/backend/api/routes/agent_runner_employees.py`（新增）
  - 公开 ADE HTTP/SSE 路由：
    - `POST/GET/PATCH/DELETE /api/v1/employees`
    - `GET /api/v1/channels`、`GET/POST /api/v1/channels/{channel_id}/messages`、`GET /api/v1/channels/{channel_id}/events`（SSE）
    - `GET /api/v1/channels/{channel_id}/artifacts/{attachment_id}`（受控产物读取/预览）
    - `POST/GET/DELETE /api/v1/webhooks` 与 `GET /api/v1/webhooks/{id}/deliveries`（Outgoing 订阅管理）
    - `POST/GET/DELETE /api/v1/webhooks/inbound` 与 `POST /api/v1/webhooks/inbound/{hook_id}`（Incoming 入站事件触发员工 Mailbox，支持验签与 `X-Keda-Event-Id` 幂等去重）
- `src/backend/api/cli_typer_employee.py`（新增，并注册到 `kc` CLI）
  - `kc employee create|list|show|send|history|webhook add|list|remove`（支持 `--json` 机器输出）。
- `frontend-public/lib/api/employees.ts` & `frontend-public/app/(app)/employees/page.tsx`（新增）
  - Console「数字员工」导航入口、员工列表与状态徽章（休眠/执行中/待确认）、私聊异步图文消息流（含图片/产物预览、审批快捷按钮与自由插话输入框）。
- `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md` & `docs/`
  - 同步 `kc employee` CLI 契约、ADE HTTP/Webhook 接入文档与 `mkdocs.yml`。

### 7.6 Realistic Validation Plan

| ID | Risk Tier | Reviewer | 验证目标（对应 §1 行为样例） | 真实入口与命令 / 观察点 | Mock / 外部边界与 Presentation |
|---|---|---|---|---|---|
| `rv-1` | `R2` | `human` | 创建数字员工、在 Console 私聊派发任务并托管 `#555` 工作流，收到图文产物汇报后通过私聊回复驱动返工并最终放行完成 | 启动真实后端与 `frontend-public` Console，通过 `kc employee create` 建员工；在 Console `/employees` 页面发送任务，观察图文产物卡片渲染、回复修改意见触发返工、再放行完成；重启后端后刷新页面验证历史持久化 | 工作流内 `agent.lifecycle` 可用受控本地 stub 替代付费 LLM，`tool.command` 生成真实本地图片/文件；Presentation：生产组合/真实用户流 Console 截图 + 刷新后持久化截图 |
| `rv-2` | `R3` | `verifier` | 外部数字员工产品双向兼容验证：注册本地真实 HTTP Webhook 接收端，发送任务与审片事件，验签 HMAC-SHA256 与 `X-Keda-Event-Id`，外部接收端通过公开 HTTP API 提交回复驱动工作流完成；同时模拟 500 验证重试不阻塞主流程 | 真实后端 + 本地临时 HTTP Server（模拟外部数字员工产品）端到端闭环测试 | 无外部公网依赖；verifier 核对签名校验、重试记录、新进程状态一致性 |
| `rv-3` | `R2` | `verifier` | Virtual Actor 休眠与并发安全：无消息时零执行/零 Token，连续多条消息按员工 Mailbox 串行处理不乱序，负向 4xx 与非零退出码拦截 | 真实 CLI + HTTP API 集成测试与 `just test` | 无外部依赖；verifier 核对执行日志、退出码与数据库状态 |

---

## 8. Delivery Dependencies
- Depends on tasks/issues: #555
- Gate type: hard
- Sequence: stack

- **Hard Dependency**：[P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md](P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md)（`#555`）——需等待其合并至 `main` 后再基于其 `WorkflowRun`（无 Issue）与 `wait.human_review` 契约实施本 PRD。

---

## 9. Acceptance Evidence Package

### 9.1 Human Review Surface

*(交付时由执行器填入真实 Console `/employees` 页面截图、图文产物汇报与插话返工录屏/截图，以及本地审阅入口)*

### Human-Confirmed

人审待确认事项见文末唯一事实源 `## Acceptance Checklist`。

### Executor-Owned

执行侧验证状态见文末唯一事实源 `## Acceptance Checklist`。

## Acceptance Checklist

### Human-Confirmed

- [ ] 确认在 Console「数字员工」页面中创建员工、私聊派发任务、查看图文产物汇报并插话返工/放行的交互符合预期（§9.2 Human-Confirmed 第 1 项；rv-1）
- [ ] 确认 ADE 对外契约（HTTP / SSE / CLI / Webhook）清晰可用，能支撑外部数字员工产品接入（§9.2 Human-Confirmed 第 2 项；rv-2）

### Executor-Owned

- [ ] rv-1：Console 真实用户流（创建员工 → 私聊派活 → 图文汇报 → 插话返工 → 放行 → 重启持久化）通过；证据 `tasks/evidence/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp/rv-1-console-flow.png` 与 `.txt`
- [ ] rv-2：Incoming/Outgoing Webhook HMAC、幂等、重试隔离和外部 HTTP 回调闭环通过；证据 `tasks/evidence/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp/rv-2-webhook-closure.txt`
- [ ] rv-3：Virtual Actor Mailbox 串行/休眠、负向 HTTP 4xx 与 CLI 非零退出码通过；证据 `tasks/evidence/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp/rv-3-actor-boundaries.txt`
- [x] `just test all` 与 `just lint --full` 通过；证据：evidence report 记录 `just test all` 6187 passed / 3 skipped 与 `just lint --full` 通过，测试标记绑定最终实现树 `e130b74aed3361bcf02c99b0714ddc6cef541abe`
- [ ] `frontend-public` `pnpm typecheck && pnpm lint && pnpm build` 通过，且 packaged skill 与 `docs/`、`mkdocs.yml` 已同步；证据待功能实现后补充
- [~] 独立 verifier 对 R2/R3 oracle、负控与证据链复核 PASS — runner-owned gate: runner 独立 verifier
- [~] PR 发布、PR evidence surface 与归档门禁 — runner-owned gate: runner 发布/归档流程

---

## 10. Functional Requirements

- **FR-1（独立数字员工管理）**：支持创建、查询、更新、停用 `EmployeeProfile`，包含 `employee_id`、名称、岗位人设、默认 `workflow_id`、模型/工具权限 preset 与独立 `loop_memory` 命名空间。
- **FR-2（Virtual Actor 运行模型）**：基于持久化 Mailbox 实现逻辑常驻、按需唤醒与单员工串行消费，无任务时休眠零 Token 消耗。
- **FR-3（统一频道与图文消息流）**：持久化 `Channel` 与 `ChannelMessage`，支持文本、状态事件与本地产物附件引用，模型字段原生兼容后续群组扩展。
- **FR-4（工作流桥接与人工插话）**：员工 Actor 可发起并托管 `#555` `WorkflowRun`，将里程碑与 `wait.human_review` 投影为频道图文消息，并支持人在频道内回复驱动放行、返工或 `kc handoff`。
- **FR-5（ADE 对外契约与双向 Webhook）**：提供 HTTP REST + SSE、`kc employee` JSON CLI，以及双向 Webhook——Incoming 入站端点（验签/Token 鉴权、幂等去重、直接入队唤醒员工 Actor）与 Outgoing 出站推送（HMAC-SHA256 签名、幂等键、指数退避重试）。
- **FR-6（Console 第一方参考客户端）**：在 `frontend-public/` 新增「数字员工」对话视图，严格复用 FR-5 公开 API，无私有后门。

---

## 11. Non-Goals

- 多员工常驻项目群、员工自主拉内部临时小群与老板旁观（见切面 2 PRD）。
- 特定第三方 IM（飞书/企微/Slack）的内置原生 Bot 插件。
- 公网多租户鉴权与计费系统。

---

## 12. Risks & Mitigations

- **Webhook 目标不可达拖垮主执行流**：通过独立异步投递队列 + 超时上限 + 指数退避重试，确保 Webhook 失败只写投递日志，不阻塞 Actor 与工作流推进。
- **本地产物附件越权读取风险**：附件下载/预览端点严格校验 `attachment_id` 归属该频道且路径位于允许的工作区/产物目录内，拒绝路径穿越。
- **自然语言路由误判 `approved` / `rework`**：提供显式 `/approve`、`/rework` 指令兜底，且高风险节点可配置仅接受显式确认。

---

## 13. Decision Log & Change Log

- **2026-12-09**：按用户确认的产品形态（ADE 双向兼容定位、Console 第一方参考客户端、Virtual Actor 按需唤醒、HTTP/CLI/Webhook 推送、切面 1 先行）创建 PRD 初稿，待用户在 Part A §1 与 §2 确认。
- **2026-12-09**：按用户确认将 Webhook 扩展为双向契约（补齐 Incoming Webhook 入站事件触发员工 Mailbox + 幂等去重，与 Outgoing 推送形成完整闭环）。

### Final Reconciliation

- Part A / behavior: 保留已确认的原始行为、双向 Webhook 选择与自然语言路由选择；未改弱任何用户可见、安全或范围要求。
- Existing contracts: 当前代码存在基础 `WorkflowExecutionService`，但没有本 PRD 所依赖的 `wait.human_review` 响应契约；`#555` 上游 PRD 仍位于 `tasks/pending/`。
- Acceptance state: rv-1..rv-3 与前端构建/文档同步门禁仍为 `[ ]`，不代表 Issue #561 功能已实现或验证通过；`just test all` 与 `just lint --full` 已有当前实现树证据并勾选；Human-Confirmed 两项仍由人决定；verifier/发布项为 `[~]` runner-owned gates。
- Validation blocker: #555 尚未落地，且当前 worktree 无 Employee/Channel/Actor/API/CLI/Console 实现，无法执行 PRD 的真实入口验证。此前全量测试故障已通过修正零秒阈值的测试夹具解决。
- Validation follow-up: #555 合并后，在本 PRD worktree 实现剩余范围、运行 §7.6 rv-1..rv-3、Console 前端 typecheck/lint/build 与文档同步门禁，并补齐 `tasks/evidence/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp/` 证据，再由 runner 复核归档资格。

## Change Log

### 修复机器验收清单并记录前置阻塞
- Type: doc / validation
- Before: PRD 缺少独立 `## Acceptance Checklist`，验收横幅将功能描述为待 #555 后实施，未声明当前实现状态。
- After: 补入 Human-Confirmed 与 Executor-Owned 分组及 rv-1..rv-3 证据目标；标记 runner-owned verifier/发布项为 `[~]`；当前横幅为 `⏸️ 验证阻塞`，反映实现与验证仍未完成。
- Reason: Issue #561 recovery 的交付检查因缺少 Acceptance Checklist 失败；当前 worktree 尚无员工实现，且 #555 PRD 仍在 pending，当前代码也未提供 `wait.human_review`。
- Impact: 只修复 PRD 交付契约，不声称功能实现或验证完成；实现仍须等 #555 契约可用后进行。
- Review: 已与 PRD skill Machine Contract v6 的分组、checkbox、Change Log 格式核对；待后续实现和验证复核。

### Recovery 验证阻塞记录
- Type: validation / dependency
- Before: 缺少 Acceptance Checklist，且实现仍未开始。
- After: 保持 rv-1..rv-3 与交付门禁为未完成；显式记录 #555 尚未合并且本 worktree 缺少工作流等待/响应契约。
- Reason: 未满足 §8 hard dependency，不能安全实现或执行真实入口 oracle。
- Impact: 功能实现及验证仍是 executor-owned 工作，不得归档或宣称完成。
- Review: 阻塞由当前仓库状态核实；依赖合并后恢复实现与证据采集。

### 记录全量测试中的进程监督用例失败
- Type: validation / evidence
- Before: 全量测试门禁尚未运行。
- After: 记录 `just test all` 在 `tests/test_agent_runner_stall_supervision.py::test_a_second_diagnosis_chance_after_a_failed_one` 失败；单项复跑 1 passed，整个相关模块 67 passed。
- Reason: recovery 收到全量测试失败输出，必须先诊断并保留未解决门禁，不得把临近测试通过当作全量通过。
- Impact: 全量测试项仍保持 `[ ]`；目前失败仅在高负载全量运行出现（失败现场报告 load average 12.735/39.256/51.207，记录 9 个 kc daemon），需在资源较空闲时重跑全量；若复现则继续修复根因。
- Review: 当前 Issue #561 改动仅限 PRD/证据文档；失败测试源文件无本次 diff。定向单测与同模块通过不证明全量门禁通过。

### 修复 stall-supervision 测试的零秒启动竞态
- Type: test / validation
- Before: 测试夹具将 `stalled_after_seconds` 设为不受生产配置支持的 0 秒；监督线程可能在 writer 子进程创建 marker 前就判定停滞并终止进程，导致全量运行随机出现 marker 超时。
- After: 测试夹具采用生产允许的最小 1 秒窗口；依赖达到诊断窗口的测试延长 writer 运行时间，保留原有诊断、交班和取消断言。
- Reason: Recovery 3 再次复现同一 marker 超时，并在 stall-supervision 模块中观察到 3 个相关失败；移除零秒的启动竞态后，定向 8 项、整个模块 67 项和全量套件均通过。
- Impact: 仅稳定自动化测试时序，不修改生产监督器行为、Issue #561 产品范围或验收标准。
- Review: `just test all` 最终通过，6187 passed / 3 skipped；完整日志摘要及失败历史见同目录 evidence report。

### 按最终证据拆分并更新自动门禁清单
- Type: acceptance / evidence
- Before: `just test`、lint、前端 typecheck/lint/build 与 packaged skill/docs 同步合并在一个未勾选项中，无法区分已验证与待实现部分。
- After: 将 Python 全量测试和 lint 独立为已验证项并勾选；前端构建与文档同步保留为单独未完成项。
- Reason: Recovery 3 最终 `just test all` 与 `just lint --full` 已通过，需让清单准确反映证据，同时不把尚未交付的前端与产品行为标成完成。
- Impact: Acceptance Checklist 现有要求未删除或放宽；仅分拆门禁并记录已实际执行的结果。
- Review: evidence report 记录 6187 passed / 3 skipped、lint 通过和 tree SHA；清单计数与阻塞横幅重新核对。
