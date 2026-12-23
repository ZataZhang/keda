# PRD: 建立历史编码任务评测集，复测依赖更新与看板行为

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认行为，Part B 供执行者实施与验证。

## Feature Overview (功能一览)

**现在**　KC 已能校准题目并生成报告。这轮实验中的依赖更新和看板筛选还缺少可直接复用的成套题面、判分材料和固定版本。

**改动**　维护者用现有评测入口就能重放两道历史题，检查新改动是否重新引入旧错误，并从报告区分行为失败和环境故障。

**范围**　交付两道公开开发回归题及校准材料。沿用现有评测平台，离线校准不调用模型，不据此给模型排名。

- FR-1　覆盖依赖解除后的排队意图
- FR-2　覆盖看板中过滤与保留的相邻行为
- FR-3　复现校准结论并隔离环境异常

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

两个补丁可能都通过作者自己的测试，却分别破坏“明确不入队”和“无标签也要展示”这样的边界。若每次都临时选提交、改题面或换判分测试，前后成绩就没法直接比较。

### Interpretation (解读回显)

第一题考察前置任务完成后能否保留排队选择。第二题考察看板能否区分只被系统看到的工单与真正进入过队列的任务。第三组检验题目自身能否可靠判分。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 对同一依赖分别选择入队和不入队，再解除阻塞 | 原先应入队的任务恢复就绪，明确不入队的任务保持未入队。 |
| 🤖 自动验证 | 看板收到单纯观察、已有运行记录、流程标签和无标签队列任务 | 只隐藏单纯观察，保留其余三类，无标签队列任务显示未知。 |
| 🤖 自动验证 | 校准两题，再用缺失基线或收集失败的副本复跑 | 每题空补丁三次均因指定行为失败，参考补丁三次均通过。异常副本不能算有效校准。 |

**我默默定了这些**（待确认）

公开作为开发回归题，用来定位退化，明确披露题目已曝光。

**我理解为不做**

建设新评测平台、开展付费模型竞赛、将公开题成绩用于盲测排名或自动选模型。

**实现前确认：**
- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者能在本机复测两条历史行为，并知道失败来自补丁还是评测环境。

### Measurable Objectives

**功能验收**　两题各完成六次有效校准，两个故意做错一半的补丁均被识别，异常样本单列。

**效果评估**　确认新增题能稳定识别已知退化，衡量复测和维护成本。这项对照用于决定是否长期保留改动，不作为本次交付门槛。

## 2. Human Review Map (介入与风险地图)

### 决策一：这两道已讨论过的题可以支持什么结论？

**请确认：** 这两道已讨论过的题可以支持什么结论？

**实现前选择：**
- [ ] 推荐。公开作为开发回归题，用来定位退化，明确披露题目已曝光。
- [ ] 仅在受限环境保存，放弃公开复现的便利。

**验收：** 对同一依赖分别选择入队和不入队，再解除阻塞。原先应入队的任务恢复就绪，明确不入队的任务保持未入队。

### 自动门禁，不需要逐项人工审阅

自动复核其余两组边界、失败对照及原有行为，保存每次运行结果。

### 本次明确不涉及

建设新评测平台、开展付费模型竞赛、将公开题成绩用于盲测排名或自动选模型。

## 3. Usage And Impact After Implementation

### 评测维护者

选择这两题做离线校准。修改工作流前后固定题面与预算，逐题比较通过情况和执行故障。

### Impact On Existing Behavior

已有题目和历史报告继续按原版本读取，日常交付不自动跑模型。

## 4. Requirement Shape

既有评测工具的版本化题目扩充。范围限于上表三组行为。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

复用 tasks/evaluation-suites/README.md 规定的 dev 题、gold.patch、held_out 和现有 kc eval 校准报告。使用独立套件 keda-delivery-regression-v1，避免改变已发布题目、工作流记忆和题库注册机制。

### 实验背景与适用范围

