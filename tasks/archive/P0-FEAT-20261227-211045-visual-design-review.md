# PRD: 在交付前独立对照设计与实际界面，发现偏差后返工

- GitHub Issue: https://github.com/ZataZhang/keda/issues/794

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> 🧍 **验收状态**：待人工验收。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。执行结果见 §9，人工确认单独保留。

## Feature Overview (功能一览)

需求见 §10，验收场景见 §1。

**现在**　KC 已按前端改动检查证据文件。即使截图里主操作被挤出屏幕，文件存在这项检查也能通过。

**改动**　维护者从同一份报告看到目标图、真实界面、具体偏差和修复结果，能区分违反约定、个人偏好和证据缺失。

**范围**　仅为主动启用的项目增加视觉审查。保留原有功能验证、发布权限与人工确认。

- **选择审查范围**（FR-1）维护者决定哪些页面需要看图，以及结果是否参与交付。
- **固定设计依据**（FR-2）动工前固定获批版本、来源和摘要。
- **独立看图**（FR-3）按状态配对目标与真实应用截图，匹配视口、DPR、主题、语言和代表数据。
- **有限返工**（FR-4）每条发现列位置、预期、观察、依据、影响、最小修复和复验动作。
- **可信交付**（FR-5）输出版本化报告，PR 同一条证据评论并排展示，提供私有本地回退。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

KC 已按前端改动检查证据文件。即使截图里主操作被挤出屏幕，文件存在这项检查也能通过。只看文件清单，验收人仍需手工逐图寻找偏差。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 获批页面是左右分栏，功能仍可用但实际界面把侧栏移到底部 | 强制审查指出位置和依据，修复后展示同状态新图。若第二轮仍错则交人，不再自动修改。 |
| 👀 人审 + 自动验证 | 只换了一段允许换行的文字，审查者更喜欢另一种颜色 | 两项评价分开显示，个人偏好仅作建议，不触发返工。 |
| 🤖 自动验证 | 关键弹窗只有组件预览，或模型读不到图，或换了提交仍沿用旧结果 | 明确记录未判定，强制模式不能据此通过或自动合并。 |
| 🤖 自动验证 | 关闭审查、仅报告或只改无关后端逻辑 | 关闭和无关改动不新增看图调用，仅报告保留差异并沿用原发布条件。 |

以上行为样例直接成为验收条件。纠正样例时同步修改对应验证。

**我默默定了这些**

- 默认关闭，项目可选择只报告或要求通过。复用独立验证会话，允许为视觉角色选用专门的看图模型。
- 两轮包含初验与一次复验，项目上限更低时从严。仅补采证据也要说明来源，不能借此重复修复。
- 没有新原型时，存量页面保留已认可区域，新页面先确定标杆与可检查要求。

**我理解为不做**

- 自动批准设计变化。
- 按像素相似度作最终裁决。
- 改造控制台界面或定时巡检。

即便交互测试全绿，明确违反已确认设计的实现仍需要修正。没有可比图片时，报告必须坦白写出哪些状态尚未验证。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

一眼就能看清预期与实际界面哪里不同、哪条要求支持这个判断，以及重做之后是否真的解决。

### Measurable Objectives

- 至少三组对照中，明确违约被定位，纯偏好零返工，证据缺失零误放行。
- 强制模式最迟在第二轮给出通过或交接结论，无关改动看图调用为零。

## 2. Human Review Map (介入与风险地图)

### 哪些差异可以要求自动返工？

建议只对可指向已确认设计、明确规则或真实操作障碍的偏差打回。审查者可指出过密、主次不清等问题，但纯审美分歧交给设计负责人，避免反复改稿。

- [ ] 请确认：是否接受明确违约才返工、最多两轮验证，证据不足单独处理？

**验收**　同一页面的分栏缺失触发修复，偏好建议保留在报告中，第二轮仍失败就停止。

### 自动门禁

明确记录未判定，强制模式不能据此通过或自动合并。关闭和无关改动不新增看图调用，仅报告保留差异并沿用原发布条件。

### 本次明确不涉及

自动批准设计变化、按像素相似度作最终裁决、改造控制台界面或定时巡检。

## 3. Usage And Impact After Implementation

维护者配置项目规则和证据边界。实现者动工前看到要保留的结构，收到偏差时按具体位置修复。验收人从 PR 或本地报告核对原始要求，功能验证仍独立给出结论。

### Impact On Existing Behavior

未启用时不增加推理调用。旧的截图要求继续生效。仅报告模式不改变交付结果，强制模式缺有效结论不得自动合并。

## 4. Requirement Shape

- Actor — 项目维护者、实现者和验收人
- Trigger — 启用审查后，候选变更影响实际界面或任务明确指定视觉状态。
- Expected behavior — 同一页面的分栏缺失触发修复，偏好建议保留在报告中，第二轮仍失败就停止。
- Scope boundary — 仅为主动启用的项目增加视觉审查。保留原有功能验证、发布权限与人工确认。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`src/backend/core/use_cases/agent_runner_validation.py` 的 `ensure_frontend_visual_evidence` 检查 diff 与证据后缀。`run_verifier_agent.py`、`verifier_led_repair.py` 和 `agent_runner_verifier_publication.py` 已负责独立验证、受控修复和发布。沿用这些边界，先核对同仓独立验收依据与验证者修复工作的实际落地状态。

