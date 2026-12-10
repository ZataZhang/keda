# PRD: 数字员工群组协作、自主小群决策与老板透明旁观

- GitHub Issue: https://github.com/ZataZhang/keda/issues/562

> ⏸️ **Hold（暂缓）**：2026-12-10 移入 `tasks/hold/`。原因：人工决定先打磨底座，且本 PRD 的系统范式、记忆安全与交互心智与 KedaCode 的核心定位相冲 —— (1) 用人类 IM 群聊模拟 Agent 协同是拟人化陷阱，`project_group` / `task_group` 以非结构化聊天替代结构化任务派发，不如主 Agent 以 Tool / Sub-agent 形式调用另一名员工（明确输入、结构化结果）；(2) FR-4 把多 Agent 群聊中相互附和形成的伪共识免审批写入 `LoopMemory`，会形成「伪共识 → 污染长期记忆 → 腐蚀后续单聊」的负向飞轮；(3) FR-3「老板旁观 + 空降」把人从人工传话筒变成盯多个后台小群的微管理监工，破坏「任务丢进队列、安心等结果」的低打扰心智；(4) 在 KedaCode 内自建半套 IM 平台状态机会挤占 Agent 核心执行力，重度 IM 交互宜经 Webhook 交给外部成熟产品；(5) PRD 推演自洽不等于真实使用中必要。**先行验证的轻量替代**：员工通过标准工具把子任务异步委派给另一名员工，只传任务单和交付物，不建多轮对话群。**解除条件**：轻量委派模式实际运行后确认「单次委派不够用，员工之间必须围绕模糊需求多轮来回」，届时先按实际使用经验修订本 PRD 的群聊边界与护栏，再 `git mv` 回 `tasks/pending/`。详见 Issue #562 的暂缓评论。

> 🚦 **交付前置**：依赖 [P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md](../archive/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md)（切面 1 MVP，需先落地 `EmployeeProfile`、`VirtualActor`、统一 `Channel` 与 Webhook 契约）。
> ⬜ **验收状态**：未开工（Hold，暂缓执行）。

Part A 供需求方审阅行为与选择。Part B 供执行器实施。§1 与 §2 的确认框属于用户，确认后即可进入实施。

## Feature Overview (功能一览)

本节投影自 §10 Functional Requirements。行为验收以 §1 样例和 §7.6 为准。

- **常驻项目群协作**（FR-1）支持创建包含多名数字员工与人的常驻项目群（`project_group`），支持 `@员工` 指定响应或由群协调规则路由任务，群内消息实时同步到各成员上下文。
- **员工按需自建临时任务小群**（FR-2）面对复杂跨角色任务时，数字员工可通过 ADE 工具/API 按需创建临时内部任务群（`task_group`）拉入相关同事自主分工与决策，避免污染常驻项目群上下文。
- **老板全局透明旁观与随时空降纠偏**（FR-3）所有由员工自建的内部小群对人默认全局可见；人可随时只读旁观讨论过程，并在任意时刻直接发消息空降纠偏，消息立即进入相关员工 Actor 的高优先级 Mailbox。
- **任务小群完结自动归档与记忆沉淀**（FR-4）临时任务小群在任务完成后自动归档为只读记录，并将本次协作结论与岗位经验自动沉淀至参与员工的 Loop Memory（日常/岗位记忆免审批生效），同时向父项目群回传最终汇总。
- **群组 ADE 契约与 Console 视图扩展**（FR-5）在切面 1 的 HTTP/SSE、CLI 与 Webhook 契约上扩展群组生命周期与 `@mention` 路由事件，并在 `frontend-public/` Console「数字员工」页面补齐群列表、旁观模式切换与空降插话交互。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

切面 1 解决了「单员工常驻私聊 + 托管工作流 + ADE 对外兼容」的最小闭环，但在真实多角色协作（如产品/研发/审查/剪辑配合）中仍存在两个瓶颈：

1. **缺少多员工群组协作与自主分工**：人需要分别私聊多个员工充当「人工传话筒」，员工之间无法基于老板给的目标自行拉小群讨论、拆分任务并做局部决策。
2. **上下文污染与黑盒焦虑**：所有任务堆在同一个群里会导致上下文迅速膨胀；而如果员工私下建群讨论却对人不可见，老板无法随时旁观或在跑偏时第一时间空降纠偏。

