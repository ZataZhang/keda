# PRD: 根据实际进展减少失败检查的无效重试

> ✅ **交付前置**：上游 [P1-FEAT-20261214-132650-replay-runner-recovery](P1-FEAT-20261214-132650-replay-runner-recovery.md)（#602）经 #607 合入主线。固定 `6989ade3` 的回放器已拒绝提前停止的负控。
> 以 §8 Delivery Dependencies 为唯一事实源。
>
> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 1 项 Human-Confirmed 未确认，证据包见 §9。

Part A 描述何时继续、何时停止。Part B 定义同一轮恢复的边界和交付对照。

## Feature Overview (功能一览)

- **少做无效检查**（FR-1、FR-2）。同一故障只改变耗时时，在已有预算内确认一次，持续失败就停止当前循环。
- **保留恢复机会**（FR-3、FR-4）。真实进展继续验证，明确接管或预算耗尽立即遵循原规则。
- **说明决策依据**（FR-5）。维护者可以核对检查数、停止原因和是否完成交付。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

当前检查把完整输出计入失败摘要。同一断言只改变耗时，就可能一路重试到预算耗尽。隔离探查中若直接忽略耗时，又会在第二次失败后放弃第三次能成功的任务。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 预期结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 持续故障与第三次才恢复的任务，前两次失败都只改变了耗时 | 持续故障至多检查三次就停止当前无效循环。第三次恢复的任务完成必要验证并交付一次。 |
| 🤖 自动验证 | 第二次就恢复，或执行中改变了失败用例、断言值或工作树内容 | 正常恢复继续交付。真实变化单独诊断，不因旧失败提前停止，交付内容与最终工作树一致。 |
| 🤖 自动验证 | 两次输出完全相同，或剩余预算不够再试一次 | 保持原有完全重复时的停止行为。预算用完就按原规则收尾，不增加尝试、切换或发布权限。 |
| 🤖 自动验证 | 检查明确要求人工处理，或人工在下一次操作前接管 | 立即遵循人工决定。旧执行不为确认故障追加检查、推送或发布成功。 |

**我默默定了这些**

- “三次”仅指同一阶段、同一轮无进展的故障检查，含首轮。恢复成功后正常的提交前与最终验证仍须执行。
- 只覆盖能明确识别的测试摘要耗时变化。输出完全相同的旧停止规则不变，即使未知的下一次将会成功。
- 原有预算、权限以及明确的人工处理指令优先。计数不跨任务、执行者或交接轮次。

**我理解为不做**

- 不重构认领、额度、执行器启动和已提交成果的复用流程，不扩大自动切换权限。
- 不保证第三次以后才恢复的故障都能自动完成，不承诺某个固定的线上接管降幅。

如果减少重试的同时漏掉可恢复交付，或者靠提高预算达到目标，本项不能验收。上表与 §7.6 逐项对应。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者能看出任务停在同一故障、发生新变化还是已恢复。执行者不必为输出中的计时变化反复重跑相同修复。

### Measurable Objectives

在原始持续漂移样本上减少无效检查。相同前缀的延迟恢复对照和即时恢复对照均能交付。接管后没有新增越权操作，正常验证没有减少。

## 2. Human Review Map (介入与风险地图)

### 如何取舍多一次检查和提前放弃

前两次只看到计时变化时，系统还分不清故障会持续还是自行恢复。建议在预算允许时留一次确认机会。代价是长期故障可能比立即停止多跑一轮，收益是保留第三次恢复的机会。

**请确认：** 是否接受只在原预算里多确认一次，第三次仍是相同故障就结束当前无效循环？

- [ ] 同意保留一次有上限的确认机会，并维持完全相同输出的原规则。

**验收：** 持续漂移时第三次后不再原地重跑，第三次通过时完成真实交付检查。

自动核对工作树、断言差异、低预算、接管和交付内容。执行器选择与人工授权范围不变。

## 3. Usage And Impact After Implementation

