# PRD: 用 KC Loop 定期发现存量页面的设计退化

- GitHub Issue: https://github.com/ZataZhang/keda/issues/795

> ⛔ **交付前置**：等待 P0-FEAT-20261227-211045-visual-design-review 合入并完成 visual-review-integration 试点评估，避免把尚未验证的误报批量发出。以 §8 Delivery Dependencies 为准。

> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。以下案例描述预期，尚未执行。

## Feature Overview (功能一览)

需求见 §10，验收场景见 §1。

**现在**　普通定时任务可以创建 Issue，但一次巡检可能没有问题，也可能连续多次发现同一个问题。按运行次数发单会淹没待处理事项。

**改动**　维护者按预算轮查已认可页面，仅在发现新偏差时收到有图、有复现步骤的待评估事项，能忽略例外或更换基准。

**范围**　只读巡检，默认仅生成本地报告。明确授权后才向指定仓库发单，任何模式都不直接排队修复。

- **定时与预算**（FR-1）复用 Loop 的注册、预览、立即执行、暂停和调度。
- **识别退化**（FR-2）复用上游清单与报告，比较当前实际界面、获认可版本及同类页面。
- **处置和去重**（FR-3）按稳定问题身份与历史对账，支持人工忽略、到期、撤销和有来源的基准更新。
- **受控发布**（FR-4）本地报告默认开启，外发默认关闭。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

普通定时任务可以创建 Issue，但一次巡检可能没有问题，也可能连续多次发现同一个问题。按运行次数发单会淹没待处理事项。多次小改动也可能慢慢偏离最初认可的页面，单次变更检查难以发现这种积累。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 允许向测试仓库发单，同一主按钮遮挡连续出现两次，首次写入后连接中断 | 对账后仅有一条附受控对照图的待评估事项，无自动派工。健康页、有效忽略和未授权项目均不发单。 |
| 👀 人审 + 自动验证 | 负责人限期忽略一处差异，之后到期并批准新的参考版本 | 只在指定范围和期限内忽略，到期重新检查。新旧依据可追踪，未获认可的最新截图不覆盖基准。 |
| 🤖 自动验证 | 预览配方后按单次调用预算巡检三个状态，其中一个页面登录失败 | 预览无副作用。实际运行遵守预算，缺失状态不判恢复，重启后下一轮继续剩余页面。 |
| 🤖 自动验证 | 继续运行原有普通配方 | 原有调度和发单行为不变，不加载巡检图片。 |

以上行为样例直接成为验收条件。纠正样例时同步修改对应验证。

**我默默定了这些**

- 首版按项目指定的页面和状态轮换，不自动爬全站。
- 默认建议每周最多三个页面、六个状态、六次看图调用、十五分钟，项目可调低或显式调高。
- 首版仅允许一个指定调度者向同一目标仓库发单，无法确认唯一写入者时只报告。

**我理解为不做**

- 自动修复。
- 自动重开已关闭事项。
- 未经批准刷新基准。
- 跨站抓取和训练审美模型。

巡检的产出是本轮检查结果。只有新问题、足够的证据和明确的发单授权同时具备，才允许在指定仓库创建待评估事项。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

每轮知道哪些页面查过、哪些跳过、哪些问题已有人处理。一次网络超时不会带来一串重复工单。

### Measurable Objectives

- 同一问题跨重复触发和进程重启至多一单，无权发布时远端写入为零。
- 每轮看图调用不超预算，未检查到的状态不会被记为已恢复。

## 2. Human Review Map (介入与风险地图)

### 什么时候可以自动发单和替换基准？

建议默认只看本地结果。项目负责人单独授权仓库后才允许发单，新单不自动开工。忽略仅限指定范围和期限，正式更新目标需要明确认可，避免系统把退化当成新标准。

- [ ] 请确认：是否同意分开发单与修复权限，保留人工例外和基准批准权？

**验收**　连续两次看到相同偏差只有一条待评估事项，未授权、健康页及有效忽略均不发单。

### 自动门禁

预览无副作用。实际运行遵守预算，缺失状态不判恢复，重启后下一轮继续剩余页面。原有调度和发单行为不变，不加载巡检图片。

### 本次明确不涉及