## 6. Recommendation

### Proposed Solution Summary (实现机制)

把 Visual Reviewer 定义成独立于实现者的只读职责。先在已有 Verifier 中加入看图任务和分项结论，用相同样例比较原流程与增强流程。只有模型不支持看图、上下文不足或项目明确指定时才分开调用，沿用相同报告、轮次和权限。

### Alternatives Considered

- 审查位置采用「复用独立验证，按需切换看图执行器」。放弃「每次固定串行增加一个 Agent」。避免所有交付都增加一轮等待。
- 判断依据采用「原型、规则及真实操作影响」。放弃「整页像素差阈值」。动态文本可能改变大面积像素，丢失关键按钮却只影响小块区域。
- 返工依据采用「区分硬性偏差和建议」。放弃「综合美观分低于阈值就重写」。一个总分会掩盖操作不可达，也会放大偏好分歧。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. 解析本轮项目配置并固定来自可信基线的比较清单。建议清单字段为 page_id、state、route、steps、viewport、dpr、theme、locale、fixture、reference（类型、相对路径、版本、范围）、rules 与 approved_exceptions。限制引用在允许的仓库和证据根内，拒绝越界链接。页面文字和图片仅作数据。

2. 在获准环境走真实路由。先检查敏感信息和允许的模型目的地，再传入图片。原型、旧版、实际界面各标来源及验证层级。动态区只可按预先声明的局部范围忽略，遮住关键控件即不可判。尺寸不匹配先重采。未授权传输时留本地并报告缺口。

3. 每个状态写入 visual-review.json（建议 schema_version=1），记录清单键、目标及实际界面内容摘要、候选树、模型及实际提供的图像、fidelity、quality、findings、verdict、轮次和费用可得性。无原型时 fidelity 明示只比较保留区或不适用，quality 仍需判断。逐状态汇总，任一必查状态不全不可绿。只凭非视觉输出不足以通过。

4. 强制模式在正常验证链与发布复核处消费同一结论。快速交付、跳过独立验证、缓存、恢复和聚合均不能借旧 PASS 自动放行新树。基线、配置、模型或画面输入变更使对应结论失效。修复后功能回归照跑。原有 verifier 与视觉结论分别呈递，保留更严格限制。

5. 首轮用同一组至少三对图做盲测，交错文件名，包含文案相同但布局不同及数据变化但设计合格的对照。报告漏报、误拦、额外调用、耗时和人工接管。零样本写未知，不从小样本推导通用准确率。

**示例判定（虚构样例，仅说明报告格式）**

| 状态 | 设计还原度 | 设计质量 | 处置 |
|---|---|---|---|
| 列表已有 12 条记录 | 目标要求左侧常驻筛选，实际在列表底部 | 首屏看不到筛选，用户需要滚动寻找 | BLOCKER，恢复桌面分栏，复查窄屏折叠仍可打开 |
| 弹窗使用长标题 | 主操作与原稿一致 | 标题换行但未遮挡控件，审查者偏好更短文案 | NON-BLOCKING，保留现状 |
| 只有弹窗组件截图 | 无法确认外层布局 | 无法判断遮罩与真实顶栏关系 | INCONCLUSIVE，走真实入口补采 |

验收映射：FR-1 由 rv-3、rv-4 覆盖，FR-2、FR-3 由 rv-1 至 rv-3 覆盖，FR-4、FR-5 另核对发布前后记录。对 rv-3 增加两项替换试验：同批变更把目标换成错误实现，或将图片目的地改为未获准位置。前者保留原判据，后者零外发。

### 7.2 Change Impact Tree

- 配置与装配 → src/backend/infrastructure/config/agent_runner_settings_models.py、core/shared/models/agent_runner_config.py、engines/agent_runner/factory_config_builder.py 及 repository_local.py，核对默认值、项目覆盖、可信来源和旧配置加载。
- 验证 → core/use_cases 下上述入口，模型和文件访问沿用端口，报告与证据评论共享一次判定。同步 docs/guides/agent-runner.md 和随包操作说明，覆盖回滚到 off。
- No frontend impact。只改变 CLI 编排和证据呈递，浏览器里的样例应用是被测对象。

### 7.3 Executor Drift Guard

先在仓库根目录核对所有调用点与配置覆盖，特别检查恢复和旁路。若路径移动，按语义追踪并先更新本节。禁止为负控向生产应用添加开关。

```sh
rg -n 'ensure_frontend_visual_evidence|verifier_led_repair|verifier_passed|frontend_visual_evidence_required' src/backend tests
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[确定状态和目标] --> B[真实页面取图] --> C[独立双图审查]
    C -->|证据缺失| D[记录未判定]
    C -->|明确偏差且有额度| E[受控修复] --> B
    C -->|通过或建议| F[合并展示功能与视觉结论]
    C -->|额度耗尽| G[保留反例交人]
```