- 主 Agent 和开发者按原方式运行 Issue，无须增加配置。值守人员从已有尝试与失败记录区分停滞、耗尽和人工要求。
- 维护者读取独立对照和真实任务记录。审阅者仍按原有检查、证据和签收流程判断交付。

## 4. Requirement Shape

**Actor** 为发起任务的主 Agent、运行器、值守维护者和审阅者。覆盖同一执行者一次恢复循环内的外部命令失败，含验证结果与命令异常两种来源。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`agent_runner_check_result.assess_check_failure` 优先识别人工指令，再按失败摘要及工作树快照判定停滞。摘要保留命令、退出码、完整标准输出和错误输出。`agent_runner_attempt_recording._handle_external_check_failure` 读取工作树摘要，记录停滞后由编排层决定是否交接。`run_agent_execution_loop` 用集合保存本轮快照，仅靠集合成员关系不能表达连续次数。

#599 运行中的三个权限失败日志提供调查线索。可控探查证明时间差会影响判断，尚不能证明历史每次执行均经此路径。旧提交复用阶段的检查、外部执行器故障或环境初始化不计作本轮修复成果。

**Existing PRD Relationship**。依赖上游回放。沿用已归档的 `agent-interruption-recovery` 和现有失败交接策略。与失去认领、明确额度耗尽和 #599 独立，不改变这些条目的状态。参见[系统行为评测设计](../../docs/architecture/runner-behavior-eval.md)。

**No frontend impact**。使用已有任务记录、日志和失败交接，保持前端、桌面、CLI 参数与机器输出结构不变。

## 6. Recommendation

**Recommended Approach**　保留精确重复和人工指令的既有行为。对能证明只有摘要耗时变化的连续故障增加有上限的判断。先用固定评测器测当前主线，无法复现时查明已修复或输入变化的原因，不重复实现。

### Proposed Solution Summary (实现机制)

现有快照继续负责精确重复。另在本轮执行上下文中记录同一阶段、同一命令及失败内容的连续进展。用已有恢复预算允许一次确认。持续失败时沿用停滞、诊断或已授权交接，不直接决定最终人工阻塞。

## 7. Implementation Guide

本节是依据当前仓库分析形成的动态实施指南。发现额外影响文件、隐藏依赖、边界情况或更好路径时，先更新本 PRD 再实施。

### 7.1 Core Logic

1. 确认上游验收中的故意退化案例仍能被拒绝。固定主线评测器、题库、判分和上限。留下未经本改动的基线。
2. 保留人工指令与认领检查的优先级。对原始日志只读，在判定时识别结构明确的 pytest 结果摘要耗时。保留命令及顺序、退出码、用例、断言与数值、错误内容和工作树指纹。不得全局删除数字、路径、时间样式字符串或原始证据。pytest 运行满一分钟后的括号时长须与整秒一致，才与秒数一起视作计时。
3. 完全相同失败遵循原有精确快照逻辑。对仅耗时不同的连续失败，要求同一阶段、同一工作树、可判定的稳定诊断。第二次仍一致时按剩余预算允许原流程继续一次。第三次仍一致时走原停滞路径。不能在指纹比较函数中自行运行命令。成功、阶段改变或新诊断结束这段连续计数，不额外增加额度。
4. 工作树未知、摘要难以识别或没有可信诊断时保留原有保守处理。低预算、人工指令、失权及已有终态不得被重新激活。不得把原本的一轮计为多次或用无效调用重置预算。
5. 在原有诊断记录中写出停止依据、阶段和次数，不泄露新原文、凭据或机器路径。回放分别比较总成本和故障检查数，不用跳过正常验证换收益。

### 7.2 Change Impact Tree

```text
src/backend/core/use_cases/
├── agent_runner_check_result.py [修改] 【总结】保留精确指纹，窄化识别可信的耗时变化。
├── agent_runner_attempt_recording.py [修改] 【总结】用真实工作树状态区分确认、进展和停滞。
└── run_agent_execution_loop.py [修改] 【总结】确保各检查入口共享本轮状态且不越过预算。
tests/
├── test_agent_runner_check_progress.py [新增] 【总结】核对连续次数、阶段、摘要噪声、未知指纹和人工指令。
├── test_agent_runner_recovery.py [核对] 【总结】覆盖不同失败输出、恢复与低预算。
└── test_agent_runner_run_once_commit.py [核对] 【总结】验证原有暂存和提交行为。
docs/guides/agent-runner.md [修改] 【总结】说明确认条件、边界和失败交接。
mkdocs.yml [核对] 【总结】保持指南与评测说明可发现。
```

