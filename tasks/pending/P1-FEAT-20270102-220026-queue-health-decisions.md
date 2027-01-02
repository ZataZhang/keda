# PRD: 在值守看板集中处理跨仓阻塞和待决事项

> ⛔ **交付前置**：等待「区分监督故障和实现缺陷，按原权限恢复失败阶段」（P0-FEAT-20270102-220026-supervisor-incident-routing）合入。以 §8 Delivery Dependencies 为准。
>
> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。
>
> Part A 供维护者核对，Part B 供执行与验证。

## Feature Overview (功能一览)

**现在**　一个上游任务需要人决定，三个下游任务都显示等待。维护者要逐个打开任务，才能找到真正需要处理的一项。

**改动**　从值守看板按仓库查看本批异常、直接原因和受影响任务。只有当前仍获授权的操作才可提交。

**范围**　在已有看板和守护进程内增补跨仓视图及定向检查。新需求不自动进入已固定的批次。

- FR-1　一个上游阻塞三个下游，另一仓库也有同号任务
- FR-2　确认前有人接管或提交了新版本
- FR-3　待机后上游合入，同时一个仓库遭遇限流

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

一个上游任务需要人决定，三个下游任务都显示等待。维护者要逐个打开任务，才能找到真正需要处理的一项。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 一个上游阻塞三个下游，另一仓库也有同号任务 | 待决定只列一次，能展开三个受影响任务，另一仓库保持独立。 |
| 👀 人审 + 自动验证 | 确认前有人接管或提交了新版本 | 旧决定失效，提示重新核对，只有再次核实的动作可以受理。 |
| 🤖 自动验证 | 待机后上游合入，同时一个仓库遭遇限流 | 只复查相关任务，满足全部条件的下游仅释放一次，其他仓库继续运行。 |

**我默默定了这些**

- 只授权预览中列明的当前版本及动作。需要调权、生产发布或改变验收条件时，转到原审批入口。
- 状态不明时保留原始记录，说明还缺哪项依据。

**我理解为不做**

- 不接管批次外任务，不把受理回执当作交付成功。
- 不自动批准验收、修改仓库保护或发布生产版本。

- [ ] 我确认以上解读、范围与行为样例。

### What The User Gets

从值守看板按仓库查看本批异常、直接原因和受影响任务。只有当前仍获授权的操作才可提交。

### Measurable Objectives

同一上游阻塞三个下游时只出现一项待决定。两仓同号互不串项。稳定空闲窗口不新增全量同步或模型调用，记录定向请求次数和每次合格交付成本。

## 2. Human Review Map (介入与风险地图)

### 决策 1 · 在看板确认一项决定，允许系统做什么？

同一个阻塞原因可能影响多个仓库，各自的交付条件和操作人不同。请确认是否采用下方推荐方案？备选做法是一次确认后批量推进所有相关任务。

- [ ] 同意推荐方案。只授权预览中列明的当前版本及动作。需要调权、生产发布或改变验收条件时，转到原审批入口。

**验收**　待决定只列一次，能展开三个受影响任务，另一仓库保持独立。其余异常和权限边界由执行者自动核对，最后集中展示。

## 3. Usage And Impact After Implementation

在任务中心的值守看板选择“待我决定”，点击任务进入“状态与操作”，先看影响范围，再看最近依据、选项和后果。确认后查看受理结果。版本变化时重新核对，缺权限时停留在原审批入口。刷新后仍能区分已受理、已完成和待核实。

## 4. Requirement Shape

在已有看板和守护进程内增补跨仓视图及定向检查。新需求不自动进入已固定的批次。以本批实际故障的脱敏回放衡量效果，避免以提前停止冒充成本改善。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

复用 /app/dashboard、TaskWorkspace、RuntimeTaskList、TaskInspector、RuntimeTaskEntry、monitor_snapshots 与现有恢复预览和执行入口。沿用 console-recovery-actions 的授权规则、实时状态同步的刷新机制和 prd-convergence 的离线统计口径。已有看板负责展示，守护进程拥有执行权。禁止增加独立合并后验收账本。

基线为 809429f9。先确认故障在当前主线的表现，能由既有路径处理的场景只补回归。保持 API → Core → Engines → Infrastructure 的依赖方向，外部调用经既有端口。只使用本地登记与授权，不新增云服务。

## 6. Recommendation

**Recommended Approach**　只授权预览中列明的当前版本及动作。需要调权、生产发布或改变验收条件时，转到原审批入口。

