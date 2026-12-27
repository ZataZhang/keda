# PRD: 在交付前独立对照设计与实际界面，发现偏差后返工

- GitHub Issue: https://github.com/ZataZhang/keda/issues/794

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。以下案例描述预期，尚未执行。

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

以下为实施后应交付的本地入口，当前尚未生成。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 强制审查指出位置和依据，修复后展示同状态新图。若第二轮仍错则交人，不再自动修改。 | `open tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/human-review-checklist.html` | 第 1 项，检查分栏、修复前后与轮次 |
| 两项评价分开显示，个人偏好仅作建议，不触发返工。 | `open tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/human-review-checklist.html` | 第 2 项，核对建议没有变成阻断 |

rv-3、rv-4 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，逐状态并排呈现设计目标与真实结果。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md、rv-4.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「哪些差异可以要求自动返工？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [ ] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [ ] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [ ] 强制审查指出位置和依据，修复后展示同状态新图。若第二轮仍错则交人，不再自动修改。（rv-1.md）
- [ ] 两项评价分开显示，个人偏好仅作建议，不触发返工。（rv-2.md）
- [ ] 明确记录未判定，强制模式不能据此通过或自动合并。（rv-3.md）
- [ ] 关闭和无关改动不新增看图调用，仅报告保留差异并沿用原发布条件。（rv-4.md）

### Documentation Acceptance

- [ ] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [ ] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [ ] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [ ] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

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

- Interpretation: 待实施后回核 §1 与 §2。
- Public behavior and contracts: 待核实际入口、兼容与失败分支。
- Related PRD status: 待核 §8 的实际交付记录。
- Requirements and risks: 待核 §10、风险、决策及功能一览。

## Change Log

### 首次起草
- Type: scope
- Before: KC 已按前端改动检查证据文件。即使截图里主操作被挤出屏幕，文件存在这项检查也能通过。
- After: 维护者从同一份报告看到目标图、真实界面、具体偏差和修复结果，能区分违反约定、个人偏好和证据缺失。
- Reason: 避免所有交付都增加一轮等待。
- Impact: 仅为主动启用的项目增加视觉审查。保留原有功能验证、发布权限与人工确认。
- Review: 待需求方确认，未执行。