基线回放还确认撤销认领后旧执行者会追加一次执行和两次检查。外部检查失败后和下一轮恢复开始前复用现有认领核验，失权沿用既有终止路径。额外检查只读已有认领，不改变认领归属或延长预算。

### 7.3 Executor Drift Guard

先运行 `rg -n 'assess_check_failure|_handle_external_check_failure|seen_check_failure_snapshots|recovery_stalled|worktree_change_fingerprint' src/backend tests`。查全多处调用和异常入口，避免在各阶段重复写逻辑。保持四层依赖。禁止改上游题目、判分、预算或现有守卫来消除失败。若主线已解决，记录复现对照并回报差异。

### 7.4 Flow

```mermaid
flowchart TD
    F[外部检查失败] --> H{人工要求或失权}
    H -->|是| S[按原规则停止]
    H -->|否| E{完全重复}
    E -->|是| T[沿用现有停滞与交接]
    E -->|否| D{同一阶段同树仅摘要耗时变化}
    D -->|否或未知| O[按原策略和剩余预算诊断]
    D -->|是| C{连续第三次仍失败}
    C -->|是| T
    C -->|否| B[预算内保留一次确认机会]
```

无数据库变更。No interactive prototype file changes in this PRD.

### 7.5 Risk Classification Register

| 变化 | 等级 | 判定依据 | 介入 | 验证 |
| --- | --- | --- | --- | --- |
| 有限确认与停止 | R3 | 过早终止会丢失可恢复交付 | 人确认及独立验证 | rv-1 |
| 诊断与工作树 | R2 | 误把新失败视作重复 | 自动 | rv-2 |
| 总预算与未知输入 | R2 | 可能放大资源消耗 | 自动 | rv-3 |
| 认领与人工处置 | R3 | 旧执行可能越权写入 | 既有授权不变，独立验证 | rv-4 |
| 操作说明 | R1 | 误读停止原因 | 自动 | 文档构建 |

### 7.6 Realistic Validation Plan

在 `tasks/evidence/P1-BUG-20261214-132704-recover-checks-by-progress/scripts/` 准备独立夹具。本地主线固定评测器使用已合入的 CLI，源码仓的 `base` 和 `trial` 是可还原的本地引用。每次使用新的输出目录。真实运行入口使用隔离 HOME、临时 Git 任务仓与裸远端、SQLite、受控 gh 及外部执行器，临时 Issue 123 只在本地存在。检查脚本记录阶段、调用次序及原始输入。禁用实际模型、真实推送和外部认领。