### Interpretation (解读回显)

#### 行为样例（验收标准直接转录自下表；改错任何一格即同步改验收口径）

| 场景 | 输入 / 操作 | 预期可观察结果 |
|---|---|---|
| 常驻项目群派活 | 在常驻项目群发送「@主策 @剪辑助手 本周发一条新品宣传片」 | 两位员工的 Virtual Actor 被唤醒，在项目群内确认分工；未被提及且不相关的员工保持休眠不消耗 Token |
| 员工自建临时小群自主决策 | 主策判断任务复杂，调用 `create_task_group` 拉剪辑助手建临时小群讨论分镜与素材方案 | 新建 `task_group` 并关联父项目群；两位员工在小群内完成多轮讨论并收敛方案（受最大轮次/预算护栏约束，不会无限互聊） |
| 老板透明旁观与空降纠偏 | 老板在 Console 或外部产品通过 Webhook/API 打开该内部小群，直接发消息「不要用科技感，改成生活纪实风」 | 老板消息以高优先级插入小群并唤醒成员；员工立刻调整方案并在小群内确认新方向 |
| 完结归档与记忆沉淀 | 临时任务小群内的任务完成并触发归档 | 小群转为 `archived` 只读状态；最终成果摘要自动回传至父项目群；本次协作经验自动沉淀到相关员工的 Loop Memory，下次新任务无需重复建同名群 |
| 外部数字员工产品兼容 | 外部平台订阅群组 Webhook 事件 | 外部平台实时收到 `group.created`、`group.message.created`、`group.archived` 事件，并可通过公开 HTTP API 代老板空降发言 |
| 负向边界（防无限互聊） | 两名员工在临时小群内持续来回发言达到轮次上限或预算上限 | 系统自动暂停小群自主讨论，在群内发出「已达讨论上限，等待人工指示」提示并推送 Webhook，不失控烧 Token |

#### 我默默定了这些

- **复用切面 1 统一 `Channel` 模型**：`project_group` 与 `task_group` 直接复用切面 1 的 `employee_channels` / `channel_messages` 表与 SSE/Webhook 管线，仅增加 `parent_channel_id`、`status (active|archived)` 与群护栏配置字段。
- **新任务不强制重复建群**：简单/日常任务直接在常驻 `project_group` 或私聊中完成；只有复杂多步协作才按需创建 `task_group`，完结即归档。
- **防死循环硬护栏**：每个 `task_group` 必须带 `max_autonomous_turns`（默认如 10 轮）与 `max_budget_usd` / 超时保护，达到上限自动挂起等待人工介入。
- **经验沉淀沿用两层记忆策略**：归档提取的日常/岗位经验写入各员工的 `loop_memory` 免审批生效；不自动修改全仓正式 Skill。

#### 读作范围之外

- 跨机器/跨组织的联邦群聊通信。
- 面向外部公网的多人权限 RBAC 系统（首期默认为单老板全局透明可见）。
- 全自动将群聊经验晋升为全仓正式 Skill（留待后续评测闭环验证后独立推进）。

> 请确认以上解读与行为样例是否符合预期（可直接修改文字后勾选）：
> - [x] 我已确认 §1 解读、行为样例与范围边界

---

## 2. Human Decisions

### 决策 1：常驻项目群中无 `@mention` 时的消息路由策略

- [x] **（推荐）支持指定 1 名「群协调者（Coordinator）」员工默认接单，其余员工仅在被 `@mention` 或被协调者点名时唤醒**。避免群里发一句话同时唤醒 5 个员工造成 Token 浪费和抢答混乱。
- [ ] 无 `@mention` 时广播唤醒群内所有员工，由各员工自行判断是否回复。

*验收*：在 3 人常驻项目群发送不带 `@` 的消息时，仅协调者员工被唤醒，其余成员保持休眠。

### 决策 2：员工自主拉临时小群的权限边界

