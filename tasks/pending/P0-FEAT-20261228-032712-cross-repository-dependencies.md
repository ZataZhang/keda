# PRD: 跨仓库交付依赖、验收放行与 Console 依赖图

- GitHub Issue: https://github.com/ZataZhang/keda/issues/798

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> ⏸️ **验收状态**：验证阻塞。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。以下案例描述预期，尚未执行。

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

以下为实施后应交付的本地入口，当前尚未生成。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。 | `open tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/human-review-checklist.html` | 第 1 项，查看两个来源和启动次数 |
| 仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。 | `open tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/human-review-checklist.html` | 第 2 项，查看受限占位和公开正文 |

rv-3 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，前端逐状态并排呈现设计目标与真实结果。CLI 与后台结果提供可读的脱敏记录。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「什么结果足以允许另一个仓库开始工作？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [ ] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [ ] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [ ] 图中两条边分开显示，关闭或只合入不够，指定版本被确认后下游仅启动一次。（rv-1.md）
- [ ] 仅显示受限等待，不泄露来源。恢复授权并核实后才能继续。（rv-2.md）
- [ ] 环路被拒绝，未知结果等待且不占用执行槽，普通任务照常运行。（rv-3.md）

### Frontend Acceptance

- [ ] 通过真实 Console 的列表、依赖图和任务详情复核同号分离、脱敏、窄屏与阻塞更新，附目标与实现配对证据（rv-1.md、rv-2.md）。

### Documentation Acceptance

- [ ] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [ ] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [ ] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [ ] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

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

- Interpretation: 待实施后回核 §1 与 §2。
- Public behavior and contracts: 待核实际入口、兼容与失败分支。
- Related PRD status: 待核 §8 的实际交付记录。
- Requirements and risks: 待核 §10、风险、决策及功能一览。
- Validation blocker: 当前实现仍只保存本仓 Issue 编号；跨仓身份、merged/accepted 逐边条件、私有绑定与 Console 跨仓投影均未实现。rv-1 的 URL 解析负控实际失败；现有 97 个依赖相关测试只证明旧单仓路径通过，不能证明本 PRD 行为。外部托管服务凭据/沙箱是否可用仍未知。
- Validation follow-up: 先完成跨仓声明、可靠放行与隐私边界的生产调用链，再完成真实 Console 和隔离仓库 rv-1/rv-2 正反例、rv-3 限流/环路负控；最后在最终树重采证据，运行 `just test` 与 `uv run mkdocs build --strict`，由独立 verifier 复核后再按 checklist 归档条件处理。

## Change Log

### 2026-12-28 recovery status
- Type: status
- Before: 验收状态为未开工，尚无验证阻塞说明。
- After: 验收状态为验证阻塞；Final Reconciliation 记录了已复现的跨仓 URL 解析缺口、未实现的调用链范围、外部环境未知项与具体补验顺序。
- Reason: 恢复检查确认工作树没有产品实现，且 URL 解析负控失败；不能把旧单仓测试通过当作本 PRD 验收通过。
- Impact: 所有执行侧 Acceptance Checklist 项保持未勾选；人类确认项也保持未勾选。归档/验证/人工验收仍由对应门禁决定。
- Review: 执行状态记录，未替代产品实现、独立验证或人工确认。

### 首次起草
- Type: scope
- Before: 现有依赖编辑接收本仓 Issue 编号。两个项目都存在第 17 号任务时，数字本身不能说明要等待哪一个。
- After: 一次排好多个仓库的任务。看板展示谁在等谁、等待什么、何时核实，满足指定条件后自动参加正常调度。
- Reason: 同号与重命名不能改变所等任务。
- Impact: 首版支持已注册 GitHub 仓库。保留旧单仓依赖语义，跨仓只支持等待合入或验收。
- Review: 需求方向已确认，具体选择与最终验收保持未勾选。