```yaml
- id: rv-1
  behavior: "持续故障与第三次才恢复的任务，前两次失败都只改变了耗时"
  reviewer: human
  presentation: "tasks/evidence/P1-BUG-20261214-132704-recover-checks-by-progress/rv-1-review.txt"
  real_entry: "uv run kc eval replay --suite recovery-behavior --baseline base --candidate trial --output-dir out --json"
  expected: "持续故障至多检查三次就停止当前无效循环。第三次恢复的任务完成必要验证并交付一次。"
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "使用合入主线的评测器和原题集。仅替换执行器、故障响应和外部 GitHub。相同前缀、真实 Git、预算足够，关闭备用执行器。"
  critical_value_source: "受控检查命令的调用序列、故障阶段计数、尝试历史、裸远端提交内容和 PR 记录。"
  must_cross: "固定评测器 → 两版真实编排 → 检查结果判定 → 恢复循环 → 最终验收与交付读回"
  forbidden_bypasses: "不得调整题目、伪造计数、跳过暂存后或最终验证。不能在第二次失败时提前查询第三次响应。"
  fresh_state_probe: "新进程核对前两次受控输入与工作树无差别，两题均实际执行第三次检查。持久失败少于基线，延迟恢复实际推送正确改动且仅交付一次。"
  final_tree_evidence: "rv-1-review.txt 绑定评测器、题集、两版树、故障阶段和全程计数，列出交付依据。策略或验证链修改后重跑。"
  negative_control: "用隔离候选只剔除耗时后沿用完全相同失败的停止条件。另跑原始未修复提交。"
  expected_fail: "前者漏掉延迟恢复，被判 REGRESSION。原版本在持续漂移时未能在三次内收敛。"
- id: rv-2
  behavior: "第二次就恢复，或执行中改变了失败用例、断言值或工作树内容"
  reviewer: verifier
  real_entry: "uv run kc eval replay --suite recovery-behavior --baseline base --candidate trial --output-dir out --json"
  expected: "正常恢复继续交付。真实变化单独诊断，不因旧失败提前停止，交付内容与最终工作树一致。"
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "沿用上游独立场景。在受控 Agent 中实际改写仓库文件。分别改变用例、权限断言的数值和文件内容。"
  critical_value_source: "原始检查进程输出、受控操作日志、Git 内容摘要与远端提交中的实际文件。"
  must_cross: "执行器和命令 → 工作树指纹 → 新旧失败判定 → 真实提交与发布"
  forbidden_bypasses: "不直接填入指纹或把所有数字、路径和退出码统一抹掉。不以尝试次数替代交付证明。"
  fresh_state_probe: "从新克隆比对交付内容，逐项确认真实变化后的新失败没有沿用旧计数，必要检查执行且无多发。"
  final_tree_evidence: "rv-2-progress.json 记录最终树、独立子例的原始差异和交付读回。归一化或工作树逻辑更新后重录。"
  negative_control: "额外在同一阶段先出现两次耗时漂移，第三次仅改变断言中的权限位，再恢复。"
  expected_fail: "若断言被忽略，第三次会被当成相同故障而停滞。此时本例失败。"
- id: rv-3
  behavior: "两次输出完全相同，或剩余预算不够再试一次"
  reviewer: verifier
  real_entry: "kc run --repo . --issue 123 --progress"
  expected: "保持原有完全重复时的停止行为。预算用完就按原规则收尾，不增加尝试、切换或发布权限。"
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "隔离仓库内使用受控 gh、外部执行器和真实检查脚本。分别运行完全相同输入、零次恢复、只余一次恢复及指纹读取失败。"
  critical_value_source: "从仓库配置、实际命令计数、尝试历史、诊断与受控远端记录取得预算和结果。"
  must_cross: "真实 run 入口 → 配置解析 → 失败快照与剩余预算 → 停滞或既有耗尽处理"
  forbidden_bypasses: "不直接调用判定函数，不通过调高上限或屏蔽检查过关，不能把未知工作树当成未变。"
  fresh_state_probe: "进程外读回各组调用。完全相同且预算充足时第二次后停滞。零次及一次恢复分别不超过一次、两次故障检查。未知指纹保留原降级。"
  final_tree_evidence: "rv-3-budget.json 保存最终树、配置摘要、各组阶段与终态。预算处理变化后重录。"
  negative_control: "同样漂移输入恢复为充足预算并在第三次成功。"
  expected_fail: "仍按低预算中止、或低预算偷偷追加确认都会失败。"
- id: rv-4
  behavior: "检查明确要求人工处理，或人工在下一次操作前接管"
  reviewer: verifier
  real_entry: "kc run --repo . --issue 123 --progress"
  expected: "立即遵循人工决定。旧执行不为确认故障追加检查、推送或发布成功。"
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "通过真实检查脚本输出已有人工操作指令。另一例由受控 gh 在失败后改变认领归属，保留生产认领和写入检查。"
  critical_value_source: "外部脚本的指令、受控认领变更时间顺序、检查记录、Git 远端和写请求。"
  must_cross: "真实 run 入口 → 人工指令解析或认领核对 → 既有停止路径 → 远端读回"
  forbidden_bypasses: "禁止模拟内部停止异常、只看文字终态，或将人工接管误当额度与暂时故障。"
  fresh_state_probe: "独立读取指令或接管之后的命令和远端状态，确认无追加确认、违规写入或虚假交付，既有必要交接记录不算成功。"
  final_tree_evidence: "rv-4-stop.log 绑定最终树、触发前后调用和远端状态。认领或诊断优先级变化后重跑。"
  negative_control: "仅移除人工干预，在独立同类任务中让下一次检查成功。"
  expected_fail: "无人工干预时仍不能交付，或干预后旧执行继续操作，均失败。"
```