自动修复、自动重开已关闭事项、未经批准刷新基准、跨站抓取和训练审美模型。

## 3. Usage And Impact After Implementation

维护者选择页面、环境、周期、预算与发布范围，先预览再注册。设计负责人看基准与实际界面，选择保留问题、限期忽略或确认新基准。开发者只在后续明确派工后处理。

### Impact On Existing Behavior

已有 issue 与 prd 配方继续按原语义执行。关闭巡检保留历史和未处理事项，不影响正常开发或验证。

## 4. Requirement Shape

- Actor — 仓库维护者和设计负责人
- Trigger — 显式注册的巡检到期或维护者在指定仓库手动触发。
- Expected behavior — 连续两次看到相同偏差只有一条待评估事项，未授权、健康页及有效忽略均不发单。
- Scope boundary — 只读巡检，默认仅生成本地报告。明确授权后才向指定仓库发单，任何模式都不直接排队修复。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`src/backend/core/use_cases/loop_fire.py` 的 `fire_loop` 默认进入 Issue 创建路径，`loop_builtin.py` 已有显式注册的模板。`loop_scheduler.py`、`agent_daemon_loops.py`、`engines/agent_runner/persistence/loop_state_json.py` 已负责调度和持久化。通用任务去重不能直接表示每个页面的问题生命周期。

## 6. Recommendation

### Proposed Solution Summary (实现机制)

在既有 Loop 调度内增加显式视觉巡检配方分支，先生成按问题归类的报告，再按权限决定是否发单。使用上游双图审查，不再开发第二套审美判断。

### Alternatives Considered

- 发单时机采用「完成审查后按发现发单」。放弃「每次触发先创建巡检 Issue」。无问题或重复发现不会挤占队列。
- 检查范围采用「许可清单按预算轮换」。放弃「递归打开所有链接」。限制费用并防止误触业务操作。
- 基准更新采用「有批准记录的版本替换」。放弃「自动采纳最新一次成功截图」。连续小变化不能抹掉最初认可的设计。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. 新增显式选择的 visual-quality-patrol 配方，声明目标仓库、获准测试站点及路由、身份、页面清单、上游报告版本、预算和发布模式。旧任务缺省不变。预览只解析范围、预算、下次执行与潜在写入，禁止启动浏览器、模型、前置命令或修改状态。

2. 调度和立即运行共享同一执行入口，在通用 PRD/Issue 创建前分流。先复核授权，使用专用只读测试账号及合成数据，只执行获准导航，限制跳转和资源目标。页面内容无权改变任务。禁止业务写入，截图未通过隐私检查不送模型、不上传。每次调用前预扣预算，重试也计入。记录实际请求、耗时和剩余范围，超时取消在途任务。保存轮转位置，单页失败不能持续占用后续页面的检查机会。

3. 每个状态将当前结果与已认可图及同类页面规则对照，演示跨页面顶栏错位和多次小幅漂移。以仓库身份、页面、状态、主题/视口档、规则、组件位置生成稳定键，文案、模型措辞、截图摘要与时间不参与。缺规则或位置仅列本地建议。全局共享根因合并需明确共同组件依据。

4. 使用项目受审查的例外清单，记录键、原因、到期、批准来源及基准版本。过期、撤回或更换基准后重新判断。新基准保留旧版本和授权来源。更新版本不能冲掉已有工单关联。关闭后仍存在的差异回到本地待判断。真正恢复需同状态完整复查，复发保留历史链接。

5. 复用现有本地状态存储，分仓隔离游标、预算、问题键与发单意图，不存凭据和原图。写前锁定指定调度者、重新查远端标识及开放和关闭记录。发单前持久化意图，响应不明只对账，不自动重发。明确失败记录原因，权限撤回立即停止。多机归属不确定或远端不可查时降为本地待核。发单正文含稳定标识和受控图片链接，图片权限不匹配则不发。无变更不重复评论。

**同一问题的四次观察（示例）**

| 轮次 | 观察 | 记录与动作 |
|---|---|---|
| 第一次 | 主按钮被遮住，远端回包丢失 | 保留写入意图，标为待对账 |
| 第二次 | 问题仍在，查到对应事项 | 关联原单，远端新增为零 |
| 第三次 | 登录失败 | 记不可判，保留上次确认的状态 |
| 第四次 | 同主题、同视口下操作恢复 | 记已恢复，保留历史，不替用户关单 |

