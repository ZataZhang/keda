# PRD: 执行器明确报出额度耗尽时停止原地重试

- GitHub Issue: https://github.com/ZataZhang/keda/issues/611

> ✅ **交付前置**：无。以 §8 Delivery Dependencies 为唯一事实源。
>
> ⏸️ **验收状态**：验证阻塞。本行是 §9 Acceptance Checklist 的投影。

Part A 核对切换条件。Part B 说明错误识别、现有候选选择与隔离验证。

## Feature Overview (功能一览)

本节概括 §10 的要求，行为以 §1 样例为准。

- **识别真实限额**（FR-1）。识别 mcode 中文用量上限，排除工具引用和普通编号。
- **沿用授权顺序**（FR-2）。有合规候选就切换，不能扩大权限或重新计算预算。
- **及时结束本轮**（FR-3、FR-4）。最后一个监督者也不空转，有有效审查结论时仍按结论处理。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

巡检 #597 的备用执行器连续五次报出同一条用量上限。最近一次回放里，同样的中文额度错误仍会被当作一般执行故障。最后一个监督者遇到已知限额时也可能继续等待和重试。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 预期结果 |
| --- | --- | --- |
| 🤖 自动验证 | 首选 mcode 报出 Token Plan 用量上限和错误码 2056，另有一个获准候选 | 本轮首选只调用一次，记录额度原因，下一候选接手并保留已有工作。 |
| 🤖 自动验证 | 最后一名监督者明确报限额，没有可用审查结论 | 该候选只调用一次，本轮报告额度耗尽与实际尝试次数，不误判代码有问题。 |
| 🤖 自动验证 | 工具输出引用同一报错，或者任务编号为 2056，执行器实际只遇到普通故障 | 不因引用或编号切换执行器。普通故障按原有规则处理，有效监督结论仍然有效。 |

**我默默定了这些**

- 只改变本轮候选调用，不推测账号、剩余额度或恢复时间。
- 不改变仓库设定的可用执行器、切换次数、审查独立性和失败出口。

**我理解为不做**

- 不自动购买额度、换账号或绕过审批。
- 不把所有相似错误都当成限额，不在多个仓库间共享禁用名单。

一次确定的限额足以停止当前候选的重复尝试。后续运行仍可按原授权重新选择。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者可以直接看到本轮为什么停止。仍有合规候选时，用户不必因为这条错误手动换执行器。

### Measurable Objectives

确定限额后同轮同一候选额外调用为零。最后候选不再等待崩溃重试。引用报错、网络超时和有效审查结论各自保留原有行为。

## 2. Human Review Map (介入与风险地图)

### 切换与停止的权限

建议只在真实执行器错误中识别明确限额，按原顺序切到已获准候选。没有可用候选时如实结束本轮。误判会消耗另一条渠道的额度，或把普通错误误报成资源不足。

**请确认：** 是否同意限制在当前一轮，沿用既有授权和终态，不新增跨任务禁用？

- [ ] 同意只改变确定限额后的同轮处置。

**验收：** 常规调用、最后一个候选和干扰样例的实际调用序列分别符合上表。

自动验证覆盖候选去重、网络错误、独立审查约束与历史记录。账号管理和自动唤醒不在本次范围。

## 3. Usage And Impact After Implementation

- 主 Agent 和维护者按原流程委派，查看原有运行结果和尝试原因。无需新配置。
- 审阅者遇到监督资源不足时不会收到虚构的代码缺陷。开发者继续使用既有执行器注册和模型选择方式。
- 任务发起人的权限、复核要求、交付结果含义和控制台操作不变。

## 4. Requirement Shape