E45–E48 里的历史题曾出现自测通过、独立复测失败。Q 题历史基线与修复分别通过 14/16 和 16/16，D 题分别通过 56/57 和 57/57。这些是旧实验计数，新题以独立行为校准为准。

Q 指依赖更新题，D 指看板筛选题。旧计数中的 16 和 57 是各自的测试项数，不能当作独立编码任务数。

## 6. Recommendation

### Recommended Approach

公开作为开发回归题，用来定位退化，明确披露题目已曝光。复用校准器和报告，维护成本集中在两份题面及历史环境。

### Alternatives Considered

仅在受限环境保存，放弃公开复现的便利。取舍见 §13。

## 7. Implementation Guide

### 7.1 Core Logic

- **每题交付**。提供稳定题号、公开题面、完整基线提交、参考实现补丁、独立行为测试、来源及复核说明。记录候选可见范围，保留原有回归测试。
- **校准判据**。空补丁要因目标行为失败，参考补丁要通过。再加入只修好一个分支的补丁，证明判分能发现相邻行为退化。
- **报告解释**。逐题给出运行记录位置、版本、失败原因和可比范围。依赖缺失、收集错误、超时与断言失败分列，使用现有报告和校准说明即可。

Q 以 4e1403e1c3fe5234afb040c2094fd4299ea7ff55 为基线，参考 abe1825e7fe371c4932b6ff0ddebad9c76396e23，核对 tests/test_issue_dependency_update.py。D 以 2f45ac98ae81081c6e6a31d129efd9c9f5f3d116 为基线，参考 11c282765947baeec48979f09ae5e3a538006834，核对 tests/test_runtime_dashboard.py。题面写明边界，判分用独立行为断言，参考补丁只含所需实现。保留基线回归，逐题核查候选可见文件。

### 7.2 Change Impact Tree

- 发现固定题目
  - 检出逐题基线 → 隔离校准
    - 重读逐次报告，覆盖 FR-1 至 FR-3
  - 同步题库说明与评测指南，核对文档导航。

### 7.3 Executor Drift Guard

三次重复属于同一题。每次保留版本、时限、退出原因和原始分数。后续模型对照另记实际尝试、超时和成本，合格为零时单位合格成本不可计算，费用缺失不填零。题意变化重跑，判分变动对所有保留补丁统一重判。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
  A[发现固定题目] --> B[检出逐题基线] --> C[隔离校准] --> D[重读逐次报告]
```

### 7.6 Realistic Validation Plan

使用含完整历史的隔离克隆，每组使用新的输出目录。半成品在临时副本替换参考补丁做反向校准。只替换远端 GitHub 响应，使用真实 Git 历史、本地存储及 pytest，不调用模型。所有场景阻塞验收。受控结果只证明本流程。缺必要环境时记录阻塞。

```bash
uv run kc eval suites
out="$(mktemp -d)/calibration"
uv run kc eval calibrate --suite keda-delivery-regression-v1 --output-dir "$out"
uv run kc eval report "$out"
just test
uv run mkdocs build --strict
```

```yaml
- id: rv-1
  behavior: "对同一依赖分别选择入队和不入队，再解除阻塞"
  expected: "原先应入队的任务恢复就绪，明确不入队的任务保持未入队。"
  reviewer: human
  presentation: "tasks/evidence/P1-FEAT-20261218-160406-historical-coding-regression-suite/rv-1.md 展示输入、实际观察、预期与差异。"
  real_entry: "uv run kc eval calibrate --suite keda-delivery-regression-v1 --output-dir \"$out\"。通过真实依赖更新入口覆盖阻塞和解除，读取实际标签及排队意图。"
  mock_boundary: "只替换远端 GitHub 响应，使用真实 Git 历史、本地存储及 pytest，不调用模型。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "用新进程重建报告，逐条核对检出提交、补丁摘要、判分日志和命令退出码，异常在报告生成前终止时读错误输出。"
  must_cross: "发现固定题目 → 检出逐题基线 → 隔离校准 → 重读逐次报告"
  forbidden_bypasses: "手填成绩、用参考测试替换候选可见测试、只看汇总或把跳过计作通过。"
  fresh_state_probe: "运行结束后另起进程，用新进程重建报告，逐条核对检出提交、补丁摘要、判分日志和命令退出码，异常在报告生成前终止时读错误输出。"
  final_tree_evidence: "rv-1.md 记录最终实现树、输入版本、退出码和原始记录索引。相关代码、断言或输入变化后重新采集。"
  negative_control: "一律恢复就绪的半成品必须在不入队分支失败。"
  expected_fail: "明确不入队的任务被错误标为就绪。"