**Alternatives Considered**　一次确认后批量推进所有相关任务。同一个阻塞原因可能影响多个仓库，各自的交付条件和操作人不同。

## 7. Implementation Guide

### 7.1 Core Logic

用户从看板选择“记录当前队列”后生成本地批次。已有批次可再次打开，默认展示上次选择，若无批次则先预览范围。删除视图只移除引用，不更改任务。固定批次时按注册仓库身份和 Issue 记录未交付集合、已有 PR、必要前置和修复来源。后续只沿可追溯关联补充依赖。保留单仓失败与最后成功时间，未知时不得推断空队列。合并进既有巡检周期，正常每 20 至 30 分钟读取本地变化，事件触发时只刷新相关任务。共享缓存与请求预算，限流按重试时间退避。无需额外常驻进程。

对已有单仓 recovery-preview 和 apply_recovery_plan 按仓库独立调用，操作只接受服务端签发且可重新核实的计划。按仓库、任务、阻塞原因、版本合并重复提示。依赖图按身份去重并检测环，区分直接等待和间接受影响。重新读取正式来源、版本和交付条件后交还原调度器。新需求、未合并 PR 和条件未知者不得释放。只读展示已有失败原因、证据时间、候选动作及后果，用户选择后由后端复核身份、角色、范围、认领代次、head 与动作。超时先读回，重复提交只受理一次。权限变更、发布、验收条款修改和已有 PR 验收继续走原入口。

按仓库和需求去重，报告自动恢复数及符合恢复条件的中断总数、人工接管次数、无变化重试、可得的调用量及费用。失败尝试计入成本，分母仅含独立合格的交付。零分母、漏采、货币不一致时显示未知。统计只读，不能推动任务。

本地持久化仅保存批次及成员引用，复用 Console 存储版本升级机制。批次按本机操作者隔离，成员以批次、仓库稳定标识、任务号联合唯一。记录初始或必要前置来源及加入时间，不复制凭据、正文或验收结论。历史无批次时不自动追溯。升级失败保持旧视图只读。

```mermaid
erDiagram
    BATCH ||--o{ MEMBER : includes
    BATCH {
        string batch_id PK
        string owner
        datetime started_at
    }
    MEMBER {
        string batch_id FK
        string repository
        int issue_number
        string source
        datetime added_at
    }
```

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/monitor_snapshots.py [修改] 【总结】保留单仓时效和失败，限制主动刷新范围
├── src/backend/core/use_cases/issue_recovery.py [修改] 【总结】返回当前可选动作、归属和需复核条件
├── src/backend/api/routes/agent_runner_console_recovery.py [修改] 【总结】执行前校验范围、版本与既有授权
├── frontend-public/lib/api/types.ts [修改] 【总结】同步可空原因、时间与受理状态
├── frontend-public/app/(app)/app/dashboard/page.tsx [修改] 【总结】复用看板加载与筛选，接入定向刷新和决定抽屉
├── frontend-public/components/dashboard/runtime-task-list.tsx [修改] 【总结】工具栏快捷筛选和状态列共享同一筛选值
├── frontend-public/components/dashboard/task-workspace.tsx [修改] 【总结】保留原抽屉与分栏选择、键盘和返回焦点
├── frontend-public/components/dashboard/task-inspector.tsx [修改] 【总结】在状态与操作内展示问题、已尝试办法、影响与后果
├── frontend-public/components/dashboard/runtime-recovery-preview.tsx [修改] 【总结】沿用预览确认，保留焦点和过期提示
├── tests/test_monitor_snapshots.py [修改] 【总结】覆盖单仓失败、同号隔离、定向请求和依赖环
├── src/backend/api/routes/agent_runner_console.py [修改] 【总结】提供本机受权批次的建立、枚举和按标识读取，跨操作者拒绝
├── src/backend/infrastructure/persistence/console_store.py [修改] 【总结】持久化批次成员引用，决定沿用现有回执
├── frontend-public/lib/api/console.ts [修改] 【总结】复用现有恢复客户端并按当前筛选丢弃过期响应
├── tests/playwright-e2e/tests/smoke/ [修改] 【总结】覆盖浏览器确认、键盘返回和版本冲突
└── docs/guides/agent-runner.md [修改] 【总结】补充操作入口、停止原因与回退办法，同步 mkdocs.yml
```

### 7.3 Executor Drift Guard

从根目录运行 `rg -n 'RuntimeTaskEntry|MonitorList|build_recovery_plan|persist_monitoring_result' src tests frontend-public`，核对调用者、并行入口及历史兼容路径。文件移动时按职责定位。不得按示例编号或错误全文硬编码。命令面变化同步随包技能和指南。禁止扩大已配置的权限、预算和复核轮数。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    A["固定范围与本地快照"] --> B["聚合阻塞和影响"] --> C["预览决定并重读授权"] --> D["沿用原流程并查回执"]
    B -->|证据不足| E["保留现场并说明缺项"]
```

