# PRD: 值守看板展示阻塞原因并预览恢复操作

- GitHub Issue: https://github.com/ZataZhang/keda/issues/785

> ⛔ **交付前置**：等待 P0-FEAT-20261226-235503-issue-recovery-plan 合入主线，提前实施会让恢复条件与执行入口分叉。以 §8 Delivery Dependencies 为准。

> ⏸️ **验收状态**：验证阻塞。以 §9 Acceptance Checklist 为准。

> Part A 供维护者确认行为与边界，Part B 供实现者和独立验证者使用。

## Feature Overview (功能一览)

**现在**　同一行同时出现“阻塞”和“上次成功”，维护者难以判断是否还在执行。

**改动**　看板分开显示当前状态、有效进度和上次结果，逐项解释下一步，并在确认后只处理预览中选定的安全项。

**范围**　复用现有值守看板、详情抽屉与仓库权限。新入口不改变其他页面的执行权限。

- **读懂当前状态**（FR-1）列表显示卡点、责任方和下一步。
- **预览单项**（FR-2）查看保留、重做、费用及写入影响。
- **安全批量**（FR-3）只处理当前仓库明确选中的可接续项。
- **回读真实进度**（FR-4）区分请求已受理、正在执行与最终交付。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

任务列表已有阶段、结果和状态列，但失败摘要可能只展示执行器输出片段。一个成功的实现阶段可以同时对应一条耗尽返工次数的监督任务。

### Interpretation (解读回显)

下表逐行对应 §7.6 的验收场景。修改任一输入或结果时，同步修改相应的验证预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 同仓选中两条可接续任务，另有一条需核对，确认前其中一条被接管 | 只受理仍安全的一条，另一条显示已被接管，待核对项未派发，三条都可查原因。 |
| 🤖 自动验证 | 实现曾成功但监督返工已用完，打开任务详情 | 列表写明当前阻塞和监督已用完两次，详情保留成功所属版本，并给出需要人工决定的具体问题。 |
| 🤖 自动验证 | 单项检查已受理，旧刷新响应迟到，随后检查再次失败 | 页面先显示已受理，旧响应不覆盖新进度，最后展示新的检查失败，没有显示交付成功。 |

**我默默定了这些**

- 按当前筛选中同仓的可见异常项预览。跨仓时先选仓库，翻页不自动扩选。
- 任务标题直达处置建议，行内其他区域查看详情。时间按浏览器本地时区。

**我理解为不做**

- 不自动合并、代签通过或覆盖本地工作。
- 不改变需求基线和现有授权。

即使历史结果为成功，只要当前阻塞仍在，列表必须直接显示阻塞原因。若请求只被接受，页面不应报交付完成。

**实现前确认：** 可以先修正文案再选择。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

先看哪几项需要自己判断，再决定是否继续。点开详情可以看到为什么某项不能一起恢复。

### Measurable Objectives

三项混合样本只启动一个动作。两种视口均可读到原因、返回原位置。旧响应覆盖和误报完成均为零。

## 2. Human Review Map (介入与风险地图)

### 一次确认能影响哪些任务？

批量操作能节省逐项查看的时间，但筛选变化和他人接管都可能让预览过期。

**请确认：** 是否只允许处理当前仓库预览中明确选中的安全项，逐项跳过状态已变化的任务？

**实现前选择：** 请勾选认可的方案，或直接修改建议。

- [ ] 限定同仓、明确选择、逐项复查，结果逐项呈现（推荐）

**验收：** 结果区显示受理一项、已被接管一项、待核对一项，列表没有把受理写成完成。

### 自动门禁，不需要逐项人工审阅

覆盖状态与历史的区分、请求顺序、空态、键盘、响应式布局、拒绝和重复点击。

### 本次明确不涉及

不自动合并、代签通过或覆盖本地工作。不改变需求基线和现有授权。

## 3. Usage And Impact After Implementation