- id: rv-2
  behavior: "看板收到单纯观察、已有运行记录、流程标签和无标签队列任务"
  expected: "只隐藏单纯观察，保留其余三类，无标签队列任务显示未知。"
  reviewer: verifier
  real_entry: "uv run kc eval calibrate --suite keda-delivery-regression-v1 --output-dir \"$out\"。建立独立本地账本，经生产看板摘要入口核对任务集合与状态。"
  mock_boundary: "只替换远端 GitHub 响应，使用真实 Git 历史、本地存储及 pytest，不调用模型。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "用新进程重建报告，逐条核对检出提交、补丁摘要、判分日志和命令退出码，异常在报告生成前终止时读错误输出。"
  must_cross: "发现固定题目 → 检出逐题基线 → 隔离校准 → 重读逐次报告"
  forbidden_bypasses: "手填成绩、用参考测试替换候选可见测试、只看汇总或把跳过计作通过。"
  fresh_state_probe: "运行结束后另起进程，用新进程重建报告，逐条核对检出提交、补丁摘要、判分日志和命令退出码，异常在报告生成前终止时读错误输出。"
  final_tree_evidence: "rv-2.md 记录最终实现树、输入版本、退出码和原始记录索引。相关代码、断言或输入变化后重新采集。"
  negative_control: "过滤全部无标签任务的半成品必须失败。"
  expected_fail: "无标签队列任务被错误隐藏。"
- id: rv-3
  behavior: "校准两题，再用缺失基线或收集失败的副本复跑"
  expected: "每题空补丁三次均因指定行为失败，参考补丁三次均通过。异常副本不能算有效校准。"
  reviewer: verifier
  real_entry: "uv run kc eval calibrate --suite keda-delivery-regression-v1 --output-dir \"$out\"。独立输出目录重建报告，另在临时副本制造无效基线和收集异常。"
  mock_boundary: "只替换远端 GitHub 响应，使用真实 Git 历史、本地存储及 pytest，不调用模型。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "用新进程重建报告，逐条核对检出提交、补丁摘要、判分日志和命令退出码，异常在报告生成前终止时读错误输出。"
  must_cross: "发现固定题目 → 检出逐题基线 → 隔离校准 → 重读逐次报告"
  forbidden_bypasses: "手填成绩、用参考测试替换候选可见测试、只看汇总或把跳过计作通过。"
  fresh_state_probe: "运行结束后另起进程，用新进程重建报告，逐条核对检出提交、补丁摘要、判分日志和命令退出码，异常在报告生成前终止时读错误输出。"
  final_tree_evidence: "rv-3.md 记录最终实现树、输入版本、退出码和原始记录索引。相关代码、断言或输入变化后重新采集。"
  negative_control: "把收集错误计成预期行为失败或遗漏一次重复即失败。"
  expected_fail: "重复次数不足或异常误计时校准无效。"
