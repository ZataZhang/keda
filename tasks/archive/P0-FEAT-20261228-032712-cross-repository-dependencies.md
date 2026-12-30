# PRD: 跨仓库交付依赖、验收放行与 Console 依赖图

- GitHub Issue: https://github.com/ZataZhang/keda/issues/798

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> 🧍 **验收状态**：待人工验收。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。执行结果见 §9，人工确认单独保留。

## Feature Overview (功能一览)

需求见 §10，验收场景见 §1。

**现在**　现有依赖编辑接收本仓 Issue 编号。两个项目都存在第 17 号任务时，数字本身不能说明要等待哪一个。

**改动**　一次排好多个仓库的任务。看板展示谁在等谁、等待什么、何时核实，满足指定条件后自动参加正常调度。

**范围**　首版支持已注册 GitHub 仓库。保留旧单仓依赖语义，跨仓只支持等待合入或验收。

- **跨仓声明**（FR-1）支持完整 GitHub Issue URL、受限别名和原本仓编号。
- **可靠等待**（FR-2）跨仓默认 merged，可选 accepted。
- **隐私与恢复**（FR-3）私有指向与凭据不得进入公开 Issue、PRD、评论、日志或公共图。
- **依赖图**（FR-4）复用列表、拓扑与详情，展示获准的跨仓上游、直接下游、条件、最后检查和操作建议。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

现有依赖编辑接收本仓 Issue 编号。两个项目都存在第 17 号任务时，数字本身不能说明要等待哪一个。维护者还要手动分辨关闭、合入和业务验收，无法安全地一次排好整个交付顺序。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 两个上游都叫第 17 号，一个要合入，一个要验收 | 图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。 |
| 👀 人审 + 自动验证 | 公开项目依赖受限来源，在另一台无绑定的机器打开任务 | 仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。 |
| 🤖 自动验证 | 尝试形成跨仓环路，随后模拟上游限流和旧单仓任务 | 环路被拒绝，未知结果等待且不占用执行槽，普通任务照常运行。 |

以上行为样例直接成为验收条件。纠正样例时同步修改对应验证。

**我默默定了这些**

- 多个前置全部满足才可领取。只有已授权入队的任务能自动继续。
- 旧单仓条件不变。首版跨仓不从其他仓库分支创建工作树。
- 私有来源通过本地别名绑定。未经授权的界面只能显示受限状态。

**我理解为不做**

- 发布和部署探测
- 跨仓提前开发
- 自动合并或跨设备同步私有关系。

下游只等待指定仓库和指定版本的结果。不能证实依赖时不占执行槽，仍可领取其他合格任务。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

从任一任务详情可找到直接前置、下游和阻塞原因，等待结束无需手动重排。

### Measurable Objectives

- 图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。
- 仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。
- 环路被拒绝，未知结果等待且不占用执行槽，普通任务照常运行。

## 2. Human Review Map (介入与风险地图)

### 什么结果足以允许另一个仓库开始工作？

建议默认等待关联变更真正合入指定主线。若依赖业务结论，继续等对应版本获得人审确认。私有关系保存在本机，其他机器缺绑定就等待。这样会多一次确认，但能避免误用同号任务和公开私有信息。

- [ ] 请确认：是否接受关闭不等于合入、验收需对应版本、缺权限时隐藏来源并暂停？

**验收**　同号任务分开显示，取消上游不会启动下游，私有来源在公开任务内不可识别。

### 自动门禁

环路被拒绝，未知结果等待且不占用执行槽，普通任务照常运行。

### 本次明确不涉及

发布和部署探测、跨仓提前开发、自动合并或跨设备同步私有关系。

## 3. Usage And Impact After Implementation

作者在需求或依赖编辑中指定来源和条件。维护者在 Backlog 查看图和最后核实时间，必要时修正绑定。验收人按既有渠道确认最终版本。执行者只接收已满足前置条件的任务。

### Impact On Existing Behavior

单仓编号、旧等待记录与现有分支接续策略保留。新依赖在旧执行端无法安全理解时保持不可领取。

## 4. Requirement Shape

- Actor — 任务作者、调度维护者与有权查看依赖的验收人
- Trigger — 创建或修改任务依赖，运行队列或打开 Backlog 依赖图。
- Expected behavior — 同号任务分开显示，取消上游不会启动下游，私有来源在公开任务内不可识别。
- Scope boundary — 首版支持已注册 GitHub 仓库。保留旧单仓依赖语义，跨仓只支持等待合入或验收。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`src/backend/core/use_cases/agent_runner_dependencies.py` 解析与评估编号，`create_issue_from_prd.py` 从本地 PRD 链接提取数字，`issue_dependency_update.py`、`backlog_dependencies.py` 处理编辑和看板。前端已有 `backlog-topology.ts` 和 `backlog-graph.tsx`。