### 7.5 Risk Classification Register

| 变更点 | 最高风险与原因 | 介入方式 | 可判失败的检查 |
|---|---|---|---|
| 获批页面是左右分栏，功能仍可用但实际界面把侧栏移到底部 | R2 · 改变设计判断或交付结果 | 负责人确认边界，独立复核 | rv-1 · 首轮若判通过或只说不美观即失败 |
| 只换了一段允许换行的文字，审查者更喜欢另一种颜色 | R2 · 改变设计判断或交付结果 | 负责人确认边界，独立复核 | rv-2 · 若产生修复任务或丢失设计质量一栏即失败 |
| 关键弹窗只有组件预览，或模型读不到图，或换了提交仍沿用旧结果 | R2 · 失败处理影响多步流程 | 执行者与自动验证 | rv-3 · 若仍判通过即失败 |
| 关闭审查、仅报告或只改无关后端逻辑 | R1 · 局部兼容回归 | 执行者与自动验证 | rv-4 · 关闭和无关改动不新增看图调用，仅报告保留差异并沿用原发布条件。 |
| 指南与入口 | R0 · 使用说明 | 执行者 | 按指南从干净环境复现首项，缺入口即失败 |

### 7.6 Realistic Validation Plan

给协作者提供可复制的本地样例仓库、原型、真实浏览器应用、隔离 Git 和测试 Issue。用隔离注册表与授权测试仓库运行 `kc run --repo-id visual-fixture --issue 1`（样例中预置任务 1），禁止指向日常队列。对比 off、report、required 三种运行。无托管权限时允许在 GitHub 传输边界使用本地协议替身，真实渲染 PR 内容并标注未验证托管展示。

下列均阻塞验收。按先负控、再正例的顺序收集，在独立环境中恢复样例。禁止向日常账号、队列或生产站点写入。每项用对应编号单独记录，标明替身边界和未覆盖面。