- [x] **（推荐）允许员工默认按需自建 `task_group`（免事前审批），但受 `max_autonomous_turns` 轮次上限与老板全局透明旁观 + 随时空降/强制归档约束**。兼顾自主协作效率与成本/方向可控。
- [ ] 员工创建临时小群前必须先向老板申请批准。

*验收*：员工可自主创建 `task_group` 并在 Console「全部群组/旁观」列表中实时可见；达到轮次上限自动暂停并通知人工。

---

## 3. Executor + Automated Gates

以下事项由执行器按仓库规范自动完成并通过自动化验证，无需人工逐项确认：

- 严格遵守后端四层依赖方向与 SQLite 表/列注释守卫。
- 复用切面 1 的 Virtual Actor、Mailbox、SSE 与 Webhook 基础设施，不新建平行消息系统。
- 同步更新 `kedacode-operator` skill、`docs/` 与 `mkdocs.yml`。
- `frontend-public/` 通过 `pnpm typecheck`、`pnpm lint`、`pnpm build`；后端通过 `just test` 与 `just lint`。

---

# Part B · 构建层 (Build Layer)

## 7. Technical Plan & Validation

### 7.1 Repository Context & Frontend Impact

- **Existing Path**：承接切面 1（`P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md`）落地的 `digital_employee_actor.py`、`console_store_employees.py`、`agent_runner_employees.py`、`cli_typer_employee.py` 与 `frontend-public/app/(app)/employees/page.tsx`。
- **Reuse Candidates**：
  - 复用 `Channel` / `ChannelMessage` / `ActorMailboxItem` / `WebhookDispatcher`，仅扩展群组路由、自主讨论护栏与归档沉淀用例。
  - 复用 `LoopMemory` 后台提炼管线，在 `task_group` 归档时触发经验抽取并落入对应员工记忆空间。
- **Architecture Constraints**：
  - 群组轮次计数与护栏状态必须由 `core/` 持久化并在每次投递前强制检查，不能仅靠提示词软约束。
- **Frontend Impact**：**Full-stack**
  - 扩展 `frontend-public/app/(app)/employees/page.tsx` 及相关组件：新增常驻项目群列表、员工自建临时小群（带「旁观中」标识与归档状态）、`@mention` 提示与老板随时空降发言输入。
- **Existing PRD Relationship**：强依赖切面 1 PRD（`P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md`）。

### 7.2 Change Impact Tree

- `src/backend/core/shared/models/digital_employee.py`
  - 扩展 `Channel`：`parent_channel_id`、`coordinator_employee_id`、`status (active|paused|archived)`、`max_autonomous_turns`、`autonomous_turns_used`。
- `src/backend/infrastructure/persistence/console_store_employees.py`
  - 幂等扩展 `employee_channels` 表字段，支持按 `kind` / `status` / `parent_channel_id` 查询。
- `src/backend/core/use_cases/digital_employee_groups.py`（新增）
  - 群组创建（`project_group` / `task_group`）、`@mention` 与协调者路由、自主轮次护栏计数与挂起、老板空降消息高优先级入队与重置/恢复、小群完结归档（回传父群摘要 + 触发各成员 `loop_memory` 沉淀）。
- `src/backend/api/routes/agent_runner_employees.py` & `src/backend/api/cli_typer_employee.py`
  - 新增群组 CRUD、成员管理、归档/恢复 API 与 `kc employee group create|list|show|send|archive` CLI；Webhook 新增 `group.created`、`group.paused`、`group.archived` 事件。
- `frontend-public/lib/api/employees.ts` & `frontend-public/app/(app)/employees/page.tsx`
  - 侧边栏区分「私聊 / 项目群 / 员工临时小群（含已归档）」；支持点击任意内部小群透明旁观并直接空降发消息。
- `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md` & `docs/`
  - 同步群组 CLI、Webhook 事件与使用指南。

### 7.6 Realistic Validation Plan