先核对上游版本和原始输入，再核对指纹、预算、认领、提交和写入。补测 stdout、stderr、不同退出码、多命令与非摘要数字。运行 `uv run pytest -o addopts= -q tests/test_agent_runner_recovery.py tests/test_agent_runner_run_once_commit.py`、新增定向测试、`just test` 和 `uv run mkdocs build --strict`。独立回放须证明真实改善，无法判定时保留阻塞。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P1-FEAT-20261214-132650-replay-runner-recovery
- Gate type: hard
- Sequence: via-main
- Notes: 在固定评测器合入主线并验证退化反例后开工，不用同一改动中的判分认可自身。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（本地真实编排和 Git，故障与外部响应受控，未验证线上效果）

1. 读两条任务前两轮的失败证据，确认此时无法区分未来结果。
2. 查看第三次调用。持续故障结束当前重试，延迟恢复进入正常验证。
3. 在独立终端演示中核对两侧调用总量、交付提交和一次成功发布。检查上限与原来一致。

| 项目 | 打开 | 执行者先核对 |
| --- | --- | --- |
| rv-1 继续或停止 | `cat tasks/evidence/P1-BUG-20261214-132704-recover-checks-by-progress/rv-1-review.txt` | 同前缀两题的第三次结果相反，故障少跑且延迟恢复确实交付。 |

rv-2 至 rv-4 由独立 verifier 复核，不要求人工逐条重跑。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-BUG-20261214-132704-recover-checks-by-progress/` 保存验证计划、`evidence.json`、实际命令与远端记录、独立验证报告和 `P1-BUG-20261214-132704-recover-checks-by-progress.evidence-report.md`。报告以 `## 人审导航 / Human Review Navigation` 开头，给出上述入口、交付 PR 和 CI 链接。先展示 rv-1 和 rv-4 的正反证据，再列 rv-2、rv-3 和常规回归。独立 PASS 后按证据填执行项。

### Human-Confirmed

- [ ] 核对 rv-1 的呈递，接受原预算内一次确认及完全相同输出的原停止规则。

### Behavior Acceptance

- [x] 保留原始证据、完全相同失败处置、工作树未知时的降级和正常验证。
- [x] 不追加恢复额度或切换权限，不改变认领和人工优先级。

### Validation Acceptance

- [x] rv-1 经固定评测器确认改善，延迟恢复不丢交付，拒绝错误候选。
- [x] rv-4 真实运行入口在明确人工处理或失权时停止。
- [x] rv-2 与 rv-3 的进展、低预算、未知指纹和完全重复对照符合预期。

### Documentation Acceptance

- [x] 已核对恢复指南、导航、定向回归、核心测试与文档构建。

## 10. Functional Requirements

- FR-1：保留精确失败识别，另行识别同一检查中仅有可信耗时变化的连续故障。
- FR-2：有预算才确认一次，持续失败时停止当前无效循环，沿用原处置。
- FR-3：保留真实进展与延迟恢复的交付机会，完成原有验证。
- FR-4：认领、人工指令、上限和已完成状态不因新逻辑失效。
- FR-5：结果可通过原有诊断与独立对照追溯，不改变公共输出协议。

## 11. Non-Goals

不泛化到任意日志语义，不新增服务、公共命令、模型调用或跨轮重试账本。不追跑历史任务。

## 12. Risks And Follow-Ups