值守者打开现有看板，按责任方筛选，点任务查看证据和恢复影响。维护者先选仓库再确认安全项。只读审阅者可以查看原因但不能执行。脚本调用方继续使用原有查询。

### Impact On Existing Behavior

保留表格、分栏、来源筛选、已有链接与旧操作语义。旧服务没有诊断能力时显示“当前版本不支持预览”，不回退成直接重跑。

## 4. Requirement Shape

- Actor: 值守者、仓库维护者、只读审阅者和接口调用方。
- Trigger: 查看异常列表，发起单项或批量恢复。
- Expected behavior: 看板分开显示当前状态、有效进度和上次结果，逐项解释下一步，并在确认后只处理预览中选定的安全项。
- Scope boundary: 复用现有值守看板、详情抽屉与仓库权限。新入口不改变其他页面的执行权限。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线 `911c604f`。以下为已有路径，§7 中标注新增的内容均为目标契约。

Existing Path / Reuse Candidates — `runtime_dashboard.py` 汇总当前状态，`runtime_task_observation.py` 汇集阻塞来源。`runtime-task-detail.tsx` 已有接续和换执行器动作，`console.ts` 封装按 Issue 操作。复用同一 Sheet、刷新机制和权限检查。

- Architecture Constraints — API 只依赖 core，沿现有装配入口调用引擎和存储。仓库 ID 与 Issue 号共同定位，远端标识须经过映射。沿用现有工作流记录、认领、外部操作和配置存储，不新增业务表或平行验收账本。
- Frontend Impact — Full-stack。`frontend-public` 的 Next.js App Router 承载 `/app/dashboard`。`pnpm --dir frontend-public dev`，浏览器回归用 `pnpm --dir tests/playwright-e2e test`。独立 Vite 管理端 `frontend-admin`（`pnpm --dir frontend-admin dev`、`pnpm --dir frontend-admin test`）不承载此页面。
- Existing PRD Relationship — 先合入 issue-recovery-plan。沿用归档 unified-runtime-dashboard 的看板，协调 realtime-status-sync-and-active-etag-polling 的刷新，不要求先改轮询架构。
- Potential Redundancy Risks — 前端只展示服务端判断，不根据标签、错误文案或草稿推断执行权。

## 6. Recommendation

### Recommended Approach

沿用现有行与抽屉，减少反复翻日志和错误重试。限制请求数量，按批次测量列表加载开销，不引入独立监控页。

### Proposed Solution Summary (实现机制)

摘要沿用运行时快照，详情或批量预览时才查新事实。动作只提交选中的计划标识，逐项回读最新结果。

### Alternatives Considered

采用当前原因和历史分列。放弃用最新一次成功覆盖状态，因为执行结果无法代表后续监督状态。

采用冻结已选集合。放弃执行时重新搜索全部异常，因为后者会扩大授权范围。

## 7. Implementation Guide

本节是随实现更新的实施指南（living implementation guide）。以真实入口和验收结果为准。路径变化时更新锚点，改变已确认行为前重新确认并记入 Change Log。

### 7.1 Core Logic