### 7.5 Risk Classification Register

FR-1 至 FR-3 均为 R3，误判会使未验证的任务继续或产生重复操作。决策 1 对应 rv-1，同时核对 rv-2 的提交边界。不改变既有人工确认要求。

### 7.6 Realistic Validation Plan

从最终工作树根目录执行。先按仓库指南在隔离 HOME 中登记 demo 与对照仓库，使用临时数据库、合成账号、真实工作树、本地 bare 远端与工单 1，隔离日常配置。另起真实守护进程 uv run kc daemon --repo-id demo --interval 1 和对照仓库实例。只在测试边界控制时钟、托管服务与模型响应，不能在产品内增加故障开关。另用获准的测试仓库复核涉及托管写入或权限的真实回读，缺授权则记阻塞，不拿模拟结果代签。每项分别从干净现场正反运行，故障组须能让错误的成功断言变红。

```yaml
- id: rv-1
  behavior: "一个上游阻塞三个下游，另一仓库也有同号任务"
  expected: "待决定只列一次，能展开三个受影响任务，另一仓库保持独立。"
  reviewer: "human"
  real_entry: "uv run kc console --no-browser，打开启动地址的 /app/dashboard → 待我决定。从两个注册仓库固定批次，加入无关新任务并刷新，在桌面和手机展开影响范围。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令、浏览器和服务端授权。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  presentation: "rv-1.md，核对操作前后和反例。对照同视口截图及主视频。"
  critical_value_source: "实际登记、依赖声明和快照时间，界面读出仓库与任务身份。"
  must_cross: "浏览器 → Console 代理及真实 API → 既有恢复计划 → 持久执行记录 → 浏览器重读。从两个注册仓库固定批次，加入无关新任务并刷新，在桌面和手机展开影响范围。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "新浏览器刷新并对照独立仓库列表、同号任务和依赖边。"
  final_tree_evidence: "rv-1.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "让其中一仓读取失败并设置循环依赖。"
  expected_fail: "显示过期与循环，不能把未知计为零或误释放任务。"
- id: rv-2
  behavior: "确认前有人接管或提交了新版本"
  expected: "旧决定失效，提示重新核对，只有再次核实的动作可以受理。"
  reviewer: "human"
  real_entry: "uv run kc console --no-browser，打开启动地址的 /app/dashboard → 待我决定。进入预览，分别取消、确认、双击，再由另一登录会话改变归属或版本后提交旧预览。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令、浏览器和服务端授权。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  presentation: "rv-2.md，核对操作前后和反例。对照同视口截图及主视频。"
  critical_value_source: "用户实际选项、服务端归属及版本、受理回执和后续执行记录。"
  must_cross: "浏览器 → Console 代理及真实 API → 既有恢复计划 → 持久执行记录 → 浏览器重读。进入预览，分别取消、确认、双击，再由另一登录会话改变归属或版本后提交旧预览。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "新会话读回任务和受理次数，核对取消与过期为零，有效重复点击仅一次。"
  final_tree_evidence: "rv-2.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "在权限撤销后重放已显示的确认。"
  expected_fail: "请求被拒，不能自动转交他人或生成验收记录。"
- id: rv-3
  behavior: "待机后上游合入，同时一个仓库遭遇限流"
  expected: "只复查相关任务，满足全部条件的下游仅释放一次，其他仓库继续运行。"
  reviewer: "verifier"
  real_entry: "uv run kc console --no-browser，打开启动地址的 /app/dashboard → 待我决定。保持两轮空闲，模拟一个远端限流，再由独立客户端合入并制造受理响应丢失。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令、浏览器和服务端授权。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "请求计数、合入 SHA、依赖条件、派发记录和独立合格数。"
  must_cross: "浏览器 → Console 代理及真实 API → 既有恢复计划 → 持久执行记录 → 浏览器重读。保持两轮空闲，模拟一个远端限流，再由独立客户端合入并制造受理响应丢失。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "独立进程核实重启后批次不扩张，成本不漏掉失败，缺失费用为未知。"
  final_tree_evidence: "rv-3.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "仅关闭上游工单，保留未合并 PR 和未满足的验证条件。"
  expected_fail: "不得释放下游或重复发起写入。"
```