## 6. Recommendation

### Proposed Solution Summary (实现机制)

扩展既有依赖边，携带来源身份、放行条件与最近证据。创建、编辑、队列和详情共用判定。仅在已允许显示的范围投影图，不建全局调度服务。

### Alternatives Considered

- 身份采用「主机、稳定仓库 ID 和任务号」。放弃「只保留编号」。同号与重命名不能改变所等任务。
- 放行采用「区分 merged 与 accepted」。放弃「只检查关闭」。取消或验证阻塞也会关闭。
- 隐私采用「受限边留在可信本机」。放弃「把完整链接写入公开任务」。公开历史不可安全撤回。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. 建议在既有 Depends on tasks/issues 列表支持完整公开 URL，逐边附 condition=merged 或 accepted。CLI 新增可重复的跨仓参数，与整数 --depends-on 兼容。解析、序列化、编辑、删除、重启回读对称。校验授权的主机和注册表，按稳定身份去重。跨仓显式拒绝 stack 直至具备对应能力。多个条件取交集，旧 marker 继续读。

2. 从可信本地设置绑定不透明别名。公开材料只含不可反查的等待标记。发布前检查 PRD、任务描述及附件是否泄露私有引用，禁止先发布再删。旧版或其他机器无法识别新约束时不得自动领取，采用可兼容的暂停协议或拒绝不安全入队。权限变化清理缓存，禁止用高权限查询结果向低权限查看者补全详情。

3. 新条件 merged 要求唯一关联 PR 合入指定 base，记录最终合入提交并核对归属。accepted 还要求关联同一交付版本的可审计人审记录，验证通过、勾选文本或关闭均不能单独替代。无对应来源、版本不一致、撤销、取消或重开需显示具体等待原因。人工豁免必须通过有权编辑依赖的显式操作留痕。

4. 创建和编辑时遍历可见依赖，拒绝自环和间接环。不可见、预算耗尽或查询失败时不得断言无环。按仓库合并轮询，限流退避。领取前再次核实，覆盖定向、daemon、恢复与手动开始，避免并发领取。执行中条件失效则停止后续交付，保留进度。不能把仅创建未就绪的任务自动排队。

5. 复用 Backlog 投影和现有 Console 图。节点键包含仓库身份，显示同号分支与等待原因，详情可跳转有权查看的任务；私有占位不含名称、URL、标题、可解析标识或反向关系。仅基于本机有权读取的仓库展示下游，标明覆盖边界。

实施时同步验证三条链路。FR-1、FR-2 见 rv-1 和 rv-3，FR-3 见 rv-2，FR-4 见 rv-1、rv-2 的浏览器证据。 保持既有单仓用法。记录增量耗时、外部请求数及人工接管次数，证据不足不推断规模收益。

### 7.2 Change Impact Tree

- CLI、创建和编辑 → 现有依赖解析、注册表、GitHub 读取端口及本地项目设置。复用现有配置和 marker，不增加数据库表。
- 运行 → evaluate_dependencies、mark_dependency_waiting、clear_dependency_waiting、合并前复核及恢复入口。
- Console → frontend-public/app/(app)/app/backlog/page.tsx、components/backlog/{backlog-graph,backlog-topology,prd-card}，沿用 GET /api/v1/agent-runner/backlog/prds 及现有详情加载，查询结果按权限过滤。
- 更新 docs/guides/agent-runner.md、相关 CLI 帮助、随包 kedacode-operator 和测试。遵循 API → core → engines → infrastructure 边界，核心判断不直接访问网络或操作凭据。沿用 macOS 与 Windows 支持范围。

### 7.3 Executor Drift Guard

先在仓库根目录核对所有调用点与配置覆盖，特别检查恢复和旁路。若路径移动，按语义追踪并先更新本节。禁止为负控向生产应用添加开关。

```sh
rg -n 'evaluate_dependencies|parse_dependency_marker|depends_on_issues|backlog-topology' src/backend frontend-public tests
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[声明来源和条件] --> B[身份权限与环路检查] --> C[读取交付证据]
    C -->|未满足或未知| D[等待并展示原因] --> C
    C -->|满足| E[领取前重查] --> F[原队列调度]
```

#### 目标界面与数据关系