1. 扩展 GET `/api/v1/agent-runner/console/runtime/tasks` 的可选恢复摘要。主状态遵循已有状态源，紧邻原因、责任方、下一动作或等待事件。历史结果标明所属阶段、提交与时间。区分等待资源、等待上游、待补验证、可安全接续、需核对、需决策。展示具体问题及缺失事实。无数据写“尚未核实”。摘要读取已有快照，不逐行查询远端。
2. 在 `/api/v1/agent-runner/console/repositories/{repo_id}` 下新增只读计算 POST `/recovery-preview`，传显式 issue_numbers，复用上游计划。单项沿用 POST `/issues/{issue_number}/actions`，新增白名单动作 apply_recovery_plan 和 plan_id。批量新增 POST `/recovery-apply`，只传所选 Issue 与 plan_id，服务端强制 safe-only。沿用本机写保护、权限、动作审计和脱敏。单项过期返回 409，混合结果逐项标记冲突。权限错误不给操作，网络中断先查回执，禁止盲重发。
3. 表格与分栏共用摘要。详情展示来源与新旧提交、保留和重做、工作树影响、执行器用量、远端写入和剩余额度。不安全项给理由或明确的单项确认，不自动跳转旧重试。单列可能更新的认领、续租记录，不能以“只做本地检查”省略这一影响。保留原本独立且获授权的人工入口。跨仓禁用批量，取消不写，改变筛选或仓库即丢弃选择并重做预览。
4. 受理后禁重复提交，按仓库、任务和刷新代次丢弃迟到响应，直到真实回读才显示运行或终态。逐项区分已受理、已接管、待核对、失败及未知，部分成功不重送。Sheet 支持 Escape、焦点归还、长文本换行。外链和复制保持独立点击。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/runtime_dashboard.py [修改] 【总结】补充可选摘要
├── src/backend/core/use_cases/console_actions.py [修改] 【总结】复用恢复计划并逐项复核
├── src/backend/api/routes/agent_runner_console_runtime.py [修改] 【总结】序列化最新摘要
├── src/backend/api/routes/agent_runner_console.py [修改] 【总结】预览和受限动作
├── frontend-public/app/(app)/app/dashboard/page.tsx [修改] 【总结】绑定仓库和刷新范围
├── frontend-public/components/dashboard/runtime-task-list.tsx [修改] 【总结】展示责任和原因，保留选择边界
├── frontend-public/components/dashboard/runtime-task-detail.tsx [修改] 【总结】展示影响及回执
├── frontend-public/lib/api/console.ts [修改] 【总结】发送原始计划标识
├── frontend-public/lib/api/types.ts [修改] 【总结】同步可选字段和逐项响应
├── tests/playwright-e2e/tests/dashboard-recovery.spec.ts [新增] 【总结】真实入口复现竞态
└── docs/guides/agent-runner.md [修改] 【总结】补充值守流程
```

### 7.3 Executor Drift Guard

文件清单是起点。先定位入口与隐藏调用方，核对旧路径及兼容测试。禁止仅修改一处展示或跳过已有校验。

```sh
rg -n 'RuntimeTaskList|RuntimeTaskDetail|recover_failed_publish|runtime/tasks|retry_failed' frontend-public src/backend
pnpm --dir frontend-public typecheck
just test
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
  A[当前异常] --> B[单项或同仓预览]
  B --> C{逐项复查}
  C -->|需核对或已接管| D[保留原因]
  C -->|选中且仍获准| E[受理]
  E --> F[回读真实进度]
  D --> F