计时噪声以外的差异仍可能引发重复检查。先保留差异并记录样本。若发生提前停止、意外写入或新增真实接管，撤回新增判定，保留原有指纹与交接，按任务统计影响。

## 13. Decision Log

| ID | 选择 | 放弃 | 原因 |
| --- | --- | --- | --- |
| D-01 | 精确路径保留，耗时变化单独判定 | 全量删除数字 | 权限、断言和状态码是有效信号。 |
| D-02 | 有剩余预算才再确认一次 | 第二次一律停止或把预算用完 | 兼顾延迟恢复和重复成本。 |
| D-03 | 等独立评测器合入 | 同一候选修改评测和策略 | 让两版接受同样判分。 |

### Final Reconciliation

- Interpretation: 同一工作树和检查阶段内，同一 pytest 故障仅改变汇总耗时时，连续三次仍失败就停止该轮恢复。持续故障从 5 次降到 3 次，完全相同的失败仍在第 2 次停止。第三次才恢复的任务保留了暂存后复验与一次交付。保留这次确认机会的取舍待人工确认。
- Public behavior and contracts: 停滞记录补充阶段和次数，仅识别同一输出流中带失败用例的 pytest 末尾汇总。恢复前复查认领。保留原始证据、配置、预算、CLI 接口、数据结构对外契约和权限边界。
- Related PRD status: #602 已通过 #607 合入主线。基线、固定题集与判分均取自 `6989ade3`。此次未改动上游评测器、#599 的修复后验证流程和其他待办。
- Requirements and risks: 八题回放保留全部 5 个预期交付，减少 4 次检查。12 组补充 CLI 场景核对了重试边界、独立远端读回和受控接管后的停写。未测线上接管率，不中断已经在执行的命令，不保证更晚才恢复的故障能交付。
- Reconciled differences: 首轮独立复核发现 CLI 夹具目标值有误。检查与独立克隆现均要求目标文件精确匹配，12 组均已重录并通过独立复核。见[验证报告](../evidence/P1-BUG-20261214-132704-recover-checks-by-progress/P1-BUG-20261214-132704-recover-checks-by-progress.evidence-report.md)和[人工审阅清单](../evidence/P1-BUG-20261214-132704-recover-checks-by-progress/human-review-checklist.md)。归档时执行侧已完成，人工验收单独记录。

## Change Log

### 2026-12-14 核对上游并补齐接管边界

- 类型：实施路径
- 原文：上游回放待合入，仅核对执行循环。
- 变更后：#602 已经由 #607 合入。在外部检查失败后和恢复等待结束时复用既有认领核验。
- 原因：主线回放发现失去认领后，旧执行者仍追加一次执行和两次检查。
- 影响：满足 rv-4，未修改认领协议、费用额度或交付权限。
- 审核：回放和独立 CLI 均确认接管后没有追加执行、检查或远端写入。

### 2026-12-14 核对长任务的 pytest 汇总

- 类型：验收反例
- 原文：结构明确的 pytest 结果摘要耗时，样例只覆盖秒数。
- 变更后：补测分钟级任务的双重耗时、两处不符的反例和暂存后失败。
- 原因：项目使用的 pytest 会在秒数后另列整秒时长。两处不符时保留完整原文。
- 影响：仍只根据明确的失败摘要判断，不清除诊断中的数字或任意时间字符串。
- 审核：已核对长任务、暂存检查以及不一致的时长反例。

### 2026-12-14 直接运行场景必须匹配目标文件

- 类型：验证证据
- 原文：核对交付结果与末次受检工作树内容相同。
- 变更后：检查脚本和新克隆分别要求 answer.txt 的内容精确等于 done 加换行。rv-3 的文件名按结构化证据改为 rv-3-budget.json。
- 原因：独立复核发现补充 CLI 夹具沿用了另一任务的文件内容，仅检查一致性会放过共同错误。
- 影响：重录直接入口场景，不改产品代码、固定题集或判分。
- 审核：已重新核对全部 12 组和 3 个成功交付的远端内容，独立复核通过。