```

### 效果评估（不阻塞功能交付）

校准后再用同一批已保存的正确、错误和部分正确补丁比较新旧判分。记录捕获的已知退化、误拒正确补丁、无法复现的任务和维护用时。旧题库未覆盖的场景注明无基线，不记为旧版失败。

对照时固定题面版本、基线、独立判分和时间预算。涉及模型时固定型号、调用预算与重复次数，只改变待评估因素。逐题保留所有尝试、超时、环境故障和接管情况。首次、返工后和最终合格数分开报告。总费用包含失败尝试，除以最终独立合格的交付数得到单位成本。无合格交付时该指标无定义，费用缺失时标为未知。

在合格率相当时优先保留降低单位成本或减少人工接管的方案。质量与成本反向变化时列出差额再决策。样本不足时只记录观察，不从两道公开题推断普遍收益。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 可直接从最新主线建分支，独立验证后合并。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 对同一依赖分别选择入队和不入队，再解除阻塞。
2. 核对实际结果与来源。原先应入队的任务恢复就绪，明确不入队的任务保持未入队。
3. 交付后运行 `cat tasks/evidence/P1-FEAT-20261218-160406-historical-coding-regression-suite/rv-1.md` 查看脱敏对照和限制。

### 9.2 Acceptance Evidence Package

实施后在 `tasks/evidence/P1-FEAT-20261218-160406-historical-coding-regression-suite/` 提供 rv-1.md 至 rv-3.md、命令输出与最终树标识。独立 verifier 核对后按证据勾选。评审环境故障记为 REVIEW_INCIDENT / INCONCLUSIVE。

### Human-Confirmed

- [ ] 我确认 §2 的选择符合实际需要。
- [ ] 我已在 §9.1 核对首组行为并接受结果。

### Architecture Acceptance

- [ ] 复用 §5 的生产入口和既有分层，未新增独立服务。

### Dependency Acceptance

- [ ] 已核对独立交付不要求其他待办先上线。

### Behavior Acceptance

- [ ] FR-1（rv-1）原先应入队的任务恢复就绪，明确不入队的任务保持未入队。
- [ ] FR-2（rv-2）只隐藏单纯观察，保留其余三类，无标签队列任务显示未知。
- [ ] FR-3（rv-3）每题空补丁三次均因指定行为失败，参考补丁三次均通过。异常副本不能算有效校准。

### Documentation Acceptance

- [ ] 题库 README、评测指南和版本说明与实现一致，核对 mkdocs.yml 并通过严格构建。

### Validation Acceptance

- [ ] 核对 §7.1 的输入和输出边界，确认两份部分正确的补丁分别被相应边界断言检出。
- [ ] 最终树经真实 `kc eval calibrate` 入口完成 rv-1 至 rv-3、负控、定向回归及本地核心测试，保留独立读回结果。

### Delivery Readiness

- [ ] 独立核验通过后完成最终核对，交付消息原样附 §9.1，按仓库规则归档。

## 10. Functional Requirements

- FR-1: 覆盖依赖解除后的排队意图（rv-1）。判分同时覆盖允许排队和明确不排队两条路径。
- FR-2: 覆盖看板中过滤与保留的相邻行为（rv-2）。区分单纯观察与曾经进入调度范围的任务，核对状态和任务集合。
- FR-3: 复现校准结论并隔离环境异常（rv-3）。逐题保留三次空补丁与三次参考补丁的判分记录，异常运行不得充当有效校准。

## 11. Non-Goals

建设新评测平台、开展付费模型竞赛、将公开题成绩用于盲测排名或自动选模型。

## 12. Risks And Follow-Ups

历史环境漂移会污染判分。失去可复现性时暂停引用该题成绩，修复环境后重新校准。

## 13. Decision Log

| 建议（待确认） | 未采纳的备选 | 理由 |
|---|---|---|
| 公开作为开发回归题，用来定位退化，明确披露题目已曝光。 | 仅在受限环境保存，放弃公开复现的便利。 | 旧题已曝光，隔离保存不能消除先前接触。 |

## Change Log

### 明确 KC 的交付范围和效果评估
- Type: doc
- Before: 功能概览直接列出实验样例，验收与长期收益的界限不够清楚。
- After: 维护者用现有评测入口就能重放两道历史题，检查新改动是否重新引入旧错误，并从报告区分行为失败和环境故障。
- Reason: 让未参与实验的读者也能判断 KC 应改变的行为。
- Impact: 保留优先级和依赖，补充功能验证与后续对照方法。
- Review: 待需求方确认。