```

### 7.5 Risk Classification Register

| Change point | Tier | Decisive dimension / override | Intervention | Oracle / gate |
|---|---|---|---|---|
| 批量确认范围 | R3 | 一次操作可触发多个执行 | 人工确认边界 + 独立复核 | rv-1 |
| 列表与抽屉 | R2 | 误读会诱发错误操作 | 自动验证 + 独立复核 | rv-2 |
| 并发刷新 | R2 | 旧结果会隐藏真实失败 | 自动验证 + 独立复核 | rv-3 |
| 文档、旧入口兼容 | R1 | 说明漂移会误导操作 | 执行者 | 对照帮助、测试和文档差异 |

### 7.6 Realistic Validation Plan

每例使用独立临时 HOME、注册为 demo 的受控仓库、本地 bare 远端、真实 Git 工作树和独立 SQLite。先用真实交付入口产生节点历史，按用例控制外部响应。禁止连日常数据库、生产 GitHub 或依赖私人现场。替身协议须对照仓库已有契约。外部实测仅限另行授权的沙箱，记录替身未覆盖的行为。

准备同仓两条本地可续任务、一条未知写入和另一仓同号任务。在隔离 Console 后端与生产页面跑 `pnpm --dir tests/playwright-e2e test tests/dashboard-recovery.spec.ts`（实施新增）。记录实际 method、URL、请求体、状态码和新会话响应。仅允许延迟真实响应，不伪造业务结果。

```yaml
- id: rv-1
  behavior: "同仓选中两条可接续任务，另有一条需核对，确认前其中一条被接管"
  expected: "只受理仍安全的一条，另一条显示已被接管，待核对项未派发，三条都可查原因。"
  reviewer: human
  presentation: "tasks/evidence/P0-FEAT-20261226-235503-console-recovery-actions/demo.mp4 与 tasks/evidence/P0-FEAT-20261226-235503-console-recovery-actions/rv-1.md。结果区显示受理一项、已被接管一项、待核对一项，列表没有把受理写成完成。"
  real_entry: "在真实 /app/dashboard 中选择 demo，点“预览恢复”，核对两条选择和一条排除项，通过另一客户端接管其中一条，再点击确认。"
  mock_boundary: "仅外部 gh 和模型响应可控。真实浏览器、路由、父布局、Sheet、代理、后端、Git、锁与 SQLite。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "浏览器实际预览返回的仓库、Issue、计划标识与选中集合"
  must_cross: "页面 → 代理 → 按仓库的预览与动作请求 → core 锁内复核 → 真实运行记录提交 → 新会话列表"
  forbidden_bypasses: "禁止注入组件状态、替换恢复响应、手拼计划标识、跳过代理或用原型代替验收。"
  fresh_state_probe: "新浏览器与新数据库会话分别核对受理计数、跳过原因及启动记录，检查异仓同号和筛选外任务零写入。"
  final_tree_evidence: "rv-1.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
  negative_control: "预览之后新加入一条符合条件的任务，并快速重复点击确认。"
  expected_fail: "若新增项被纳入、出现两次派发或接管项仍获派发则失败。"
- id: rv-2
  behavior: "实现曾成功但监督返工已用完，打开任务详情"
  expected: "列表写明当前阻塞和监督已用完两次，详情保留成功所属版本，并给出需要人工决定的具体问题。"
  reviewer: verifier
  real_entry: "从 /app/dashboard 在 1440×900 和 390×844 下分别用键盘打开任务、切换筛选并返回。"
  mock_boundary: "仅外部 gh 和模型响应可控。真实浏览器、路由、父布局、Sheet、代理、后端、Git、锁与 SQLite。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "生产任务列表响应中的状态、历史提交和实际监督用量"
  must_cross: "运行时汇总 → HTTP → 页面表格与真实 Sheet → 键盘关闭"
  forbidden_bypasses: "禁止注入组件状态、替换恢复响应、手拼计划标识、跳过代理或用原型代替验收。"
  fresh_state_probe: "重开页面对照同一任务的当前原因、历史提交、焦点归还和不可执行说明，检查长标题与无数据分支。"
  final_tree_evidence: "rv-2.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
- id: rv-3
  behavior: "单项检查已受理，旧刷新响应迟到，随后检查再次失败"
  expected: "页面先显示已受理，旧响应不覆盖新进度，最后展示新的检查失败，没有显示交付成功。"
  reviewer: verifier
  real_entry: "从 /app/dashboard 点击任务标题，确认单项预览，延迟旧列表响应至下一次刷新之后，等待检查失败。"
  mock_boundary: "仅外部 gh 和模型响应可控。真实浏览器、路由、父布局、Sheet、代理、后端、Git、锁与 SQLite。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "真实动作回执、请求时序和新执行失败事件"
  must_cross: "单项预览 → 动作 API → 工作流 → 最新任务汇总 → 刷新与详情"
  forbidden_bypasses: "禁止注入组件状态、替换恢复响应、手拼计划标识、跳过代理或用原型代替验收。"
  fresh_state_probe: "新上下文重开列表与详情核对最终失败节点、时间和回执。断言未发重复前缀 URL。"
  final_tree_evidence: "rv-3.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