**Actor** 为执行器调用方、维护者和审阅者。仅处理执行器自身已返回、可确认为额度耗尽的故障。其他故障与外部验证命令沿用原策略。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线 `7dad2ef3`。将 12 月 1 日至 14 日上午的 43 条 mcode 额度错误行作为子进程标准错误回放，`is_provider_capacity_failure` 命中 0 条。样本有重复，不能折算成 43 个独立任务。公开样例见 [#597 尝试记录](https://github.com/ZataZhang/keda/issues/597#issuecomment-7598749258)。

- `agent_runner_failure.py` 已过滤命令行与工具输出，执行器分类受 `detect_provider_errors` 约束。实现、预审、独立验证和监督都有现成切换策略。
- `pr_supervisor.py` 在已有合法决策时优先采用决策。目前只在尚有下一候选时跳出限额重试，最终失败摘要使用重试上限。`agent_runner_failure_format.py` 和 `runtime_failure_diagnosis.py` 另有摘要判断，避免再造一套关键词。

**Existing PRD Relationship**。沿用 [执行器回退链](../archive/P1-FEAT-20260624-142905-agent-runner-error-escalation-fallback-chain.md) 与 [分域恢复](../archive/P1-FEAT-20261024-162357-agent-interruption-recovery.md)。已查 pending，认领恢复、证据发布、快照与评测任务均不提供本需求的前置契约。

**No frontend impact**。后台调用策略沿用现有字段和诊断展示，不改管理站、Console、桌面端或公共 CLI 契约。命令行支持范围不变，daemon 验证在 macOS/Linux 执行。

## 6. Recommendation

### Recommended Approach

扩展现有执行器故障识别，逐个确认消费者的退出语义。先消除已证实的同轮重试。候选名称和模型预设尚不能证明多个仓库共用同一额度池，跨任务冷却可能误伤可用账号。

### Proposed Solution Summary (实现机制)

从本次执行器调用的真实错误通道取值。识别带 mcode 失败语境的明确 Token Plan 用量上限提示，2056 可作佐证。使用现有 `provider_capacity` 类别和本阶段的候选列表。保留已成功解析的监督决定，其他情况下明确限额直接结束当前候选。无候选则经原有失败路径返回准确原因。普通网络重试、语义拒绝和切换预算互不改写。

## 7. Implementation Guide

本节是基于当前仓库的动态实施指南。发现额外影响、隐藏依赖、边界情况或更优路径时，先更新本 PRD 再继续。

### 7.1 Core Logic

1. 以脱敏的 `mcode exec failed: The run failed: 已达到 Token Plan 用量上限 … (2056)` 做正例。不能只匹配数字、升级文案或尾部的重连建议。不能扫描整个提示、工具调用、路径、成功响应或仓库验证输出。保留原有英文额度、限流及瞬态判定。
2. 复用既有错误类型。实现、预审、独立验证沿用各自的切换许可，保留已发生的尝试，不能重新授予被排除的实现者审查资格。监督阶段在无有效决定时对最后候选同样跳出同候选循环，正确处理最后候选、零切换预算和混合错误。
3. 只为确定限额的终止报告实际次数，说明计数是最后候选还是全轮。不能将配置上限写成实际调用数，不能从前一个候选的限额推断后来候选的失败。记录脱敏摘要，统计继续消费现有分类，不修改过去的账本。

### 7.2 Change Impact Tree

```text
src/backend/core/use_cases/
├── agent_runner_failure.py、agent_runner_failure_format.py    执行器错误识别与摘要
├── run_agent_execution_loop.py、agent_runner_orchestrate.py   核对已有切换出口
├── agent_review.py、run_verifier_agent.py、pr_supervisor.py    各阶段候选与监督退出
└── agent_candidate_fallback.py、runtime_failure_diagnosis.py  复用候选与诊断映射
tests/ → test_agent_runner_failure.py、test_agent_runner_orchestrate.py、test_pr_supervisor.py
docs/guides/agent-runner.md → 记录限额与普通崩溃的区别
```

核心策略留在 core，保持现有输出协议和基础设施调用边界。核对项无须为形式统一而修改。

### 7.3 Executor Drift Guard

运行 `rg -n 'is_provider_capacity_failure|detect_provider_errors|ProviderCapacityError|candidate_crash_exit_code|detect_usage_limit_root_cause' src/backend/core/use_cases`。检查实际错误文本经过流式渲染后是否可见。只在执行器边界保留必要的判据，不能新增提示词扫描。

### 7.4 Flow

```mermaid
flowchart LR
    A[执行器非零退出] --> B{已有有效监督决定}
    B -->|是| C[沿用决定]
    B -->|否| D{明确额度耗尽}
    D -->|否| E[原错误策略]
    D -->|是| F{仍有合规候选}
    F -->|有| G[原顺序切换]
    F -->|无| H[结束本轮并记录原因]
```

### 7.5 Risk Classification Register

| 变化 | 等级 | 判定依据 | 介入 | 验证 |
| --- | --- | --- | --- | --- |
| 识别与切换 | R2 | 核心编排与额度消耗 | 人确认 | rv-1、rv-3 |
| 末位候选退出 | R2 | 监督可用性与错误归因 | 同一决策 | rv-2 |
| 回归与文档 | R1 | 误导操作 | 自动 | 定向测试与文档构建 |

### 7.6 Realistic Validation Plan

实施时先在 `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/scripts/` 创建隔离复跑脚本。每项使用临时 HOME、真实 Git 与 SQLite、受控 gh 和会写调用顺序的外部执行器。隔离仓库固定 Issue 42，真实创建初始提交，候选顺序显式声明。只在临时仓库运行以下命令，不读个人凭据。对未知命令立即失败。末位测试用已有 PR 进入自动监督，设置非零崩溃重试额度。不同样例重建初始状态。

```yaml
- id: rv-1
  behavior: 首选 mcode 报出 Token Plan 用量上限和错误码 2056，另有一个获准候选
  reviewer: verifier
  real_entry: "kc run --repo . --issue 42 --progress"
  expected: 本轮首选只调用一次，记录额度原因，下一候选接手并保留已有工作。
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "仅替换 gh 和执行器子进程。mcode 写真实错误格式后非零退出，备用执行器产生可验证改动。"
  critical_value_source: "外部进程实际 stderr、退出码、接手前工作区与每次调用身份。"
  must_cross: "CLI → 进程捕获 → 执行器错误分类 → 原候选链 → 尝试记录"
  forbidden_bypasses: "不直接构造已分类异常，不预写成功账本，不开跳过验证的档位。"
  fresh_state_probe: "新进程比对调用序列、SQLite 尝试记录、接手前后文件和完成提交。"
  final_tree_evidence: "rv-1-switch.log 附最终 tree 与脱敏错误行，执行器协议或切换路径改变须重录。"
  negative_control: "在基线树运行相同场景并允许至少一次原地重试。"
  expected_fail: "基线记录一般执行器错误或再次运行首选，无法同时满足分类与调用序列。"
- id: rv-2
  behavior: 最后一名监督者明确报限额，没有可用审查结论
  reviewer: verifier
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 该候选只调用一次，本轮报告额度耗尽与实际尝试次数，不误判代码有问题。
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "保留生产监督轮询和判断。受控 gh 提供待监督 PR，末位执行器提供明确限额且无决定。"
  critical_value_source: "当前 PR head、候选实际启动日志、监督轮次和末位标准错误。"
  must_cross: "daemon → PR 监督 → 候选崩溃循环 → 决策保护 → 本轮诊断"
  forbidden_bypasses: "不可把最大重试改成零，不可在首个错误时杀死 daemon，不使用伪造的最终决定。"
  fresh_state_probe: "确认一轮已收尾后，独立读回调用次数、PR 状态和摘要，核对无修复调度。"
  final_tree_evidence: "rv-2-last.log 附最终 tree、轮次和实际次数，重试逻辑改变后重跑。"
  negative_control: "同配置另跑末位普通进程崩溃后成功的场景。"
  expected_fail: "若普通崩溃也跳过重试，或明确限额仍消耗崩溃预算，测试失败。"
- id: rv-3
  behavior: 工具输出引用同一报错，或者任务编号为 2056，执行器实际只遇到普通故障
  reviewer: verifier
  real_entry: "kc run --repo . --issue 2056 --progress"
  expected: 不因引用或编号切换执行器。普通故障按原有规则处理，有效监督结论仍然有效。
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "另建 Issue 2056，执行器首轮仅在工具输出中引用限额，普通故障后原候选第二次成功。启用发布后监督，模拟带有效决定的非零退出。"
  critical_value_source: "实际进程命令、带工具前缀的输出、独立的普通失败和有效监督决定。"
  must_cross: "真实进程渲染 → 分类 → 普通重试 → 发布 → 监督决定解析"
  forbidden_bypasses: "不得仅测试正则，不得禁用备用候选或跳过监督。"
  fresh_state_probe: "从新进程核对同候选两次调用、备用零次和最终采用的监督决定。"
  final_tree_evidence: "rv-3-noise.log 记录最终 tree、输入来源与观察，过滤或监督判定改变后重跑。"
  negative_control: "同一文本移到执行器真实错误通道，去掉有效决定。"
  expected_fail: "两组均按限额或均按普通错误处理，说明来源边界未生效。"
```

失败先检查子进程原始输出、工具前缀、实际生效候选及阶段绑定。执行 `uv run pytest -o addopts= -q tests/test_agent_runner_failure.py tests/test_agent_runner_orchestrate.py tests/test_pr_supervisor.py tests/test_run_verifier_agent.py tests/test_runtime_failure_diagnosis.py`、`just test` 和 `uv run mkdocs build --strict`。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 无上游依赖，从当前 main 分支实施。合入前吸收主线变更并复跑受影响的执行器场景。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本次只改变后台候选调用与诊断。rv-1 至 rv-3 的进程序列、分类和次数由 verifier 复核。维护者确认切换边界。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/` 保存 `evidence.json`、验证计划、证据报告和独立验证报告。`P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota.evidence-report.md` 以 `## 人审导航 / Human Review Navigation` 开头。先列候选切换与末位实际次数、干扰对照，再列常规测试。报告与日志均脱敏。

### Human-Confirmed

- [ ] 根据报告里的三组实际调用序列，认可同轮限额切换、候选耗尽和普通故障的处置边界。

### Behavior Acceptance

- [ ] 额度错误沿用已有分类与候选权限，预审、验证、监督不绕过独立性限制。
- [ ] 语义拒绝、一般故障、有效决定和验证命令不受误判影响。

### Validation Acceptance

- [ ] rv-1 通过 `kc run` 读回限额原因、下一候选与已有工作。
- [ ] rv-2 通过 `kc daemon run` 覆盖最后候选、零切换及混合错误，确认实际次数。
- [ ] rv-3 验证干扰文本和真实错误得到不同处理。

### Documentation Acceptance

- [x] 指南明确同轮边界，保留定向测试、本地核心测试与文档构建结果。

## 10. Functional Requirements

- FR-1：识别 mcode 真实用量上限，排除裸编号、工具内容与普通命令输出。
- FR-2：按当前阶段已有许可和候选顺序切换，不增加次数或重置预算。
- FR-3：无有效决定时，监督末位限额停止本轮同候选重试，如实报告资源故障及实际次数。
- FR-4：保留有效监督决定、普通故障和其他阶段原有终态，历史记录不回填。

## 11. Non-Goals

不新增跨任务冷却、账号探测、自动充值、全局路由或 CLI 字段。不增加新的后端服务。

## 12. Risks And Follow-Ups

执行器文案可能变化。保留实际错误样本的脱敏对照，误判时撤回该特征并保留其他识别。只有不同任务持续命中同一额度池，且能证明账号范围与恢复条件后，再设计共享冷却。

## 13. Decision Log

| ID | 选择 | 放弃 | 原因 |
| --- | --- | --- | --- |
| D-01 | 按执行器真实错误确定额度 | 搜索 2056 或全文模糊匹配 | 同一数字和报错也会出现在任务或工具文本中。 |
| D-02 | 依次使用已获准候选 | 以执行器名跨仓停用 | 执行器名不能证明配额归属。 |

### Final Reconciliation

- Interpretation: 实现限于当前轮次，复用已授权候选、切换预算和监督决定优先级。
- Public behavior and contracts: 未改公共 CLI 字段；真实额度沿现有 provider-capacity 路径处理，监督终态摘要只报告实际调用次数。
- Related PRD status: 沿用既有执行器回退链与分域恢复，不新增跨任务状态。
- Requirements and risks: 分类与监督用例、基线负控、本地核心测试、定向测试、ci-local 和严格文档构建均已运行；rv-1 隔离 `kc run` 与 SQLite 新进程读回已通过执行侧验证，仍待独立 verifier；rv-2 daemon 和 rv-3 干扰/有效决定真实入口仍未完成。
- Reconciled differences: 已拆出监督崩溃统计模块，使 `pr_supervisor.py` 保持在 1000 非空行上限；无行为范围变更。
- Validation blocker: rv-1 已通过隔离真实 `kc run`、Git/SQLite 与新进程尝试账本读回；仍缺 verifier 独立复核。rv-2 未通过指定的 `kc daemon run` 真实入口、末位/零切换预算与普通崩溃对照，rv-3 未通过 Issue 2056 干扰文本、普通重试和有效监督决定的完整发布后流程。现有 use-case 红绿证据不能替代这些剩余入口验证。
- Validation follow-up: 继续 GitHub Issue #611 的 PRD 验证工作：先由独立 verifier 复核 rv-1 的 `rv-1-real-cli.txt` 与脚本；再按 `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota.verification-plan.md` 补齐 rv-2 与 rv-3 隔离真实入口、SQLite/PR 状态新进程读回及负控，通过后仅勾选有证据的 executor-owned 项。

## Change Log

### 完成实现并登记真实入口验证阻塞
- Type: evidence / implementation
- Before: banner 为 `⬜ 未开工`；PRD 没有实现结果或验证结论。
- After: 实现 mcode 中文 Token Plan 额度分类、监督末位额度立即终止与实际调用次数摘要；登记 use-case 层 red/green 证据及尚未完成的真实入口验证。
- Reason: 完成剩余实现，并明确区分已执行的组件证据和必选真实入口验收。
- Impact: 不改变候选权限、切换预算、有效监督决定或其他失败策略；rv-1 至 rv-3 保持未勾选，状态为 `⏸️ 验证阻塞`。
- Review: executor recorded; awaiting isolated real-entry validation and independent verifier.

### 记录文档验收证据
- Type: evidence
- Before: Documentation Acceptance 尚未勾选。
- After: 根据更新后的执行器指南、定向测试、本地核心档与严格文档构建记录，勾选 Documentation Acceptance。
- Reason: 该项要求的边界说明和验证结果均已实际完成并收录在证据报告。
- Impact: 仅解决文档验收项；Behavior Acceptance 与 rv-1 至 rv-3 的真实入口验收仍保持未完成。
- Review: executor evidence recorded; independent verifier still pending.

### 记录 rv-1 隔离真实 CLI 证据
- Type: evidence
- Before: rv-1 仅有分类 use-case 探针，CLI 与 SQLite 状态读回仍阻塞。
- After: 隔离 `kc run` 中 mcode 调用一次后切到 codex；新进程读回一条 `provider_capacity` 尝试，codex 保留并完成 mcode 已有工作。rv-1 等待独立 verifier 复核。
- Reason: 提升首个候选切换验收的入口保真度，并保存可复跑的负控与修复后输出。
- Impact: 不改变实现范围或验收标准；rv-2、rv-3 及人审项继续未完成，状态仍为验证阻塞。
- Review: executor evidence recorded; independent verifier and remaining realistic scenarios pending.

### 修正验证阻塞字段名
- Type: evidence
- Before: Final Reconciliation 使用 `Validation Follow-up`，未匹配 PRD Machine Contract 要求的规范字段名。
- After: 更正为 `Validation follow-up`，并保留具体阻塞项与后续验证步骤。
- Reason: 使验证阻塞状态可由 PRD 检查器正确识别。
- Impact: 仅修正字段标签大小写，不改变验收范围、证据要求或状态。
- Review: executor recorded; archive-readiness checker rerun required.