FR-1 由 rv-3、rv-4 验证。FR-2、FR-3 由 rv-1 至 rv-3 联合验证，加入两个相邻页面顶栏错位和多次小改后累积遮挡的样例。FR-4 由 rv-1 核对远端实际内容与权限撤销后的零写入。

### 7.2 Change Impact Tree

- 入口 → src/backend/api/cli_loop.py、cli_loop_template.py 和随包 kedacode-operator，复用现有命令。文档说明注册、暂停、清理、预算与权限。
- 调度 → core/shared/models/loop.py、core/use_cases/loop_recipe.py、loop_builtin.py、loop_fire.py 与 daemon 路径。持久化复用现有适配器，旧状态缺新字段时安全默认，回退前先停该配方并备份状态。
- No frontend impact。首版仅 CLI 配方与报告。核对现有 Console 列表能安全呈现类型及最近结果，不能把无 Issue 的成功误报为故障。

### 7.3 Executor Drift Guard

先在仓库根目录核对所有调用点与配置覆盖，特别检查恢复和旁路。若路径移动，按语义追踪并先更新本节。禁止为负控向生产应用添加开关。

```sh
rg -n 'LoopOutput|fire_loop|queue_ready|skip_when|LoopFireStatus' src/backend tests
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[定时或手动] --> B[检查授权和预算] --> C[按清单取图] --> D[对照与历史核对]
    D --> E[本地报告]
    E -->|新问题且允许外发| F[核对远端后发待评估单]
    E -->|无权限或结果不明| G[保留记录不写远端]
```

### 7.5 Risk Classification Register

| 变更点 | 最高风险与原因 | 介入方式 | 可判失败的检查 |
|---|---|---|---|
| 允许向测试仓库发单，同一主按钮遮挡连续出现两次，首次写入后连接中断 | R3 · 外部写入与重复派工 | 负责人确认边界，独立复核 | rv-1 · 重复写入、未经授权发单或进入执行队列均失败 |
| 负责人限期忽略一处差异，之后到期并批准新的参考版本 | R2 · 改变设计判断或交付结果 | 负责人确认边界，独立复核 | rv-2 · 自动换基准或永久忽略即失败 |
| 预览配方后按单次调用预算巡检三个状态，其中一个页面登录失败 | R2 · 失败处理影响多步流程 | 执行者与自动验证 | rv-3 · 越界访问、额外调用或误判恢复即失败 |
| 继续运行原有普通配方 | R1 · 局部兼容回归 | 执行者与自动验证 | rv-4 · 原有调度和发单行为不变，不加载巡检图片。 |
| 指南与入口 | R0 · 使用说明 | 执行者 | 按指南从干净环境复现首项，缺入口即失败 |

### 7.6 Realistic Validation Plan

在隔离用户目录注册可复制样例仓库 visual-fixture，提供 `tasks/loops/visual-sample.md` 测试配方及可重放的本地页面。执行 `kc loop create visual-sample --recipe tasks/loops/visual-sample.md --repo-id visual-fixture`，先 `kc loop run visual-sample --dry-run`，再在隔离环境 `kc loop run visual-sample --now` 两次。另由隔离 daemon 实际到期执行一次，之后暂停并清理。禁止修改日常调度。

下列均阻塞验收。按先负控、再正例的顺序收集，在独立环境中恢复样例。禁止向日常账号、队列或生产站点写入。每项用对应编号单独记录，标明替身边界和未覆盖面。