```

失败先检查Console 版本、代理前缀、候选范围与响应代次。用例只在测试边界制造反例，禁止给产品加故障开关。保留首个失败及完整尝试次数。

### 7.7 Low-Fidelity Prototype

[值守看板交互原型](../../docs/prototypes/runner-watchboard/index.html) 使用示意任务。默认列表和混合结果为视觉目标，生产对照使用同一视口与状态。只验证交互表达，不证明实际执行权限。

### 7.8 Interactive Prototype Change Log

沿用原有看板外壳与 Hub 条目，新增恢复预览、接管冲突、结果回读和重置。旧筛选演示保留在原型说明中。

### 7.9 External Validation

No external validation required; repository evidence was sufficient.

## 8. Delivery Dependencies
- Depends on tasks/issues: #784
- Gate type: hard
- Sequence: via-main

- Notes: 可先准备场景。等待上游合入后，从更新的 main 建分支，按合入后的计划格式、权限及冲突语义复验再合并。另一消费端无需先合入。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（交付时单独录制，逐步加字幕。以下均使用真实产品入口，远端及模型采用可控替身，画面标注「mock，未验证」，无需真实账号。）

1. 打开混合异常列表，核对当前原因和上次结果。
2. 预览两条安全项和一条排除项，从另一会话接管其中一条。
3. 确认并重开看板，逐项核对受理、接管及待核对。

| 要看的结果 | 呈递物（实施时生成，仓库根目录执行） | 快速复核 |
|---|---|---|
| 只受理仍安全的一条，另一条显示已被接管，待核对项未派发，三条都可查原因。 | 本地 `open "tasks/evidence/P0-FEAT-20261226-235503-console-recovery-actions/demo.mp4"`，记录见 `tasks/evidence/P0-FEAT-20261226-235503-console-recovery-actions/rv-1.md` | 结果区显示受理一项、已被接管一项、待核对一项，列表没有把受理写成完成。 |

只交独立验证者核对的组为 列表与抽屉、并发刷新。详见 §9.2。交付时在此处和报告内并排内嵌同视口、主题与任务状态的目标原型和真实入口截图，标明层级和本地图片限制。

### 9.2 Acceptance Evidence Package

产物目录 `tasks/evidence/P0-FEAT-20261226-235503-console-recovery-actions/`。先呈递 rv-1 的前后对照、反例和录屏，再列 rv-2、rv-3 的独立回读，最后附兼容检查与文档差异。仅三项编号，辅助材料不另起编号。`P0-FEAT-20261226-235503-console-recovery-actions.evidence-report.md` 以「人审导航 / Human Review Navigation」开篇，镜像 §9.1 和可用的 PR、CI 链接。每份记录关联候选提交、最终 tree、用例和脱敏原始输出。

### Human-Confirmed

- [ ] 限定同仓、明确选择、逐项复查，结果逐项呈现。依据为 rv-1.md 中的前后对照和人工意见。
- [ ] 已审阅 §9.1 主演示和呈递物，确认与解读一致，记录验收人意见。

### Architecture Acceptance

- [ ] 核对 §7.2 差异及入口调用链，确认前端只展示服务端判断，不根据标签、错误文案或草稿推断执行权。

### Dependency Acceptance

- [ ] 记录基线提交和依赖核对结果，满足 §8 的顺序，未引入新服务或独立存储。

### Behavior Acceptance

- [ ] 只受理仍安全的一条，另一条显示已被接管，待核对项未派发，三条都可查原因。见 rv-1.md。
- [ ] 列表写明当前阻塞和监督已用完两次，详情保留成功所属版本，并给出需要人工决定的具体问题。见 rv-2.md。
- [ ] 页面先显示已受理，旧响应不覆盖新进度，最后展示新的检查失败，没有显示交付成功。见 rv-3.md。

### Frontend Acceptance

- [ ] 真实页面录屏、网络记录及桌面和窄屏对照图证明列表与抽屉一致，键盘可操作，冲突后刷新且未扩大选择范围。

### Documentation Acceptance

- [ ] 核对 §7.2 中的文档与实际入口差异，示例包含拒绝、无权限和恢复后的结果。

### Validation Acceptance

- [ ] 在最终干净提交执行 §7.6 全部真实入口，报告逐项记录关键值来源、跨越的边界、新进程回读和反例。附 `just test` 结果与独立 verifier 结论。相关变更或矛盾现场使原证据失效。

### Delivery Readiness

- [ ] 独立 PASS 后只勾有证据的执行项，完成 §13 对账。验证事故记为 REVIEW_INCIDENT / INCONCLUSIVE，限额内仍未解决时仅可阻塞归档，保留空框并填 Validation blocker 与 Validation follow-up。
- [ ] 有 PR 时在证据评论呈递 §9.1，完成消息原样包含 §9.1 与产物入口，不代签人工项。

## 10. Functional Requirements

- FR-1: 列表显示卡点、责任方和下一步。保留历史结果和对应版本，缺失、冲突、过期各有明确文案。
- FR-2: 查看保留、重做、费用及写入影响。不可执行时展示原因和可继续条件，不给无效的重试按钮。
- FR-3: 只处理当前仓库明确选中的可接续项。先预览再确认，逐项回读，过期行单独停止。
- FR-4: 区分请求已受理、正在执行与最终交付。保持筛选、键盘操作和窄屏可读，迟到的旧响应不能回退状态。

## 11. Non-Goals

- 不自动合并、代签通过或覆盖本地工作。
- 不改变需求基线和现有授权。

## 12. Risks And Follow-Ups

同步延迟可能让用户看到旧原因，标注观察时间并在操作前复核。批量发生网络中断时保留未确认项，禁止暗示执行成功。

## 13. Decision Log

| ID | 问题 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 呈现 | 当前原因和历史分列 | 用最新一次成功覆盖状态 | 执行结果无法代表后续监督状态 |
| D-02 | 批量 | 冻结已选集合 | 执行时重新搜索全部异常 | 后者会扩大授权范围 |

### Final Reconciliation

- Interpretation: 列表、单项与同仓批量确认复用已认证的本地取证步骤。未知写入只显示核对建议。
- Public behavior and contracts: 预览不派发。单项过期返回 409，批量逐项回执。保留原人工入口。
- Related PRD status: 依赖 #784 已合入 cded8591，后续使用 a8ee4169 的取证契约及回执。
- Requirements and risks: 持锁复核、跨站拒绝、过期和去重见 rv-1 至 rv-3。原始视频与 trace 仅本地可用。
- Reconciled differences: 安全确认仅复查本地证据，不推送、不发布、不调用模型。
- Validation blocker: 混合回执已贯通隔离 Console，第三项是缺记录。未知写入反例另测，历史与竞态用例的浏览器层仍使用模拟 API。
- Validation follow-up: 补验异仓同号、未知写入与新会话回执，贯通历史及竞态用例，再独立验收。保留未验证项。

## Change Log

### 新建需求

- Type: doc
- Before: 同一行同时出现“阻塞”和“上次成功”，维护者难以判断是否还在执行。
- After: 看板分开显示当前状态、有效进度和上次结果，逐项解释下一步，并在确认后只处理预览中选定的安全项。
- Reason: 任务列表已有阶段、结果和状态列，但失败摘要可能只展示执行器输出片段。一个成功的实现阶段可以同时对应一条耗尽返工次数的监督任务。
- Impact: 复用现有值守看板、详情抽屉与仓库权限。新入口不改变其他页面的执行权限。
- Review: 待需求方确认，未实施。