| ID | Risk Tier | Reviewer | 验证目标（对应 §1 行为样例） | 真实入口与命令 / 观察点 | Mock / 外部边界与 Presentation |
|---|---|---|---|---|---|
| `rv-1` | `R3` | `human` | 在 Console 常驻项目群派活 → 员工自建 `task_group` 自主讨论 → 老板旁观并空降发消息纠偏 → 小群完结自动归档并将摘要回传父项目群 | 真实后端 + `frontend-public` Console 端到端操作；验证 Console 可实时看到内部小群、空降发言生效、归档后变为只读且父群收到汇总 | 员工推理可用受控本地 stub；Presentation：Console 项目群 + 内部小群旁观/空降 + 归档回传真实截图 |
| `rv-2` | `R2` | `verifier` | 自主轮次上限护栏与记忆沉淀：模拟员工持续互聊达到 `max_autonomous_turns` 自动暂停并推 `group.paused` Webhook；归档后验证相关员工 `loop_memory` 写入新记录 | 真实 API + 本地 Webhook 接收端 + SQLite 状态校验 | 无外部网络依赖；verifier 核对护栏暂停、Webhook 负载与记忆落盘 |
| `rv-3` | `R1` | `verifier` | 项目群路由隔离：无 `@` 消息仅唤醒协调者，不唤醒其余成员；已归档小群拒绝新写入 | 集成测试 + `just test` | 无外部依赖 |

---

## 8. Delivery Dependencies
- Depends on tasks/issues: #561
- Gate type: hard
- Sequence: stack

- **Hard Dependency**：[P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md](../archive/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md)

---

## 9. Acceptance Evidence Package

### 9.1 Human Review Surface

*(交付时由执行器填入真实 Console 群组协作、员工内部小群透明旁观、老板空降纠偏与归档回传的截图及本地审阅入口)*

### Human-Confirmed

- [ ] 确认常驻项目群、员工自建临时小群、老板透明旁观与空降纠偏、完结归档回传的整体体验符合预期（`rv-1`）

### Executor-Owned

- [ ] `rv-1`：Console 群组协作全链路（派活 → 自主建群 → 旁观空降 → 归档回传）验证通过
- [ ] `rv-2`：自主讨论轮次护栏、Webhook 群事件与归档记忆沉淀验证通过
- [ ] `rv-3`：协调者路由隔离与归档只读保护验证通过
- [ ] `just test`、`just lint`、`frontend-public` 构建与类型检查全部通过，且 `kedacode-operator` skill 与 `docs/` 已同步

---

## 10. Functional Requirements

- **FR-1（常驻项目群）**：支持创建多员工常驻项目群，支持 `@mention` 路由与默认协调者接单。
- **FR-2（员工自主临时小群）**：支持员工按需创建关联父群的 `task_group` 并拉入相关成员自主分工，内置 `max_autonomous_turns` 防无限互聊护栏。
- **FR-3（老板透明旁观与空降纠偏）**：所有内部小群对人全局可见，支持随时只读旁观及高优先级空降发言纠偏。
- **FR-4（完结归档与记忆沉淀）**：支持小群完结自动归档为只读、向父群回传结论摘要，并将协作经验自动沉淀到参与员工的 Loop Memory。
- **FR-5（ADE 群组契约与 Console 视图）**：扩展 HTTP/SSE、CLI 与 Webhook 群组事件，并在 `frontend-public/` 完整呈现。

---

## 11. Non-Goals

- 跨机器/跨组织联邦群聊。
- 复杂多角色 RBAC 权限体系。
- 自动将群聊经验晋升为全仓正式 Skill。

---

## 12. Risks & Mitigations

- **多员工互聊死循环烧 Token**：在 `core/` 强制执行 `max_autonomous_turns` 硬上限与预算上限，触顶自动暂停并通知人工，绝不依赖提示词软约束。
- **归档记忆噪声污染**：归档提炼仅写入员工个人/岗位 Loop Memory 命名空间（可按版本回滚），不触碰全仓正式 Skill。

---

## 13. Decision Log & Change Log

- **2026-12-09**：按用户要求同步创建切面 2（群组协作）PRD 初稿，明确依赖切面 1 MVP，待用户在 Part A §1 与 §2 确认。
- **2026-12-10（Type: doc）**：移入 `tasks/hold/`，暂缓执行；先验证轻量委派模式（只传任务单与交付物，不建多轮对话群），确认不够用后再修订本 PRD 并移回排期。