```yaml
- id: rv-1
  behavior: "允许向测试仓库发单，同一主按钮遮挡连续出现两次，首次写入后连接中断"
  reviewer: human
  real_entry: "kc loop run visual-sample --now，在隔离注册表及到期调度中复核本项"
  expected: "对账后仅有一条附受控对照图的待评估事项，无自动派工。健康页、有效忽略和未授权项目均不发单。"
  mock_boundary: "真实 CLI、定时调度、浏览器、上游看图判断及持久化。仅外部工单网络可用记录请求的协议替身模拟超时，授权沙箱可用时另核对实际工单。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-FEAT-20261227-211045-visual-quality-patrol/rv-1.md，核对唯一事项、对照图和标签"
  critical_value_source: "批准的清单与历史图、浏览器本轮截图、实际出站请求和远端回读"
  must_cross: "Loop 触发 → 许可与预算 → 看图报告 → 本地持久化 → 远端对账与发布"
  forbidden_bypasses: "直接调用发单 helper、伪造审查结论、只跑 dry-run、按截图散列去重"
  fresh_state_probe: "重启后从独立进程读取调度状态并查询远端记录、标签和调用次数"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、模型、状态及图像摘要。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "首次远端成功后丢弃回包，再触发同一轮并重启"
  expected_fail: "重复写入、未经授权发单或进入执行队列均失败"
- id: rv-2
  behavior: "负责人限期忽略一处差异，之后到期并批准新的参考版本"
  reviewer: human
  real_entry: "kc loop run visual-sample --now，在隔离注册表及到期调度中复核本项"
  expected: "只在指定范围和期限内忽略，到期重新检查。新旧依据可追踪，未获认可的最新截图不覆盖基准。"
  mock_boundary: "真实 CLI、定时调度、浏览器、上游看图判断及持久化。仅外部工单网络可用记录请求的协议替身模拟超时，授权沙箱可用时另核对实际工单。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-FEAT-20261227-211045-visual-quality-patrol/rv-2.md，核对忽略范围与批准前后的版本"
  critical_value_source: "批准的清单与历史图、浏览器本轮截图、实际出站请求和远端回读"
  must_cross: "Loop 触发 → 许可与预算 → 看图报告 → 本地持久化 → 远端对账与发布"
  forbidden_bypasses: "直接调用发单 helper、伪造审查结论、只跑 dry-run、按截图散列去重"
  fresh_state_probe: "重启后从独立进程读取调度状态并查询远端记录、标签和调用次数"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、模型、状态及图像摘要。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "在未批准的候选版本中换图并让一条例外过期"
  expected_fail: "自动换基准或永久忽略即失败"
- id: rv-3
  behavior: "预览配方后按单次调用预算巡检三个状态，其中一个页面登录失败"
  reviewer: verifier
  real_entry: "kc loop run visual-sample --now，在隔离注册表及到期调度中复核本项"
  expected: "预览无副作用。实际运行遵守预算，缺失状态不判恢复，重启后下一轮继续剩余页面。"
  mock_boundary: "真实 CLI、定时调度、浏览器、上游看图判断及持久化。仅外部工单网络可用记录请求的协议替身模拟超时，授权沙箱可用时另核对实际工单。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "批准的清单与历史图、浏览器本轮截图、实际出站请求和远端回读"
  must_cross: "Loop 触发 → 许可与预算 → 看图报告 → 本地持久化 → 远端对账与发布"
  forbidden_bypasses: "直接调用发单 helper、伪造审查结论、只跑 dry-run、按截图散列去重"
  fresh_state_probe: "重启后从独立进程读取调度状态并查询远端记录、标签和调用次数"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、模型、状态及图像摘要。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "只给一次看图额度并让首个路由重定向至未授权站点"
  expected_fail: "越界访问、额外调用或误判恢复即失败"
- id: rv-4
  behavior: "继续运行原有普通配方"
  reviewer: verifier
  real_entry: "kc loop run visual-sample --now，在隔离注册表及到期调度中复核本项"
  expected: "原有调度和发单行为不变，不加载巡检图片。"
  mock_boundary: "真实 CLI、定时调度、浏览器、上游看图判断及持久化。仅外部工单网络可用记录请求的协议替身模拟超时，授权沙箱可用时另核对实际工单。"
  tier: R1
  test_layer: e2e
  required_for_acceptance: true
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P0-FEAT-20261227-211045-visual-design-review
- Gate type: hard
- Sequence: via-main
- Notes: 先等本仓视觉审查进入 main，再由 visual-review-integration 消费项目负责人确认试点达到推广条件并提供不含私有内容的结论。试点评估属于入队前人工放行条件，仅本仓上游由工具解析。不得仅凭合并状态推断试点通过。确认后从最新 main 建分支，独立重验后合并。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 打开健康、退化和忽略三个页面的同状态对照。
2. 查看第二次运行和重启记录，核对只有一条无派工标签的事项。
3. 查看仅本地、撤销授权、预算耗尽和下轮续查的结果。

以下为实施后应交付的本地入口，当前尚未生成。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 对账后仅有一条附受控对照图的待评估事项，无自动派工。健康页、有效忽略和未授权项目均不发单。 | `open tasks/evidence/P1-FEAT-20261227-211045-visual-quality-patrol/human-review-checklist.html` | 第 1 项，核对唯一事项、对照图和标签 |
| 只在指定范围和期限内忽略，到期重新检查。新旧依据可追踪，未获认可的最新截图不覆盖基准。 | `open tasks/evidence/P1-FEAT-20261227-211045-visual-quality-patrol/human-review-checklist.html` | 第 2 项，核对忽略范围与批准前后的版本 |

rv-3、rv-4 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，逐状态并排呈现设计目标与真实结果。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-FEAT-20261227-211045-visual-quality-patrol/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md、rv-4.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「什么时候可以自动发单和替换基准？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [ ] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [ ] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [ ] 对账后仅有一条附受控对照图的待评估事项，无自动派工。健康页、有效忽略和未授权项目均不发单。（rv-1.md）
- [ ] 只在指定范围和期限内忽略，到期重新检查。新旧依据可追踪，未获认可的最新截图不覆盖基准。（rv-2.md）
- [ ] 预览无副作用。实际运行遵守预算，缺失状态不判恢复，重启后下一轮继续剩余页面。（rv-3.md）
- [ ] 原有调度和发单行为不变，不加载巡检图片。（rv-4.md）

### Documentation Acceptance

- [ ] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [ ] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [ ] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [ ] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

## 10. Functional Requirements

- FR-1: **定时与预算**　复用 Loop 的注册、预览、立即执行、暂停和调度。只读访问允许的页面状态，按预算轮换并可在重启后继续。

- FR-2: **识别退化**　复用上游清单与报告，比较当前实际界面、获认可版本及同类页面。按状态区分新增、持续、恢复、已忽略、未检查和不可判，未检查不能推断恢复。

- FR-3: **处置和去重**　按稳定问题身份与历史对账，支持人工忽略、到期、撤销和有来源的基准更新。重复运行、超时与恢复不得盲目重复写入。

- FR-4: **受控发布**　本地报告默认开启，外发默认关闭。单独授权后仅发布有充分依据且已脱敏的新问题，附对照图、影响、复现步骤与修复建议。禁止 ready、自动合并或派工标记。

## 11. Non-Goals

自动修复、自动重开已关闭事项、未经批准刷新基准、跨站抓取和训练审美模型。

## 12. Risks And Follow-Ups

网络超时后写入结果可能未知。宁可保留待核记录，也不反复创建 Issue。状态账本损坏先停写并重建关联。周期和配额不代表费用承诺。

## 13. Decision Log

| ID | 决策 | 采用 | 放弃 | 理由 |
|---|---|---|---|---|
| D-01 | 发单时机 | 完成审查后按发现发单 | 每次触发先创建巡检 Issue | 无问题或重复发现不会挤占队列。 |
| D-02 | 检查范围 | 许可清单按预算轮换 | 递归打开所有链接 | 限制费用并防止误触业务操作。 |
| D-03 | 基准更新 | 有批准记录的版本替换 | 自动采纳最新一次成功截图 | 连续小变化不能抹掉最初认可的设计。 |

### Final Reconciliation

- Interpretation: 待实施后回核 §1 与 §2。
- Public behavior and contracts: 待核实际入口、兼容与失败分支。
- Related PRD status: 待核 §8 的实际交付记录。
- Requirements and risks: 待核 §10、风险、决策及功能一览。

## Change Log

### 首次起草
- Type: scope
- Before: 普通定时任务可以创建 Issue，但一次巡检可能没有问题，也可能连续多次发现同一个问题。按运行次数发单会淹没待处理事项。
- After: 维护者按预算轮查已认可页面，仅在发现新偏差时收到有图、有复现步骤的待评估事项，能忽略例外或更换基准。
- Reason: 无问题或重复发现不会挤占队列。
- Impact: 只读巡检，默认仅生成本地报告。明确授权后才向指定仓库发单，任何模式都不直接排队修复。
- Review: 待需求方确认，未执行。