### 7.7 Prototype And Validation Surface

[交互目标](../../docs/prototypes/runner-watchboard/decisions.html) · [Prototype Hub](../../docs/prototypes/hub.html) · [状态与限制](../../docs/prototypes/runner-watchboard/prototype.md)。桌面与窄屏共用看板，使用既有仓库搜索后展开影响范围，在表格右侧抽屉或分栏详情中预览、返回修改或确认。焦点返回触发项。加载、空列表、无权、过期、断网分别提示，未知时禁用写入。原型使用合成数据。生产使用已有中英文词条、明暗主题和浏览器本地时间，API 保留带偏移 UTC。跨源链接只到核实过的原任务，不在页面收集凭据。

保留 Dashboard 侧栏、任务中心、值守看板、仓库监控和定时任务。待我决定是筛选维度，不新增生命周期状态或一级页面。在表格、分栏旁提供同名快捷操作，与状态列同步。搜索、来源、排序和列宽仍可用。表格点标题或行进入右侧抽屉，分栏就地展示，窄屏恢复抽屉并确保当前页签可见。

状态与操作先给出待决定的问题、已试过的办法、剩余风险和受影响的下游。可选项默认不勾选，说明推荐理由、其他选项及执行后果。提交前再次展示仓库、任务、版本、范围及不可逆影响，允许修改或取消。记录选择不会自动放宽验收要求。涉及范围变更须在原需求核准，权限问题仅引导原授权人处理。回执区分已记录、待核实、已失效和真实执行结果。保持当前筛选并更新待决定数。

### Interactive Prototype Change Log

| 文件 | 类型 | 原状态 | 目标状态 | 理由 |
|---|---|---|---|---|
| docs/prototypes/runner-watchboard/decisions.html、decisions.jsx、decision-controls.jsx、离线适配器及 build-decisions.mjs、assets/decisions.js 和 CSS | 修改及新增 | 单仓恢复 | 同看板内跨仓筛选和失效处理 | 评审确认边界 |
| docs/prototypes/runner-watchboard/prototype.md、assets/decisions*.png、对应 .source.md | 更新 | 缺跨仓示例 | 记录交互、采集和限制 | 后续对照 |
| docs/prototypes/assets/prototype-hub.js | 修改 | 只有恢复入口 | 关联待决视图 | 保留原有入口 |

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P0-FEAT-20270102-220026-supervisor-incident-routing
- Gate type: hard
- Sequence: via-main
- Notes: 等待监督故障分类及其对账前置合入后，从更新的主线建分支，复验授权和过期处理。证据复用仅为建议顺序，不阻塞看板。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

主演示脚本　选定批次 → 展开三项影响 → 预览并确认 → 切换过期情形再查回执。交付时附脱敏真实浏览器录屏 demo-decisions.mp4与可打开的材料。以下均为计划产物，当前尚未生成。

| 核对内容 | 证据 | 快速自检 |
|---|---|---|
| 一个上游阻塞三个下游，另一仓库也有同号任务 | rv-1.md（交付时附实际记录） | 待决定只列一次，能展开三个受影响任务，另一仓库保持独立。 |
| 确认前有人接管或提交了新版本 | rv-2.md（交付时附实际记录） | 旧决定失效，提示重新核对，只有再次核实的动作可以受理。 |

rv-3 的自动对照由独立验证者核对。交付消息原样呈递本表。走 PR 时在同一证据评论记录最终 head/tree、命令、摘要、独立结论、CI 和限制，明确合并的验收含义。不得代填人工决定。

### 9.2 Acceptance Evidence Package

材料目录 `tasks/evidence/P1-FEAT-20270102-220026-queue-health-decisions/`。先列阻断与反例，再列决策对照和执行明细。计划、报告、原始证据清单和最终核对分开保存。缺失材料或环境均不得算通过。

### Human-Confirmed

- [ ] 对照 rv-1 核实决策 1。只授权预览中列明的当前版本及动作。需要调权、生产发布或改变验收条件时，转到原审批入口。
- [ ] 查看 §9.1 主演示和全部人审行，确认结果与限制。

### Architecture Acceptance

- [ ] 对照 §7.2 差异与依赖检查，确认沿用原执行权及既有边界。