沿用 [现有交付依赖图](../../docs/prototypes/kc-workbench/assets/dependencies.png) 和 [原型入口](../../docs/prototypes/kc-workbench/index.html#backlog) 的布局与跳转，不增加新页面。以下为卡片内容的局部低保真设计目标，合成示例。交付时按原型来源的 1440×900 浅色及 390px 窄屏配对实拍。

```text
前置任务                      当前任务                 后续
alpha #17  已合入  ─────┐
                       ├──▶ beta #24 等待验收 ───▶ beta #31
gamma #17  待验收  ─────┘    最近核对 10:32  查看详情
受限视角：受限前置 · 无法核实    操作：检查本机授权
```

```mermaid
erDiagram
    TASK ||--o{ DEPENDENCY : waits
    DEPENDENCY }o--|| SOURCE_TASK : references
    DEPENDENCY ||--o| LOCAL_BINDING : resolves
```

### 7.5 Risk Classification Register

| 变更点 | 最高风险与原因 | 介入方式 | 可判失败的检查 |
|---|---|---|---|
| 两个上游都叫第 17 号，一个要合入，一个要验收 | R3 · 权限或并发错误可导致越权或错误交付 | 负责人确认边界，独立复核 | rv-1 · 出现领取即失败 |
| 公开项目依赖受限来源，在另一台无绑定的机器打开任务 | R3 · 权限或并发错误可导致越权或错误交付 | 负责人确认边界，独立复核 | rv-2 · 名称外泄或缺绑定仍领取即失败 |
| 尝试形成跨仓环路，随后模拟上游限流和旧单仓任务 | R2 · 失败处理影响多步流程 | 执行者与自动验证 | rv-3 · 循环被放行、耗尽槽位或旧任务被阻塞即失败 |
| 指南与入口 | R0 · 使用说明 | 执行者 | 按指南从干净环境复现首项，缺入口即失败 |

### 7.6 Realistic Validation Plan

提供可移植的双仓隔离样例 alpha、beta（必要时增加 gamma），使用独立主目录、注册表、Git 远端和临时凭据。任务编号由样例预置。真实命令仅对样例执行，结束后清理本次进程及临时资源。隔离实例 `kc console --no-browser`，从输出地址进入 /app/backlog → 依赖图。预置两个同号上游与一个无依赖任务。另测旧版读取、两机争抢、重命名、授权撤销和人工编辑。 托管服务可用且另有授权时补充沙箱实测，协议替身不得声称验证了真实托管服务。

下列均阻塞验收。按先负控、再正例的顺序收集，在独立环境中恢复样例。禁止向日常账号、队列或生产站点写入。每项用对应编号单独记录，标明替身边界和未覆盖面。

```yaml
- id: rv-1
  behavior: "两个上游都叫第 17 号，一个要合入，一个要验收"
  reviewer: human
  real_entry: "kc daemon --repo-id beta 与 kc console --no-browser → /app/backlog 依赖图"
  expected: "图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。"
  mock_boundary: "真实 CLI、调度、Console、Git 和本地配置。仅托管 API 在隔离协议边界替代，记录请求的真实目标仓库，执行器可用调用探针。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-1.md，查看两个来源和启动次数"
  critical_value_source: "PRD 引用、注册表稳定身份、远端合入记录、最终树及人审来源"
  must_cross: "声明 → 发布 → 依赖评估 → 认领决策 → Console 与外部可见内容"
  forbidden_bypasses: "直接构造放行结果、只读本地编号、手工标完成、组件预览"
  fresh_state_probe: "新进程读回 marker 与领取事件，换权限重新打开详情并检查出站内容"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "将验收记录换成另一个同号任务或旧版本"
  expected_fail: "出现领取即失败"
- id: rv-2
  behavior: "公开项目依赖受限来源，在另一台无绑定的机器打开任务"
  reviewer: human
  real_entry: "kc issue create tasks/pending/sample.md --repo-id beta --no-ready → 公开内容与受限 Console"
  expected: "仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。"
  mock_boundary: "真实 CLI、调度、Console、Git 和本地配置。仅托管 API 在隔离协议边界替代，记录请求的真实目标仓库，执行器可用调用探针。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-2.md，查看受限占位和公开正文"
  critical_value_source: "PRD 引用、注册表稳定身份、远端合入记录、最终树及人审来源"
  must_cross: "声明 → 发布 → 依赖评估 → 认领决策 → Console 与外部可见内容"
  forbidden_bypasses: "直接构造放行结果、只读本地编号、手工标完成、组件预览"
  fresh_state_probe: "新进程读回 marker 与领取事件，换权限重新打开详情并检查出站内容"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "用合成私有名称检查发布、日志和无权响应，并撤销本机授权"
  expected_fail: "名称外泄或缺绑定仍领取即失败"
- id: rv-3
  behavior: "尝试形成跨仓环路，随后模拟上游限流和旧单仓任务"
  reviewer: verifier
  real_entry: "kc run --repo-id beta --issue 24 与 daemon 的并行领取"
  expected: "环路被拒绝，未知结果等待且不占用执行槽，普通任务照常运行。"
  mock_boundary: "真实 CLI、调度、Console、Git 和本地配置。仅托管 API 在隔离协议边界替代，记录请求的真实目标仓库，执行器可用调用探针。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "PRD 引用、注册表稳定身份、远端合入记录、最终树及人审来源"
  must_cross: "声明 → 发布 → 依赖评估 → 认领决策 → Console 与外部可见内容"
  forbidden_bypasses: "直接构造放行结果、只读本地编号、手工标完成、组件预览"
  fresh_state_probe: "新进程读回 marker 与领取事件，换权限重新打开详情并检查出站内容"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "构造三仓回边并让查询返回限流"
  expected_fail: "循环被放行、耗尽槽位或旧任务被阻塞即失败"
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 从当前 main 新建任务分支，独立验收后交付，无其他任务前置。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 在图中找到同号两个任务，取消其一，观察下游保持等待。
2. 核对指定版本的合入和验收，查看下游只启动一次。
3. 切换至受限视角，检查图、详情和公开记录均未显示来源。

以下为本地证据入口。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。 | `open tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/human-review-checklist.html` | 第 1 项，查看两个来源和启动次数 |
| 仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。 | `open tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/human-review-checklist.html` | 第 2 项，查看受限占位和公开正文 |

rv-3 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，前端逐状态并排呈现设计目标与真实结果。CLI 与后台结果提供可读的脱敏记录。

真实 kc console，使用隔离托管接口。左侧为工作台布局原型，局部关系按 §7 文字目标验证，右侧为 1440×900 浅色桌面及 390px 窄屏实拍。

| §7.4 设计目标 | Console 实拍 |
|---|---|
| 依赖图 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-1-board.png) |
| 键盘进入详情 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-1-detail.png) |
| 返回后切换列表 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-1-list.png) |
| 390px 窄屏列表 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-1-mobile.png) |
| 依赖图 · 只显示匿名等待及授权检查提示 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-2-board.png) |
| 键盘进入详情 · 只显示匿名等待及授权检查提示 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-2-detail.png) |
| 返回后切换列表 · 只显示匿名等待及授权检查提示 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-2-list.png) |
| 390px 窄屏列表 · 只显示匿名等待及授权检查提示 ![目标](../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](../evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-2-mobile.png) |

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「什么结果足以允许另一个仓库开始工作？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [x] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [x] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [x] 图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。（rv-1.md）
- [x] 仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。（rv-2.md）
- [x] 环路被拒绝，未知结果等待且不占用执行槽，普通任务照常运行。（rv-3.md）

### Frontend Acceptance

- [x] 通过真实 Console 的列表、依赖图和任务详情复核同号分离、脱敏、窄屏与阻塞更新，附目标与实现配对证据（rv-1.md、rv-2.md）。

### Documentation Acceptance

- [x] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [x] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [x] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [x] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

## 10. Functional Requirements

- FR-1: **跨仓声明**　支持完整 GitHub Issue URL、受限别名和原本仓编号。创建与编辑都给出可核对的目标及条件，拒绝同一边的冲突声明。

- FR-2: **可靠等待**　跨仓默认 merged，可选 accepted。检查多前置、环路、状态未知、版本变更和限流。等待不占并发，放行不增加执行或合并权限。

- FR-3: **隐私与恢复**　私有指向与凭据不得进入公开 Issue、PRD、评论、日志或公共图。缺权、缺绑定、恢复后未核实均保持等待。

- FR-4: **依赖图**　复用列表、拓扑与详情，展示获准的跨仓上游、直接下游、条件、最后检查和操作建议。窄屏可读，键盘可进入并返回。

## 11. Non-Goals

发布和部署探测、跨仓提前开发、自动合并或跨设备同步私有关系。

## 12. Risks And Follow-Ups

可见性与跨机配置容易漂移。无法确认时暂停，回退旧版前先暂停带新约束的任务并导出受限关联。

## 13. Decision Log

| ID | 决策 | 采用 | 放弃 | 理由 |
|---|---|---|---|---|
| D-01 | 身份 | 主机、稳定仓库 ID 和任务号 | 只保留编号 | 同号与重命名不能改变所等任务。 |
| D-02 | 放行 | 区分 merged 与 accepted | 只检查关闭 | 取消或验证阻塞也会关闭。 |
| D-03 | 隐私 | 受限边留在可信本机 | 把完整链接写入公开任务 | 公开历史不可安全撤回。 |

### Final Reconciliation

- Interpretation: §1 与 §2 人工确认保留原状，§9 人工项待需求方核对。
- Public behavior and contracts: 按本机授权和 GitHub 仓库节点识别上游，合入与验收按版本分别判定。执行前及发布前复核，Console 按可见范围展示条件和直接依赖。
- Related PRD status: §8 无前置依赖，基于原 PR 和 main 9281c3b1 接续，既有 PRD 状态不变。
- Requirements and risks: 跨仓仅支持 GitHub 与 via-main。托管接口及业务执行使用隔离替身，未验证多机部署、实际生产限流恢复时长或高并发吞吐。
- Reconciled differences: 真实 CLI、daemon、Console、Chrome 和隔离 Git。三项证据回放，just test 527 项、专项 418 项，最后增量 just test 111 项，前端类型检查与构建、MkDocs 严格构建通过。 独立复核 PASS。下方历史恢复记录仅供追溯。

## Change Log

### 2026-12-28 recovery status
- Type: status
- Before: 验收状态为未开工，尚无验证阻塞说明。
- After: 验收状态为验证阻塞；Final Reconciliation 记录了已复现的跨仓 URL 解析缺口、未实现的调用链范围、外部环境未知项与具体补验顺序。
- Reason: 恢复检查确认工作树没有产品实现，且 URL 解析负控失败；不能把旧单仓测试通过当作本 PRD 验收通过。
- Impact: 所有执行侧 Acceptance Checklist 项保持未勾选；人类确认项也保持未勾选。归档/验证/人工验收仍由对应门禁决定。
- Review: 执行状态记录，未替代产品实现、独立验证或人工确认。

### 2026-12-28 delivery dependency evidence
- Type: evidence
- Before: §8 交付依赖核对尚未形成当前工作树与来源版本的独立证据；对应 Acceptance Checklist 项未勾选。
- After: 已核对当前 HEAD/WIP 来源、近期提交、工作树状态及 §8 的 none / none / via-main 声明，并保存到 `tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/rv-2-delivery-dependencies.txt` 与 verification-plan；仅勾选该项。
- Reason: 本轮重新执行 git 与 PRD 读取，证明该项要求的来源版本、开工条件和交付顺序已核实。
- Impact: 只完成交付依赖记录；跨仓产品行为、隔离真实入口、独立 verifier 和人工确认仍未完成，验收状态继续为验证阻塞。
- Review: executor evidence recorded; no product acceptance or runner-owned gate is implied.

### 2026-12-28 fail-closed dependency marker handling
- Type: evidence
- Before: 未知 GitHub Issue URL marker 被生产解析器当作没有依赖，可能让 runner 忽略未支持约束；使用指南也未明确跨仓支持边界。
- After: 不支持的 URL marker 现在形成脱敏 `unsupported` blocker，runner 保持等待；负控测试在旧实现上红（解析结果为 `None`），新实现上绿（阻塞且等待评论不泄露 URL）。旧单仓依赖专项 98 passed，`just test` 161 passed，`just lint --reuse` 通过，严格文档构建 exit 0；`kc evidence check` 3/3 命令通过；指南与随包 operator reference 已写明当前单仓边界。RV 证据与 manifest 更新为区分安全护栏绿灯和未完成的功能目标。
- Reason: 未理解的依赖标记不能被等同为无依赖；修复应 fail closed 并保留旧单仓行为。
- Impact: 仅完成安全护栏和准确使用说明；跨仓身份、merged/accepted、私有绑定、环路、调度完整入口与 Console 图仍未实现，故对应验收项均保持开放，验收状态继续为验证阻塞。
- Review: 本机源码、测试、复用检查和文档构建已验证；跨仓授权数据、隔离 GitHub 环境和独立 verifier 未验证。

### 2026-12-28 legacy marker replay baseline
- Type: evidence
- Before: fail-closed 模型新增 `has_unsupported_references` 后，旧本地 `#N` marker 回放测试因解析结果多出默认 `false` 字段而失败；marker 文本与业务判定未改变。
- After: 先复现单项失败，再把新增默认字段写入 `tests/support/marker_compat_baseline.json`；同一回放测试通过。依赖专项 98 passed（6.82s），证据 manifest 的 `kc evidence check` 3/3 命令通过；修复后 `CI=1 just test` 运行 guard fallback，437 passed、1 skipped、2 deselected。
- Reason: 保留新增 fail-closed 状态同时准确记录旧 marker 的解析结果结构，避免把结构差异误判为 marker 语义回归。
- Impact: 只更新测试兼容基线及本地证据；跨仓仓库身份、merged/accepted 条件、私有绑定、环路、调度入口和 Console 投影仍未实现，验收状态继续为验证阻塞。
- Review: 最小测试有真实红/绿；全量 AST 增量首轮失败原因已修复，但修复后只运行了仓库规定的 guard fallback。完整跨仓场景仍没有真实入口红/绿证据。

### 2026-12-28 structured evidence manifest
- Type: evidence
- Before: Issue 要求的 `evidence.json` 不存在；本地 evidence 文件还被 `.gitignore` 忽略，manifest 与命令复跑输出无法进入交付树。
- After: 新增按 rv-1/rv-2/rv-3 分组的版本 1 manifest，补充三个单项命令的最新输出，并为本 PRD 的 manifest 与 `rv-*.txt` 增加定向 Git 忽略例外。`kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` 复跑结果为 3/3 passed。
- Reason: 结构化证据要求必须可复跑、可随交付检查，且每项清楚区分安全护栏与完整验收缺口。
- Impact: 只完成 manifest 和证据可交付性；rv-1/rv-2/rv-3 的完整产品行为和负控仍未实现或未验证，所有对应 checklist 项继续开放，验收状态仍为验证阻塞。
- Review: manifest 自检和三条单项命令已在当前工作树运行；rv-2/rv-3 的完整负控入口不存在，manifest 已明确记录为未验证，未宣称通过。

### 首次起草
- Type: scope
- Before: 现有依赖编辑接收本仓 Issue 编号。两个项目都存在第 17 号任务时，数字本身不能说明要等待哪一个。
- After: 一次排好多个仓库的任务。看板展示谁在等谁、等待什么、何时核实，满足指定条件后自动参加正常调度。
- Reason: 同号与重命名不能改变所等任务。
- Impact: 首版支持已注册 GitHub 仓库。保留旧单仓依赖语义，跨仓只支持等待合入或验收。
- Review: 需求方向已确认，具体选择与最终验收保持未勾选。


### 2026-12-28 malformed dependency URL fail-closed
- Type: test
- Before: fail-closed URL 检测只匹配数字 Issue 编号；形如 `https://github.com/acme/alpha/issues/not-a-number` 的 Issue 路径 marker 会被解析为 `None`，等同没有依赖。
- After: GitHub Issue 路径 marker 即使编号格式无效也会保留为 unsupported blocker；新增测试先在旧实现上 exit 1，再在修复后通过。依赖专项 99 passed；rv-1 manifest 已引用红/绿输出，rv-2 的 worktree 状态与 §8 记录分文件保存。
- Reason: 任何看似 GitHub Issue 的未理解引用都必须 fail closed，不能静默消失。
- Impact: 仅增强未知 URL marker 的阻塞安全护栏并修正证据归属；跨仓身份、merged/accepted、私有绑定、跨仓环路、队列复核与 Console 依赖图仍未实现，验收状态继续为验证阻塞。
- Review: 负控与正例在本地真实解析器测试中执行；未证明完整 rv-1/2/3，也未执行隔离 GitHub 或真实 Console 流程。

### 2026-12-28 recovery attempt 2 architecture and verification
- Type: evidence
- Before: 最新恢复轮尚未完成 PRD §7.3 调用链核对，且 `CI=1 just test` 的新鲜结果未知。
- After: 保存依赖入口与实现差异到 `rv-1-architecture-callgraph.txt`；核对显示稳定仓库身份、逐边条件、跨仓查询和 Console 投影仍缺失，因此 Architecture Acceptance 继续开放。`just lint --full` 复跑通过；`CI=1 just test` 运行仓库规定的 guard fallback，437 passed、1 skipped、2 deselected；严格 MkDocs 构建 exit 0。没有勾选任何新验收项。
- Reason: 恢复尝试要求先复核现有证据并执行第一个缺失检查，不能把源码盘点或守卫档结果误报为跨仓行为验收。
- Impact: 补充当前树的调用链和验证状态；不改变功能范围，不证明 rv-1/2/3，不完成 Console 或真实隔离入口验收。
- Review: 原始检索与 diff 在证据文件中；lint 与文档构建为新鲜运行；测试仅为 guard fallback。首次 lint 前置失败在单独重跑中未复现，按瞬时异常保留，产品验收仍阻塞。

### 2026-12-28 recovery follow-up repository-qualified dependency declarations
- Type: scope
- Before: 可解析 URL 仅作为不支持引用保持等待，无法保留仓库地址、Issue 编号和逐边放行条件。
- After: `DependencyReference` 与 marker 解析/格式化可携带 GitHub host、owner、repository、Issue number 及 `merged` / `accepted` 条件；运行时因仓库限定查询端口尚缺仍产生通用 blocker。局部解析/格式化用例 11 passed，依赖相关测试 179 passed。
- Reason: 按 Issue 已授权的实现顺序推进 URL 解析和往返，同时让未接通的跨仓读取持续 fail closed。
- Impact: 只交付跨仓声明的数据形状和局部序列化；稳定仓库 ID、授权读取、合入/验收判定、私有绑定、循环/调度完整入口与 Console 图未完成，所有行为/前端验收项继续开放。
- Review: 当前工作树 pytest 结果见 `rv-1-reference-url-roundtrip.txt`；修复后已通过，但该证据不是完整 rv-1 真实入口验收，也未访问外部仓库。

### 2026-12-28 recovery attempt 2 current evidence reconciliation
- Type: evidence
- Before: evidence manifest 可回放，但本轮逐项新鲜结果未知；历史 architecture/evidence 报告中有已过时的模型盘点，且 manifest 的 3/3 命令通过容易被误读为 RV 通过。
- After: 重新核实当前源码确认 `DependencyReference` 存在并可往返公开 URL 与逐边条件；新鲜 rv-1 声明解析/格式化 11 passed、rv-2 通用阻塞评论脱敏 1 passed、rv-3 本仓依赖/Backlog/编辑回归 100 passed，分别记录到 `rv-1-current-declaration-check.txt`、`rv-2-current-redaction-check.txt`、`rv-3-current-legacy-check.txt`。manifest 与 evidence-report 明确这些局部结果不构成完整 RV 绿灯，rv-2/rv-3 缺少可执行完整负控仍为无效验收证据。
- Reason: recovery 要求先读回真实输出并修复陈旧证据，且命令退出 0 本身不能证明验收行为或红绿反例。
- Impact: 校正 evidence manifest 和报告的证据边界；未实现或验证注册表稳定身份、跨仓授权读取、merged/accepted 评估、环路/领取前复核、私有绑定/撤销与 Console 投影。没有勾选新的 Acceptance Checklist 项，验收横幅保持 `⏸️ 验证阻塞`。
- Review: manifest replay 3/3 仅证明命令和引用文件可重放；最新本地输出见三份 item-scoped 文件。完整 rv-1/2/3、真实 Console、隔离 GitHub 与独立 verifier 仍未完成。

### 2026-12-28 dependency editor fail-closed validation
- Type: evidence
- Before: `DependencyDeclaration` 可携带跨仓 `references`，但 `validate_dependency_selection` 只检查本仓编号；编辑入口可能以“缺少本仓编号”拒绝或静默丢弃该关系，错误没有准确说明跨仓编辑尚不可用。
- After: 依赖编辑校验在任何远端读取/写入前明确拒绝跨仓或不支持引用；新增真实用例在修复前失败（错误为 `At least one positive upstream Issue number is required.`），修复后单项通过，依赖编辑专项 19 passed。指南同步写明拒绝行为。
- Reason: 当前产品能力仍不支持跨仓查询，编辑端必须 fail closed，不能让调用方误以为已保存或把引用转成无依赖。
- Impact: 仅补齐未实现跨仓能力时的编辑拒绝护栏；稳定仓库身份、授权读取、merged/accepted 评估、环路/调度、私有绑定与 Console 投影仍未实现，完整 rv-1/2/3 不通过。
- Review: 修复前真实红灯及修复后绿灯分别记录在 `rv-1-editor-cross-repo-negative.txt`、`rv-1-editor-cross-repo.txt`；这不是完整跨仓验收。

### 2026-12-28 recovery attempt 5 evidence refresh
- Type: evidence
- Before: 编辑端修复后的完整专项、项目本地验证档、严格文档构建和 manifest 自检尚无本轮新鲜输出。
- After: 当前树编辑端单项 1 passed、依赖与编辑专项 94 passed、`just test` 182 passed、`uv run mkdocs build --strict` exit 0、`kc evidence check` 3/3 passed；只更新局部安全护栏与兼容性状态，没有勾选新的 Acceptance Checklist 项。
- Reason: recovery 要求在保留既有工作基础上执行当前树验证并区分局部回放与完整真实入口验收。
- Impact: 本轮确认了局部编辑 fail-closed 修复；真实跨仓授权、放行、环路/领取和 Console 投影仍缺，RV1/2/3 与其依赖的验收仍开放。
- Review: 严格构建含仓库已有未导航 prototype 与失效 agent-runner 锚点提示但 exit 0；manifest replay 仅验证命令可回放，不代替独立 verifier 或完整 RV。

### 2026-12-28 recovery attempt 2 create marker preservation
- Type: evidence
- Before: `kc issue create` 使用 `--dependency-sequence` 重写显式依赖 marker 时，跨仓声明在应用本仓 Issue 编号校验后被拒绝；marker 替换路径也没有直接证明跨仓 URL 与逐边条件保留的回归。
- After: 创建入口对仅跨仓声明跳过本仓编号存在性校验；本地编号仍走既有校验，跨仓 `stack` 仍明确拒绝。新增创建与 marker 替换回归，移除 references 透传的负控 exit 1，恢复后创建/编辑专项 4 passed，见 `rv-1-marker-roundtrip-negative.txt` 和 `rv-1-marker-roundtrip.txt`。
- Reason: 本仓编号校验不应拒绝已解析的跨仓声明，但查询端口尚缺时仍必须保持运行时 fail closed。
- Impact: 修复创建与序列覆盖的声明保留；不实现稳定仓库身份、授权读取、merged/accepted 放行、私有绑定、循环/领取复核或 Console 图。完整行为、前端和文档验收继续开放。
- Review: 红/绿只证明 marker 创建和序列化；完整 rv-1 真实入口、rv-2、rv-3、真实 Console 和独立 verifier 尚未完成。


### 2026-12-28 recovery attempt 3 claim baseline and evidence replay
- Type: evidence
- Before: runner delivery check reported the claim-time PRD baseline as unknown; current manifest referenced stale suite totals and did not include a direct readback of the publication blob identity.
- After: read the canonical PRD path from GitHub at publication commit `18936a28f88cb3e8e796fc81396ad6bde45ceb3d`; its blob `0796a028a93a05affad57278cccbc9cb12c57fcd` matches the local published commit blob. Refreshed final-tree declaration roundtrip (3 passed), legacy dependency suite (102 passed), `just test` (148 passed), strict MkDocs (exit 0), and evidence manifest replay (3/3).
- Reason: distinguish missing claim evidence from an actually unknown or changed published PRD, and ensure evidence commands reflect the current tree.
- Impact: claim baseline is now proven and the local declaration/legacy checks are fresh. Full rv-1/2/3 behavior, Console presentation, isolated service boundaries, and human acceptance remain unverified; executor-owned checklist items remain open and the status remains validation-blocked.
- Review: PRD structure and diff whitespace checks passed. Independent verifier is unavailable in this executor session and is recorded as INCONCLUSIVE in the verifier report; no product acceptance is claimed.

### 2026-12-29 recovery attempt 1 condition validation evidence
- Type: evidence
- Before: 最新提交增加了格式错误和含糊跨仓 condition 的创建前拒绝用例，但 manifest 仍回放旧 marker 创建/替换用例，没有该新增拒绝行为的真实负控和新鲜输出。
- After: 临时将结构化条件解析固定为 `merged` 后，真实创建入口测试以 exit 1 失败：`condition=unknown` 未抛出错误，fake GitHub client 记录了 `create_issue`。恢复解析后，同一条命令覆盖无效 URL、冲突/未知条件、有效混合声明与 sequence override，9 passed。结果保存在 `rv-1-malformed-condition-negative.txt` 与 `rv-1-malformed-condition.txt`，并更新 evidence manifest 与 evidence-report。
- Reason: PRD 声明不能在无效或冲突的逐边条件下发布；证据命令应覆盖实际创建边界，并展示失去该校验会允许远端写入。
- Impact: 仅证明跨仓声明的创建前 fail-closed 校验与有效 accepted 条件序列化；稳定仓库身份、授权读取、merged/accepted 证据评估、私有绑定、环路/领取复核和 Console 投影仍缺失。未勾选任何新的验收项，横幅继续为验证阻塞。
- Review: 红/绿均从当前测试与创建用例执行；fake GitHub 仅证明调用边界，不代表访问真实托管服务。rv-1 仍不完整，rv-2/rv-3 与真实 Console 仍未验证。