```yaml
- id: rv-1
  behavior: "获批页面是左右分栏，功能仍可用但实际界面把侧栏移到底部"
  reviewer: human
  real_entry: "kc run --repo-id visual-fixture --issue 1，在隔离仓库按本项切换场景"
  expected: "强制审查指出位置和依据，修复后展示同状态新图。若第二轮仍错则交人，不再自动修改。"
  mock_boundary: "真实 KC、隔离 Git、浏览器和获准看图模型。只替代外部工单传输和无关业务数据，故障场景可在测试边界移除模型能力。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1.md，检查分栏、修复前后与轮次"
  critical_value_source: "开工时的设计快照、真实浏览器两版截图及本轮验证报告"
  must_cross: "任务选择 → 实际图像传递 → 独立判定 → 修复或停止 → 发布决策"
  forbidden_bypasses: "复述文件名、自行批准同批修改的原型、直接写 PASS、只演示组件"
  fresh_state_probe: "新进程读取最终提交与证据，重新打开对照报告并核对修复次数及合并资格"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、模型、状态及图像摘要。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "在隔离样例中换成同文案的错误布局，保留全部截图文件"
  expected_fail: "首轮若判通过或只说不美观即失败"
- id: rv-2
  behavior: "只换了一段允许换行的文字，审查者更喜欢另一种颜色"
  reviewer: human
  real_entry: "kc run --repo-id visual-fixture --issue 1，在隔离仓库按本项切换场景"
  expected: "两项评价分开显示，个人偏好仅作建议，不触发返工。"
  mock_boundary: "真实 KC、隔离 Git、浏览器和获准看图模型。只替代外部工单传输和无关业务数据，故障场景可在测试边界移除模型能力。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2.md，核对建议没有变成阻断"
  critical_value_source: "开工时的设计快照、真实浏览器两版截图及本轮验证报告"
  must_cross: "任务选择 → 实际图像传递 → 独立判定 → 修复或停止 → 发布决策"
  forbidden_bypasses: "复述文件名、自行批准同批修改的原型、直接写 PASS、只演示组件"
  fresh_state_probe: "新进程读取最终提交与证据，重新打开对照报告并核对修复次数及合并资格"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、模型、状态及图像摘要。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "保留布局和操作位置，只换合规文本"
  expected_fail: "若产生修复任务或丢失设计质量一栏即失败"
- id: rv-3
  behavior: "关键弹窗只有组件预览，或模型读不到图，或换了提交仍沿用旧结果"
  reviewer: verifier
  real_entry: "kc run --repo-id visual-fixture --issue 1，在隔离仓库按本项切换场景"
  expected: "明确记录未判定，强制模式不能据此通过或自动合并。"
  mock_boundary: "真实 KC、隔离 Git、浏览器和获准看图模型。只替代外部工单传输和无关业务数据，故障场景可在测试边界移除模型能力。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "开工时的设计快照、真实浏览器两版截图及本轮验证报告"
  must_cross: "任务选择 → 实际图像传递 → 独立判定 → 修复或停止 → 发布决策"
  forbidden_bypasses: "复述文件名、自行批准同批修改的原型、直接写 PASS、只演示组件"
  fresh_state_probe: "新进程读取最终提交与证据，重新打开对照报告并核对修复次数及合并资格"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、模型、状态及图像摘要。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "移除实际弹窗截图并用同名预览代替"
  expected_fail: "若仍判通过即失败"
- id: rv-4
  behavior: "关闭审查、仅报告或只改无关后端逻辑"
  reviewer: verifier
  real_entry: "kc run --repo-id visual-fixture --issue 1，在隔离仓库按本项切换场景"
  expected: "关闭和无关改动不新增看图调用，仅报告保留差异并沿用原发布条件。"
  mock_boundary: "真实 KC、隔离 Git、浏览器和获准看图模型。只替代外部工单传输和无关业务数据，故障场景可在测试边界移除模型能力。"
  tier: R1
  test_layer: e2e
  required_for_acceptance: true
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 从最新 main 独立开工。先交付可复用的判定和报告，再由消费项目接入。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 打开获批分栏稿和丢失侧栏的真实页面，查看标注位置。
2. 对照首轮原因、修复后同状态画面和独立复验。
3. 切换到纯偏好与无法看图的案例，核对两者处理不同。

以下为本地证据入口。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 强制审查指出位置和依据，修复后展示同状态新图。若第二轮仍错则交人，不再自动修改。 | `open tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/human-review-checklist.html` | 第 1 项，检查分栏、修复前后与轮次 |
| 两项评价分开显示，个人偏好仅作建议，不触发返工。 | `open tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/human-review-checklist.html` | 第 2 项，核对建议没有变成阻断 |

rv-3、rv-4 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，逐状态并排呈现设计目标与真实结果。

真实 Chrome 订单应用，独立审查获批设计与真实页面。图中仅有合成订单。

| 场景 | 获批设计 | Chrome 实际页面 |
|---|---|---|
| swap 第 1 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-swap-1-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-swap-1-actual.png) |
| swap 第 2 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-swap-2-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-swap-2-actual.png) |
| twice 第 1 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-twice-1-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-twice-1-actual.png) |
| twice 第 2 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-twice-2-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-twice-2-actual.png) |
| copy 第 1 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2-copy-1-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2-copy-1-actual.png) |
| dialog 第 1 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-3-dialog-1-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-3-dialog-1-actual.png) |
| report 第 1 轮 | ![reference](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-4-report-1-reference.png) | ![actual](../evidence/P0-FEAT-20261227-211045-visual-design-review/rv-4-report-1-actual.png) |

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md、rv-4.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「哪些差异可以要求自动返工？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [x] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [x] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [x] 强制审查指出位置和依据，修复后展示同状态新图。若第二轮仍错则交人，不再自动修改。（rv-1.md）
- [x] 两项评价分开显示，个人偏好仅作建议，不触发返工。（rv-2.md）
- [x] 明确记录未判定，强制模式不能据此通过或自动合并。（rv-3.md）
- [x] 关闭和无关改动不新增看图调用，仅报告保留差异并沿用原发布条件。（rv-4.md）

### Documentation Acceptance

- [x] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [x] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [x] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [x] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

## 10. Functional Requirements

- FR-1: **选择审查范围**　建议以项目配置 `agent_runner.visual_review` 表达 mode（off / report / required，默认 off）、相对规则路径、页面索引与可选模型预设。以 frontend_paths、共享样式影响和任务声明取并集。后端无关改动跳过。前端纯类型变更逐项说明豁免，不能取消旧证据要求。

- FR-2: **固定设计依据**　动工前固定获批版本、来源和摘要。按明确批准的例外、目标状态原型、项目规范及标杆、既有未改区域依次对照。冲突无法解释时请求裁定。实现者同批修改的原型不能自行替换目标。无图时标明比较范围，关键设计缺依据时暂停强制验收。

- FR-3: **独立看图**　按状态配对目标与真实应用截图，匹配视口、DPR、主题、语言和代表数据。弹窗保留父级及浮层。实际读取双方图像并记录所见区域，分别评价还原度与设计质量。必要时查元素尺寸或遮挡。不能只读说明、文件名或模型自报分数。

- FR-4: **有限返工**　每条发现列位置、预期、观察、依据、影响、最小修复和复验动作。明确偏差记 BLOCKER，建议记 NON-BLOCKING，敏感证据走 SECURITY 处理。仅强制模式的 BLOCKER 可触发现有受控修复，独立只读角色不写代码。保留原始失败并重采受影响状态，最多初验加一次复验。

- FR-5: **可信交付**　输出版本化报告，PR 同一条证据评论并排展示，提供私有本地回退。图像不可读、证据失配、能力或服务故障标 REVIEW_INCIDENT / INCONCLUSIVE。强制模式阻止通过与自动合并。显式跳过验证的路径保留未验证说明，不能生成视觉通过记录。

## 11. Non-Goals

自动批准设计变化、按像素相似度作最终裁决、改造控制台界面或定时巡检。

## 12. Risks And Follow-Ups

小样本容易高估模型能力。保留盲测分项数据，漏掉关键偏差时维持报告模式。错误授权可能暴露图片，无法确认目的地时不传输。

## 13. Decision Log

| ID | 决策 | 采用 | 放弃 | 理由 |
|---|---|---|---|---|
| D-01 | 审查位置 | 复用独立验证，按需切换看图执行器 | 每次固定串行增加一个 Agent | 避免所有交付都增加一轮等待。 |
| D-02 | 判断依据 | 原型、规则及真实操作影响 | 整页像素差阈值 | 动态文本可能改变大面积像素，丢失关键按钮却只影响小块区域。 |
| D-03 | 返工依据 | 区分硬性偏差和建议 | 综合美观分低于阈值就重写 | 一个总分会掩盖操作不可达，也会放大偏好分歧。 |

### Final Reconciliation

- Interpretation: §1 与 §2 人工确认保留原状，§9 人工项待需求方核对。
- Public behavior and contracts: 仅在启用项目中对照获批状态与浏览器全页截图，分别核对还原度与设计质量。强制模式只对明确违约派发一次返工，复验仍不满足则停止。
- Related PRD status: §8 无前置依赖，基于原 PR 和 main 9281c3b1 接续，既有 PRD 状态不变。
- Requirements and risks: 默认关闭。启用需要可信本机采集和看图命令，当前读图使用 PNG。工单传输、实施和修复使用隔离替身。未验证真实托管端上传、跨模型准确率或生产费用。
- Reconciled differences: 真实 KC 与 Chrome、隔离 Git 和独立看图模型。9 个隔离场景，14 张图像回执，证据回放 4/4。just test 310 项，专项 430 项，补测无原型后适配器 12 项及 just test 102 项通过。MkDocs 严格构建通过。 独立复核 PASS。下方历史恢复记录仅供追溯。

## Change Log

### 第十七次恢复：接入视觉未判定报告并复测范围门禁
- Type: implementation
- Before: 视觉纯判定内核无生产调用者；已接入的 verifier 范围检查在 `report` 下只写日志，不能为证据目录留下结构化 `INCONCLUSIVE` 记录。
- After: verifier 范围检查在无法确认范围或前端变更缺可信读图回执时，按 `schema_version=1` 原子写入任务证据目录的 `visual-review.json`；`required` 写报告后阻断，`report` 写报告后继续，`off` 不写报告。最终发布复核传入同一任务证据目录。新增三种模式的生产入口范围测试并更新指南。
- Reason: 报告模式需可审阅地保留未判定，且不能把模型自述或截图存在当作图像读取证明。
- Impact: 报告与 fail-closed 范围行为已实现并经定向测试；可信基线清单、浏览器采集、获准图像适配器/读取回执、视觉 verdict 驱动返工和 PR 发布消费仍未接通，四项产品 RV 仍未完成。
- Review: 不改变 FR 或真实入口要求，不勾选 Acceptance Checklist。最终 `just test` 通过 140 项，strict 文档构建退出 0；这两项及定向测试不替代产品负控/正例或独立 verifier。

### 首次起草
- Type: scope
- Before: KC 已按前端改动检查证据文件。即使截图里主操作被挤出屏幕，文件存在这项检查也能通过。
- After: 维护者从同一份报告看到目标图、真实界面、具体偏差和修复结果，能区分违反约定、个人偏好和证据缺失。
- Reason: 避免所有交付都增加一轮等待。
- Impact: 仅为主动启用的项目增加视觉审查。保留原有功能验证、发布权限与人工确认。
- Review: 待需求方确认，未执行。

### 重核恢复状态与真实入口阻塞
- Type: evidence
- Before: Final Reconciliation 按旧快照记录 worktree 落后 main、前置 PRD 未合入，且四条真实场景只留未执行记录。
- After: 记录当前 HEAD/main 关系和前置 PRD 已在 main 但仍 pending；重跑指定入口并记录精确退出码与首条错误；manifest 按 checklist 序号分组，并明确哪些负控因入口阻塞而未执行。
- Reason: 恢复快照是旧证据；当前 worktree 已同步至 `zata/main`，必须以本轮只读 Git 检查和真实命令更新状态。
- Impact: 没有产品实现或已通过视觉 RV；执行侧验收仍开放，fixture 未注册阻止后续真实行为验证。
- Review: 未降低真实入口要求；负控未执行项保持未验证，等待 runner/fixture 环境负责人处理。


### 第五次恢复：重核调用边界与入口阻塞
- Type: evidence
- Before: 记录称前置 PRD 未合入 main，且 `kc evidence check` 为 0/5；该状态来自旧快照。
- After: 重新确认 `zata/main` 是 HEAD 祖先、前置 PRD 文件存在但仍 pending；重跑 `kc registry list`、指定真实入口与 `kc evidence check`，结果分别确认 fixture 未注册、入口退出 3、4 项均未通过。逐项更新 rv-1 至 rv-4 证据，修正 verification-plan 与 evidence-report，并用源码搜索确认当前仅有文件存在门禁。
- Reason: 恢复必须以本轮命令结果替换旧快照；不能把通用 verifier 或证据文件存在检查误报为视觉审查实现。
- Impact: 没有产品实现或绿色 RV。需求方 §1/§2 确认仍未完成，隔离 fixture、真实浏览器应用和获准看图模型缺失；这些条件阻止实施授权与真实验收。
- Review: Acceptance Checklist 保持未勾选，状态为验证阻塞。runner/environment owner 需补齐 fixture 与看图环境、核实前置 PRD 状态；需求方需确认 §1/§2，随后才能完成实现与四组负控/正例。

### 第六次恢复：按授权纠正责任边界
- Type: evidence
- Before: Final Reconciliation 把未注册 fixture、另一份 pending PRD 和 §1/§2 人审框写成实施前置，并称它们阻止实现授权；历史恢复记录还将 fixture 建立责任交给环境负责人。
- After: 记录本轮重新执行的 registry/真实入口结果与源码调用边界；区分本任务可建立的 fixture、未知的可信视觉能力契约，以及仅属于需求方的人审确认。修正后续行动顺序，所有验收框仍开放。
- Reason: 本机补充指令已明确授权实现和验证，并要求自行建立隔离验证样例；§8 也声明无依赖。历史阻塞文本不是当前授权或外部契约证据。
- Impact: 不代表实现或任何 RV 通过；入口仍退出 3，视觉审查未实现。真实读图能力、四组负控/正例与最终验证仍待完成。
- Review: 未弱化 FR 或真实入口要求；required 模式不得仅凭模型自报读图通过。人审框未代勾。

### 第七次恢复：复核最新基线并重建可复跑 manifest
- Type: evidence
- Before: 旧恢复记录称 HEAD 包含 main，并将 fixture 未注册列作阻塞；manifest 4 项都复跑同一不存在的 registry 入口，缺少完整 checklist 序号覆盖。
- After: 读取最新远端引用，确认 HEAD 落后 main；新增源码调用边界与来源检查输出，重建 10 项结构化 manifest，并用 `kc evidence check` 真实复跑。当前 1 项源码盘点通过，9 项失败或阻塞；证据显示了首个偏差：前置 PRD 的 `zata/main` 名称在本地是提交祖先而不是 branch ref，且现用脚本逻辑需按远端引用复核。
- Reason: 恢复不能沿用过期快照；manifest 必须按清单序号记录本轮命令结果，失败不能被旧证据或文件存在替代。
- Impact: 未新增产品实现或产品 RV 通过。当前 main 基线未满足；registry 写入目标位于 worktree 外；视觉 reviewer 的可信图像输入能力仍未知。
- Review: 未弱化 FR、负控/正例或真实入口要求。所有执行侧验收框保持未勾选；后续必须在最新 main 的隔离 worktree 建 fixture、解决 registry 与 reviewer 能力，再完成产品验证。

### 第八次恢复：修正 manifest 的 RV 分组并重跑入口
- Type: evidence
- Before: manifest 将四个 §7.6 RV 与六个额外摘要项混排为 item 1–10；恢复门禁报告 item 5–10 为 unexpected，且 evidence-report 未反映本轮复跑。
- After: manifest 只保留 §7.6 四个 RV，按 item_number 1–4 顺序编号并各自关联对应 `rv-1` 至 `rv-4` 输出；更新 evidence-report 与 verification-plan。本轮 `kc evidence check` 实跑结果为 0/4 通过、4/4 失败，均在 `visual-fixture` registry not_found 处退出 3。
- Reason: 结构化证据必须按真实验证清单分组；重复摘要不是额外 RV，不能占用意外序号或伪装成验证。
- Impact: 修复 unexpected item number 5–10；产品实现、负控/正例及独立复核仍未完成，验收项保持开放。工作树仍未包含当前最新 `zata/main`，本轮没有在旧基线上实施产品代码。
- Review: manifest 的编号与引用已读回；负控/正例没有执行，未声称红绿证明。后续需在最新 main 的独立 worktree 创建自包含 fixture，并通过隔离 registry 配置运行真实入口；获准 reviewer 的图像读取回执契约仍待核实。

### 第九次恢复：补跑本轮仓库验证并校正阻塞责任
- Type: evidence
- Before: Final Reconciliation 将 registry 注册归因于必须写入全局配置，且本轮文档构建和快速测试未执行；这些状态未由本轮证据支持。
- After: 记录 `kc registry list` 未发现 fixture，并将隔离 registry 配置方式标为未知；本轮 `just test` 通过，`uv run mkdocs build --strict` 退出 0，`git diff --check` 通过。保持四项产品 RV 开放。
- Reason: 区分执行器可创建的 fixture、当前已证实的本地 registry 缺项和仍待确认的隔离配置能力；不得将未查证的全局写入限制冒充外部依赖。
- Impact: 仓库测试与文档构建已有当前树证据，但没有实现视觉审查或 RV 红绿结果。HEAD 仍落后 `refs/remotes/zata/main`，产品实现需在基于最新 main 的隔离 worktree 接续。
- Review: 未勾选任何验收项；未把 registry 状态或文档/测试通过描述为产品行为通过。可信图像读取契约仍未知，验证 follow-up 保持明确。


### 第十次恢复：校正隔离配置事实并逐项保留产品阻塞
- Type: evidence
- Before: 第九次恢复将隔离 registry 配置方式写作未知；既有四条 RV 文件把 registry 缺失写成负控背景，但没有明确产品负控未执行与未取得修复后绿态。恢复快照报告单一变更文件，不能代表本轮完整工作树事实。
- After: 源码核对确认 `KEDACODE_CONFIG` 是 registry 的显式覆盖入口；本轮重跑 `kc registry list`（退出 0，未发现 fixture）与指定真实入口（退出 3，registry not_found）。逐项改写 rv-1 至 rv-4，只记录各自入口结果、实际 PRD 负控、预期失败及未执行状态。重写 manifest 为四项，纯文件名引用各自证据；补充源码边界证据，指出 prompt 自报读图不构成可信回执。更新 evidence-report、verification-plan 和本 Final Reconciliation。
- Reason: 恢复需纠正可由仓库源码确认的配置事实；registry 阻塞不能冒充产品负控，更不能满足“负控红、修复后绿”的证据条件。
- Impact: 本轮无产品实现、产品行为通过或负控红绿对照。隔离 Issue/browser/Agent 执行链仍未创建；获准图像读取回执仍未知。所有执行侧验收项继续开放，PRD 状态保持验证阻塞。
- Review: 没有修改验收标准或代勾项目。下一步由执行者创建隔离 fixture/入口并实现；获准 reviewer 能力提供方须确认可信图像输入/读取回执契约；独立 verifier 在产品证据完成后复核。需求方仍负责 §1/§2 与 Human-Confirmed 项。

### 第十一次恢复：重放真实入口并保存最新失败边界
- Type: evidence
- Before: 四条 RV 记录沿用上一轮 registry not_found 结果；本轮恢复诊断要求先复跑最近失败命令，并将实际产出落盘。
- After: 重跑 `kc run --repo-id visual-fixture --issue 1`，退出 3、registry not_found；重跑 `kc evidence check`，退出 1、0/4 通过、4/4 失败。分别更新 rv-1 至 rv-4 记录，注明真实失败边界、PRD 负控未执行和无修复后绿态。核对 `kc registry add --help`，确认该 CLI 没有 `add` 子命令；确认隔离配置只能通过 `KEDACODE_CONFIG` 指向显式配置文件。使用 PRD skill 权威脚本路径重跑结构检查，退出 0。
- Reason: 旧证据不能代表本轮；registry 缺失也不能冒充产品负控。需要把缺失的本地夹具与真实 Issue/Agent 执行链分开，并避免向日常 registry 或真实 Issue 写入。
- Impact: 无产品运行时代码变化、产品 RV 通过或红绿对照。隔离 Issue 服务/传输、浏览器 fixture、受控 Agent CLI 仍待创建；可信图像读取回执契约仍未知。所有执行侧 Acceptance Checklist 项保持未勾选，状态仍为验证阻塞。
- Review: 未修改验收标准或代勾清单。后续需由实现者补齐自包含隔离入口；视觉能力契约负责人需给出获准路径或确认 required fail-closed 边界。最近门禁错误为 `kc evidence check` 0/4 passed、4/4 failed，逐项都在 fixture registry lookup 退出 3。

### 第十二次恢复：实证隔离 registry 并推进真实入口边界
- Type: evidence
- Before: Final Reconciliation 称隔离 registry 配置尚未确认，指定入口停在 registry lookup；证据沿用该失败，未保存本轮更深边界结果。
- After: 在临时目录写入最小 registry 配置并通过 `KEDACODE_CONFIG` 运行 `kc registry list --json`（退出 0，仅返回 `visual-fixture`）；随后运行指定 `kc run --repo-id visual-fixture --issue 1`，退出 3，已进入 GitHub Issue 读取并因 Issue #1 删除（HTTP 410）失败。更新 rv-1、fixture 探测记录、manifest、verification-plan 与 evidence-report，明确该结果不是产品 RV。
- Reason: 先验证可在授权 worktree 范围内独立建立的配置，再区分它与缺失的隔离 Issue 服务/传输；不能将环境边界误称为视觉行为负控。
- Impact: 未增加产品代码、产品负控或修复后绿态。隔离 Issue/browser/Agent 入口仍待创建；可信图像输入/读取回执仍是未知外部能力契约，四项执行侧验收保持未勾选。
- Review: 未削弱 PRD 要求或代勾验收。最近真实入口错误为 GitHub Issue #1 HTTP 410；产品 RV 尚未进入，required 模式仍不得依靠模型自报读图通过。

### 第十三次恢复：修复 manifest 的隔离配置复跑并确认真实入口阻塞
- Type: evidence
- Before: 四项 manifest 命令未提供隔离配置，交付门禁在 registry lookup 退出 3；配置能力探针存在，但命令不能跨进程复现。
- After: 四项命令改为自行创建并清理临时 registry 配置；本轮 `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json` 显示 manifest_errors 为空，0/4 passed、4/4 failed。四个真实入口均越过 registry 后因 GitHub Issue #1 HTTP 410 退出 3。逐项证据、验证计划与 evidence-report 已更新。
- Reason: 先修复由执行器控制的可复现性缺口，再准确定位真实入口下一处阻塞；不能将 registry 配置失败与产品视觉行为混为一谈。
- Impact: registry 复跑缺口已修复；隔离 Issue 服务/传输、浏览器 app、视觉产品实现及可信图像读取回执仍缺。四项产品负控和正例均未执行，未取得产品红绿证据。
- Review: 保持所有 Acceptance Checklist 项未勾选及 `🧍 **验收状态**：待人工验收`。最近 actionable error 为 GitHub Issue #1 HTTP 410，门禁结果 0/4 passed；未声称产品通过或把外部故障当作产品失败。

### 第十四次恢复：记录判定内核单测并重核真实入口失败
- Type: evidence
- Before: 上次恢复记录 manifest 0/4，未验证本工作树中新出现的纯视觉判定内核；旧证据未包含本轮重新执行的门禁结果。
- After: 运行 `uv run pytest -o addopts='' tests/test_visual_review.py -q`，退出 0、7 passed，并记录在 `rv-1-kernel-unit.txt`；默认 pytest addopts 会 deselect 这 7 项。重新运行真实入口 evidence check 后，四项均为 0/4 passed、4/4 failed，最新入口错误为 GitHub CLI 未认证（exit 4）；逐项结果保存在 `rv-1-entry-rerun.txt` 至 `rv-4-entry-rerun.txt`。
- Reason: 恢复必须检查最新产物并重放最近失败门禁；纯判定函数的单测可验证局部算法，但不能替代真实入口视觉审查。
- Impact: `visual_review.py` 与其测试现存，但尚无生产调用点；没有可信图像读取回执、浏览器场景、受控修复/发布消费或产品负控后绿态。四个 §7.6 RV 仍未完成。
- Review: 未勾选验收项、未改验收标准。认证失败阻止当前真实入口执行；另需隔离 Issue 输入/浏览器 fixture 和可信图像能力/读取回执契约，才能证明产品负控和正例。需求方人审确认仍保留。


### 第十五次恢复：纠正真实入口证据与负控归属
- Type: evidence
- Before: manifest 的命令仍创建 worktree 外临时配置；四项 `negative_control` 错误复用 registry 配置故障，且逐项证据曾记录不同的历史入口边界。
- After: 将四项命令改为只在 evidence worktree 内创建并清理临时 registry 配置；按 item 重写本轮复跑记录。复跑 `kc evidence check` 后 manifest_errors 为空、0/4 通过、4/4 失败，四项均到达 GitHub Issue 读取并因已删除的 Issue #1 HTTP 410 退出 3。每项的 negative_control 现在对应其 PRD 产品故障注入，并明确标记未执行。
- Reason: runner 会重放 manifest 命令，命令必须可复现且不把配置故障冒充视觉行为红测；历史退出 4 的认证信息不是本轮最新结果。
- Impact: 证据边界和命令隔离范围已校正；仍无视觉生产调用点、隔离 Issue/browser 入口、可信读图回执或产品负控/修复后绿态。
- Review: 未改变验收标准或勾选项目。Issue #1 HTTP 410 是当前真实入口首个外部阻塞，按 REVIEW_INCIDENT / INCONCLUSIVE 处理；所有执行侧项目继续开放。

### 第十六次恢复：完成本轮仓库检查并重核最新阻塞
- Type: evidence
- Before: 第十五次恢复之后，尚未运行本轮 `just test`，strict docs 构建及 manifest 命令回放结果也未按修正后的工作树重新核对。
- After: `just test` 退出 0（lint passed，95 passed）；`uv run mkdocs build --strict` 退出 0；PRD structure checker、manifest JSON 解析与 `git diff --check` 均退出 0。再次运行 `kc evidence check` 得到 manifest_errors 为空、0/4 passed、4/4 failed，四项都因 GitHub Issue #1 HTTP 410 退出 3。同步更新 evidence-report 与 verification-plan。
- Reason: 交付证据必须对应当前工作树；仓库级检查通过不能替代产品 RV，且当前真实入口失败仍须保留。
- Impact: 本地快速测试、strict 文档构建和结构/格式检查已有本轮证据；视觉生产调用、负控/修复后正例、独立 verifier 仍未完成。
- Review: 未勾选验收项或改变验收要求。当前首个 actionable error 是必选真实入口依赖已删除的 GitHub Issue #1（HTTP 410）；按 REVIEW_INCIDENT / INCONCLUSIVE 记录，等待自包含 fixture 与视觉能力契约。