### Dependency Acceptance

- [ ] 核对 §8 和实测基线，记录主线提交与适用上游。

### Behavior Acceptance

- [ ] FR-1 待决定只列一次，能展开三个受影响任务，另一仓库保持独立。（rv-1.md 及独立读回）
- [ ] FR-2 旧决定失效，提示重新核对，只有再次核实的动作可以受理。（rv-2.md 及独立读回）
- [ ] FR-3 只复查相关任务，满足全部条件的下游仅释放一次，其他仓库继续运行。（rv-3.md 及独立读回）

### Frontend Acceptance

- [ ] 以相同数据、语言、视口和主题并排展示目标与真实 /app/dashboard 页面，含等待、预览、受理及过期。桌面与 390px 可键盘返回，无越权操作。
- [ ] 在真实浏览器中验证加载、空态、失败、重试和双击。报告列出原型未覆盖的差异，逐张标注验证层级。

### Documentation Acceptance

- [ ] 更新指南与导航，保留 `uv run mkdocs build --strict` 输出，核对回退步骤。

### Validation Acceptance

- [ ] 在 §7.6 真实入口执行三组正反场景，记录命令、退出码、独立回读和最终树，确认错误断言会失败。
- [ ] `just test`、`just lint --repo` 及相关专项通过，独立 verifier 复核通过。

### Delivery Readiness

- [ ] 对照最终树填写 Final Reconciliation，附 CI 与证据入口，按仓库规范归档，保留未确认的人工项。

## 10. Functional Requirements

- FR-1: 一个上游阻塞三个下游，另一仓库也有同号任务。待决定只列一次，能展开三个受影响任务，另一仓库保持独立。（rv-1）
- FR-2: 确认前有人接管或提交了新版本。旧决定失效，提示重新核对，只有再次核实的动作可以受理。（rv-2）
- FR-3: 待机后上游合入，同时一个仓库遭遇限流。只复查相关任务，满足全部条件的下游仅释放一次，其他仓库继续运行。（rv-3）

## 11. Non-Goals

不替业务负责人放宽条件，不改变其他仓库的调度授权，不引入独立的交付平台。

## 12. Risks And Follow-Ups

过期确认或跨仓串项会导致误派发。禁用新增操作入口即可保留只读诊断，既有运行继续。数据库升级前保留备份，降级不删除历史。

## 13. Decision Log

2027-01-02，需求方在对话中统一确认 §1 的行为与范围、§2 的推荐选项，授权实施、测试、提交并按门禁走 PR。该决定不代表 §9 的最终验收。

| Chosen（建议，待确认） | Rejected | Rationale |
|---|---|---|
| 只授权预览中列明的当前版本及动作。需要调权、生产发布或改变验收条件时，转到原审批入口。 | 一次确认后批量推进所有相关任务 | 同一个阻塞原因可能影响多个仓库，各自的交付条件和操作人不同。 |

### Final Reconciliation

- Interpretation: 待对照 §1。
- Public behavior and contracts: 待实现后复核。
- Related PRD status: 待核对 §8。
- Requirements and risks: 待逐项比对。
- Reconciled differences: 待记录。
- Validation blocker: 未开始验证。
- Validation follow-up: 实施后执行 §7.6 并更新 §9。

## Change Log

### 建立需求与验收基线
- Type: doc
- Before: 一个上游任务需要人决定，三个下游任务都显示等待。维护者要逐个打开任务，才能找到真正需要处理的一项。
- After: 从值守看板按仓库查看本批异常、直接原因和受影响任务。只有当前仍获授权的操作才可提交。
- Reason: 同一个阻塞原因可能影响多个仓库，各自的交付条件和操作人不同。
- Impact: 在已有看板和守护进程内增补跨仓视图及定向检查。新需求不自动进入已固定的批次。
- Review: 待需求方核对，尚未运行交付验证。

### 将人工决定嵌入现有任务中心
- Type: doc + prototype
- Before: 旧原型复用了较早的单仓值守外壳，独立页面与当前导航和任务详情不一致。
- After: 复用当前看板组件，在原列表筛选并进入状态与操作，覆盖分栏、窄屏、受理和失效。
- Reason: 保持已有操作习惯，让维护者能从同一任务核对影响和决定。
- Impact: 只更新设计目标及实现定位，不修改已授权范围、依赖或验收结论。
- Review: 已在浏览器走通离线原型，真实服务行为仍待实施验证。
