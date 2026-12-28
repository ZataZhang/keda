# PRD: 定位任务中断原因并从安全步骤接续

- GitHub Issue: https://github.com/ZataZhang/keda/issues/784

> ✅ **交付前置**：无，可独立实施。以 §8 Delivery Dependencies 为准。

> ⏸️ **验收状态**：验证阻塞。以 §9 Acceptance Checklist 为准。

> Part A 供维护者确认行为与边界，Part B 供实现者和独立验证者使用。

## Feature Overview (功能一览)

**现在**　维护者看到实现失败，还得翻子任务日志才能知道卡在检查、取证还是发布。

**改动**　先查看任务停在哪一步、已保留什么、谁能继续，再按确认的范围接续。

**范围**　只处理现有 Issue 交付链。保留权限、预算、验证和合并条件。

- **定位失败**（FR-1）显示最后有效进度和仍需处理的原因。
- **按步继续**（FR-2）仅重做失效或尚未完成的步骤。
- **守住执行权**（FR-3）操作过期或远端结果不明时停止写入。
- **批量预览**（FR-4）按仓库列出异常和可选操作。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

现有恢复入口已能接续特定中断和发布失败，但普通子步骤失败可能只留下父步骤的失败摘要。草稿存在也无法证明当前提交通过了验证。

### Interpretation (解读回显)

下表逐行对应 §7.6 的验收场景。修改任一输入或结果时，同步修改相应的验证预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 同一提交只有取证步骤失败，预览后确认接续两次 | 只启动一次取证，保留已通过的检查和原草稿，后续仍需独立验证。 |
| 🤖 自动验证 | 实现显示成功，但监督额度已经用完，随后分支又出现新提交 | 显示监督额度耗尽和新旧版本，旧通过记录失效，未产生新的修复费用。 |
| 🤖 自动验证 | 预览后他人接管，或上轮远端评论失去回执 | 接管后不再派发，回执不明时要求核对，重复评论和越权写入均为零。 |

**我默默定了这些**

- 可能改代码、发布或调用付费验证者的动作必须单独说明影响。
- 批量默认只预览。安全批量仅限已授权、不改源码且不调用付费模型的本地检查或取证。必须在预览中列明必要的认领和续租记录，禁止其他远端写入。

**我理解为不做**

- 不自动合并、代签通过或覆盖本地工作。
- 不改变需求基线和现有授权。

若无法证明前一步仍有效，任务就不能从后一步起跑。能证明的工作必须保留。

**实现前确认：** 可以先修正文案再选择。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

每项得到一条有依据的下一步。需要人工判断时列出缺少的事实和复查条件。

### Measurable Objectives

三组固定样本均定位到实际中断步骤。预览业务写入、重复派发、越权写入和跨版本沿用签字均为零。

## 2. Human Review Map (介入与风险地图)

### 什么情况下允许跳过已经做完的工作？

重跑整单既浪费费用，也会覆盖已有进度。只看草稿或旧的成功记录又可能跳过必要检查。

**请确认：** 是否仅在执行权明确、输入与检查点匹配且剩余额度足够时，从最早未通过的步骤继续？

**实现前选择：** 请勾选认可的方案，或直接修改建议。

- [ ] 采用逐步复用，无法证明安全时先核对或重新验证（推荐）

**验收：** 对照两次确认记录，取证只启动一次，检查未重跑，独立验证依然待完成。

### 自动门禁，不需要逐项人工审阅

覆盖旧版本失效、预算耗尽、交接竞态、回执不明及跨仓隔离。

### 本次明确不涉及

不自动合并、代签通过或覆盖本地工作。不改变需求基线和现有授权。

## 3. Usage And Impact After Implementation

维护者在命令行先诊断单项或预览一仓，再确认某个步骤。调用方读取机器结果，按每项回执判断是否受理。审阅者沿用原草稿和当前提交的独立证据。

### Impact On Existing Behavior

旧的单项恢复、指定分支与解除阻塞保持原义。旧记录缺字段时只给能证实的事实。

## 4. Requirement Shape

- Actor: 维护者、主 Agent、独立审阅者。
- Trigger: 失败、阻塞、失去认领或出现未确认的外部操作。
- Expected behavior: 先查看任务停在哪一步、已保留什么、谁能继续，再按确认的范围接续。
- Scope boundary: 只处理现有 Issue 交付链。保留权限、预算、验证和合并条件。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线 `911c604f`。以下为已有路径，§7 中标注新增的内容均为目标契约。

Existing Path / Reuse Candidates — `recover_publish.py` 已持有 Issue 和工作树锁，`issue_recovery.py` 处理特定监督与修复，`delivery_continuation.py` 识别唯一孤立执行。`issue_prd_resume.py` 校验已发布材料，`agent_recovery_diagnosis.py` 提供故障信号。保留更严的拒绝规则。

- Architecture Constraints — API 只依赖 core，沿现有装配入口调用引擎和存储。仓库 ID 与 Issue 号共同定位，远端标识须经过映射。沿用现有工作流记录、认领、外部操作和配置存储，不新增业务表或平行验收账本。
- Frontend Impact — No frontend impact。此处只交付 CLI 与 core，Console 消费方由独立 PRD 覆盖。
- Existing PRD Relationship — 复用归档 agent-interruption-recovery 和 daemon-crash-reconciliation-session-resume。待办 recovery-failure-evidence 传递反例，prd-goal-drift-recovery 负责目标边界，verifier-led-repair 负责纠错。
- Potential Redundancy Risks — 所有入口共享一份判断，禁止解析日志猜审批或建立第二套签核规则。

## 6. Recommendation

### Recommended Approach

先让人验证每一步的依据。相比完整重派，增加只读查询成本，预期减少重复实现与取证，通过真实调用次数核算。

### Proposed Solution Summary (实现机制)

用 core 的恢复计划连接只读判断与既有入口。标识只校验预期，不能当作权限凭证。

### Alternatives Considered

采用有效检查点接续。放弃重跑整条实现链，因为子步骤失败时已有成果仍有价值。

采用持锁复查。放弃凭预览直接派发，因为确认前可能换人或换版。

## 7. Implementation Guide

本节是随实现更新的实施指南（living implementation guide）。以真实入口和验收结果为准。路径变化时更新锚点，改变已确认行为前重新确认并记入 Change Log。

### 7.1 Core Logic

1. 单项新增 `--diagnose`（只读，成功返回 0）、`--dry-run`（预览，成功返回 10）和 `--apply-plan`，支持 `--json`。保留原 `--issue` 行为。新增 `--all-failed` 与单项互斥，限定一个显式仓库，按当前失败、阻塞、待核对去重。只允许预览或同时指定 `--safe-only --apply-plan`。非法组合退出 2，权限不足 4，冲突 5。部分完成保留逐项明细并以非零和现有错误信封汇总。
2. 输出版本、repo_id、issue_number、plan_id、当前状态、可信进度、历史结果及版本、父子执行标识、reason、action、owner、等待条件、剩余预算、影响、safe 和跳过原因。缺值用 unknown，摘要脱敏。批量文件取自预览 JSON，允许删项，仅接收原始三元组（仓库、Issue、plan_id），拒绝重复、越仓与自定义动作。标识绑定动作、影响、权限和事实版本，忽略刷新时间等噪声。
3. 先判人工接受、关闭、合并、接管、取消和活跃持有者，再判所有权、租约、进程与外部操作。未知写入按稳定标识查远端，确认已完成只补交接，未证实则 reconcile。不得仅凭超时重发或清除阻塞。多候选、不可读、旧进程未停或归属不明的脏改动均停止。
4. 沿当前交付的实际父子关联下钻，优先仍有效的最深失败节点。多分支无法唯一定位则列出候选。核对发布基线、附件、允许的 WIP 与上游接续。材料实变交人，不自动改基线。核对本地、远端、草稿 head、工作树内容、流程版本、检查配置、证据及签字的适用版本。新提交使旧签字失效，重验受影响步骤，预算不重置。
5. 结果包括 wait、reconcile、repair_environment、resume_check、resume_evidence、resume_verifier、resume_publish、resume_supervision、repair_code、request_human。环境缺失、明确缺陷、审核事故分别给出修环境、修代码、重新独立验证的建议。仅在既有权限及预算内支持单项接续，缺少执行入口时明确不可执行。批量到安全步骤边界即停，不连带触发后续发布。
6. 在既有锁内复查，变化返回冲突与新诊断，不自动换动作。认领与派发复用持久化执行身份，竞争者只读已有结果。副作用前复核所有权，崩溃窗口无法证明未执行即转对账。保持 CLI、schema、Windows 与 macOS 兼容，更新随包技能。

**步骤选择示例**

| 观察到的事实 | 计划与边界 |
|---|---|
| 父步骤报实现失败，子步骤是本地检查缺少依赖 | 先修环境。依赖就绪后只补检查。持续有断言反例则转代码修复。 |
| 取证缺失，检查输入仍有效 | 从取证继续。按原计划核对必需的证据，辅助材料不能替代缺失项。 |
| 独立验证进程超时，未形成有效结论 | 标明验证事故。在剩余额度内安排独立复验，不给产品判红或判通过。 |
| 发布遇到限流，远端已有同版本草稿 | 先核对草稿、检查和外部操作，必要时只接续监督。等待额度恢复不重跑实现。 |
| 已发布材料与分支不一致 | 区分已允许的接续变更和真实需求变更，不能证明等价时交给维护者核对差异。 |

安全项要求现有步骤契约能证明无源码修改、付费调用和交付副作用，不凭步骤名称推断。允许既有、已授权且在预览里明确披露的认领和租约维护。未获授权、租约结果未知或自定义命令影响不明时排除。只读查询连认领也不得写。回读单独统计认领、续租和交付操作，校验各自归属与次数。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/issue_recovery.py [修改] 【总结】汇总事实、原因和可执行步骤
├── src/backend/core/use_cases/delivery_continuation.py [修改] 【总结】验证父子关系和接续输入
├── src/backend/core/use_cases/recover_publish.py [修改] 【总结】持锁复查与发布对账
├── src/backend/api/cli_typer_recover.py [修改] 【总结】声明选项互斥与帮助
├── src/backend/api/cli_parsed_commands/runner.py [修改] 【总结】解析计划并返回逐项回执
├── tests/test_recover_publish.py [修改] 【总结】覆盖竞争、重复和未知写入
├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md [修改] 【总结】同步调用示例和退出码
└── docs/guides/agent-runner.md [修改] 【总结】记录可恢复范围和版本失效规则
```

### 7.3 Executor Drift Guard

文件清单是起点。先定位入口与隐藏调用方，核对旧路径及兼容测试。禁止仅修改一处展示或跳过已有校验。

```sh
rg -n 'recover_command|recover_failed_publish|DeliveryContinuation|resume_supervision|blocked_continue|runner_external_operations' src/backend tests
uv run kc schema --json
just test
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
  A[读取任务] --> B{接管或未知写入}
  B -->|是| C[停下并说明依据]
  B -->|否| D[核对输入和最早缺口]
  D --> E[预览]
  E -->|确认| F{锁内事实仍匹配}
  F -->|否| C
  F -->|是| G[仅接续授权步骤并回读]
```

### 7.5 Risk Classification Register

| Change point | Tier | Decisive dimension / override | Intervention | Oracle / gate |
|---|---|---|---|---|
| 步骤复用和幂等 | R3 | 会启动外部执行 | 人工确认边界 + 独立复核 | rv-1 |
| 版本与预算 | R2 | 可能跳过验证 | 自动验证 + 独立复核 | rv-2 |
| 接管与未知写入 | R2 | 并发可能重复发送，沿用已有禁止越权边界 | 自动验证 + 独立复核 | rv-3 |
| 文档、旧入口兼容 | R1 | 说明漂移会误导操作 | 执行者 | 对照帮助、测试和文档差异 |

### 7.6 Realistic Validation Plan

每例使用独立临时 HOME、注册为 demo 的受控仓库、本地 bare 远端、真实 Git 工作树和独立 SQLite。先用真实交付入口产生节点历史，按用例控制外部响应。禁止连日常数据库、生产 GitHub 或依赖私人现场。替身协议须对照仓库已有契约。外部实测仅限另行授权的沙箱，记录替身未覆盖的行为。

实现后在隔离夹具执行目标命令。由夹具将预览返回的 plan_id 原样赋给 PLAN_ID，将批量 JSON 保存到 PLAN_FILE 指向的临时文件，断言预览退出 10。组内参数化检查失败、验证事故、发布限流、合法上游接续与材料实变，记录原因及拒绝路径。

```yaml
- id: rv-1
  behavior: "同一提交只有取证步骤失败，预览后确认接续两次"
  expected: "只启动一次取证，保留已通过的检查和原草稿，后续仍需独立验证。"
  reviewer: human
  presentation: "tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/demo.mp4 与 tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/rv-1.md。对照两次确认记录，取证只启动一次，检查未重跑，独立验证依然待完成。"
  real_entry: "先用 uv run kc recover --repo-id demo --issue 41 --dry-run --json，再用原 plan_id 并发运行两次 uv run kc recover --repo-id demo --issue 41 --apply-plan \"$PLAN_ID\" --json。"
  mock_boundary: "仅在 gh 和模型进程边界提供有状态替身，保留真实入口、工作流、Git、认领、预算与持久化。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "真实父子节点、检查输入摘要和 CLI 的 plan_id"
  must_cross: "CLI → 恢复判断 → 认领与工作树锁 → 子流程 → 检查点落盘 → 独立验证入口"
  forbidden_bypasses: "不直调内部函数、不预填结论、不绕过认领、不只查返回码。"
  fresh_state_probe: "新进程核对回执、调用轨迹和草稿 ID，取证一次、实现零次、无重复草稿。"
  final_tree_evidence: "rv-1.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
  negative_control: "夹具撤销检查输入证明，再用旧计划申请接续。"
  expected_fail: "若仍从取证开始、跳过检查或两个请求都派发则失败。"
- id: rv-2
  behavior: "实现显示成功，但监督额度已经用完，随后分支又出现新提交"
  expected: "显示监督额度耗尽和新旧版本，旧通过记录失效，未产生新的修复费用。"
  reviewer: verifier
  real_entry: "uv run kc recover --repo-id demo --issue 42 --diagnose --json，再用 uv run kc recover --repo-id demo --all-failed --dry-run --json 比较两次输出。"
  mock_boundary: "仅在 gh 和模型进程边界提供有状态替身，保留真实入口、工作流、Git、认领、预算与持久化。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "父执行、监督尝试、远端新 head 和基线"
  must_cross: "CLI 单项和批量 → 版本与预算检查 → 只读输出"
  forbidden_bypasses: "不直调内部函数、不预填结论、不绕过认领、不只查返回码。"
  fresh_state_probe: "重新打开数据库及 Git，确认预算、标签、认领、工作树和调用数不变。"
  final_tree_evidence: "rv-2.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
- id: rv-3
  behavior: "预览后他人接管，或上轮远端评论失去回执"
  expected: "接管后不再派发，回执不明时要求核对，重复评论和越权写入均为零。"
  reviewer: verifier
  real_entry: "先用 uv run kc recover --repo-id demo --all-failed --dry-run --json 保存清单，改变认领或丢弃响应，再运行 uv run kc recover --repo-id demo --all-failed --safe-only --apply-plan \"$PLAN_FILE\" --json。"
  mock_boundary: "仅在 gh 和模型进程边界提供有状态替身，保留真实入口、工作流、Git、认领、预算与持久化。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "同号异仓任务、接管记录、远端已受理的操作标识"
  must_cross: "批量过滤 → 逐项加锁复查 → 外部操作查证 → 回执"
  forbidden_bypasses: "不直调内部函数、不预填结论、不绕过认领、不只查返回码。"
  fresh_state_probe: "新消费者核对远端评论 ID、原执行写次数、两仓认领和检查点。分测已找到、未查清、无权限。"
  final_tree_evidence: "rv-3.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
```

失败先检查仓库映射、执行关系、远端标识和检查点输入。用例只在测试边界制造反例，禁止给产品加故障开关。保留首个失败及完整尝试次数。

### 7.9 External Validation

No external validation required; repository evidence was sufficient.

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 从最新 main 建分支，先合入本需求并验证兼容性。看板和守护进程分别基于已合入的契约实施，可独立交付。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（交付时单独录制，逐步加字幕。以下均使用真实产品入口，远端及模型采用可控替身，画面标注「mock，未验证」，无需真实账号。）

1. 打开中断任务，展示实现与取证的不同结果。
2. 预览保留和重做的步骤，连续确认两次。
3. 重新查询执行记录，对照原草稿和验证状态。

| 要看的结果 | 呈递物（实施时生成，仓库根目录执行） | 快速复核 |
|---|---|---|
| 只启动一次取证，保留已通过的检查和原草稿，后续仍需独立验证。 | 本地 `open "tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/demo.mp4"`，记录见 `tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/rv-1.md` | 对照两次确认记录，取证只启动一次，检查未重跑，独立验证依然待完成。 |

只交独立验证者核对的组为 版本与预算、接管与未知写入。详见 §9.2。

### 9.2 Acceptance Evidence Package

产物目录 `tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/`。先呈递 rv-1 的前后对照、反例和录屏，再列 rv-2、rv-3 的独立回读，最后附兼容检查与文档差异。仅三项编号，辅助材料不另起编号。`P0-FEAT-20261226-235503-issue-recovery-plan.evidence-report.md` 以「人审导航 / Human Review Navigation」开篇，镜像 §9.1 和可用的 PR、CI 链接。每份记录关联候选提交、最终 tree、用例和脱敏原始输出。

### Human-Confirmed

- [ ] 采用逐步复用，无法证明安全时先核对或重新验证。依据为 rv-1.md 中的前后对照和人工意见。
- [ ] 已审阅 §9.1 主演示和呈递物，确认与解读一致，记录验收人意见。

### Architecture Acceptance

- [ ] 核对 §7.2 差异及入口调用链，确认所有入口共享一份判断，禁止解析日志猜审批或建立第二套签核规则。

### Dependency Acceptance

- [ ] 记录基线提交和依赖核对结果，满足 §8 的顺序，未引入新服务或独立存储。

### Behavior Acceptance

- [ ] 只启动一次取证，保留已通过的检查和原草稿，后续仍需独立验证。见 rv-1.md。
- [ ] 显示监督额度耗尽和新旧版本，旧通过记录失效，未产生新的修复费用。见 rv-2.md。
- [ ] 接管后不再派发，回执不明时要求核对，重复评论和越权写入均为零。见 rv-3.md。

### Documentation Acceptance

- [ ] 核对 §7.2 中的文档与实际入口差异，示例包含拒绝、无权限和恢复后的结果。

### Validation Acceptance

- [ ] 在最终干净提交执行 §7.6 全部真实入口，报告逐项记录关键值来源、跨越的边界、新进程回读和反例。附 `just test` 结果与独立 verifier 结论。相关变更或矛盾现场使原证据失效。

### Delivery Readiness

- [ ] 独立 PASS 后只勾有证据的执行项，完成 §13 对账。验证事故记为 REVIEW_INCIDENT / INCONCLUSIVE，限额内仍未解决时仅可阻塞归档，保留空框并填 Validation blocker 与 Validation follow-up。
- [ ] 有 PR 时在证据评论呈递 §9.1，完成消息原样包含 §9.1 与产物入口，不代签人工项。

## 10. Functional Requirements

- FR-1: 显示最后有效进度和仍需处理的原因。沿父子执行关联定位失败，保留历史、证据版本、下一责任方与停止条件。
- FR-2: 仅重做失效或尚未完成的步骤。输入不匹配时退回最早需重验处，不能沿用旧验收或重置预算。
- FR-3: 操作过期或远端结果不明时停止写入。重新核对认领和外部操作，旧执行者失权后不能继续写。
- FR-4: 按仓库列出异常和可选操作。批量执行只接受预览内明确选中的安全项，输出逐项回执。

## 11. Non-Goals

- 不自动合并、代签通过或覆盖本地工作。
- 不改变需求基线和现有授权。

## 12. Risks And Follow-Ups

远端读不全会增加核对量，按缺失字段统计。远端未提供原子保证时对不确定结果保守停写。支持更多自定义工作流需先证明接续契约。

## 13. Decision Log

| ID | 问题 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 复用粒度 | 有效检查点接续 | 重跑整条实现链 | 子步骤失败时已有成果仍有价值 |
| D-02 | 并发 | 持锁复查 | 凭预览直接派发 | 确认前可能换人或换版 |

### Final Reconciliation

- Interpretation: 已新增诊断、预览和计划确认入口；失败节点只在现有发布、监督或实现恢复入口有明确路径时映射为候选动作。逐步复用、预算/新提交判定和安全批量执行尚未完成，未改变原验收要求。
- Public behavior and contracts: Typer 与 argparse 已同步新增旗标，机器输出采用现有 JSON envelope；旧 `kc recover --issue` 保持原入口。专项恢复、CLI schema 与随包 skill 测试本轮实跑 96 passed。批量确认仍 fail-closed，因为现有接续会重排 Issue，尚无满足 safe-only 边界的步骤契约。
- Related PRD status: 未引入服务或业务存储；复用现有 workflow store、恢复入口和锁。
- Requirements and risks: 本轮责任方推导、批量预览 parser 和 CLI schema 专项 39 passed；rv-1/2/3 隔离探针分别通过，manifest 复跑 3/3 passed，且 `CI=1 just test` 实际运行 AST 增量套件 5,512 passed。rv-3 只证明接管提交漂移后的旧计划冲突拒绝与新进程回读；评论保存后丢回执、隔离 forge 权限分支仍未执行。完整 §7.6 真实入口验收及独立 verifier 尚未完成。
- Reconciled differences: `owner` 现按动作返回 `runner`、`human` 或 `none`，并由文档说明；无 `--issue` 的批量预览 parser 现有回归覆盖。`--all-failed` 仍只预览每个 Issue 的最新失败工作流；批量确认仍 fail-closed，因为当前没有可认证的无源码修改、无付费调用和无交付副作用步骤契约，也未实现原预览三元组选项文件、逐项持锁复查和回执。单项 apply 仍复用既有恢复入口，失败取证专用双次确认尚未验证。
- Validation blocker: 本轮 manifest 自检的三条命令均通过，`CI=1 just test` 的 lint 与 AST 增量测试实际运行 5,512 项并通过；这些结果仍没有覆盖 rv-1 双次远端 apply-plan/原草稿回读、rv-2 完整监督服务入口、rv-3 评论保存后丢回执/评论 ID 回读/权限分支。独立 HOME 下 `gh auth status` 已记录为 exit 1（未登录），当前没有可路由真实 CLI `gh` 子进程的隔离 forge；因此没有对真实 GitHub 写入。主演示与独立 verifier 未运行。安全批量步骤契约与选择文件/锁内复查/回执行为仍未实现。所有 executor-owned Acceptance Checklist 项保持未勾选。
- Validation follow-up: 需要隔离 forge 与可路由配置后，在真实 `kc recover` apply 调用中执行评论保存后丢弃响应及权限拒绝，并以新进程读回操作标识、评论 ID、认领和写入计数；完成 rv-1 双次确认及草稿回读、rv-2 实际监督入口、主演示后，运行最终干净提交上的完整 §7.6 验证与独立 verifier。FR-4 还需实现并验证可认证安全步骤契约、预览 JSON 三元组选择、逐项持锁复查和逐项回执。不得将本轮 manifest 3/3 或测试通过替代上述行为证据。

### Recovery attempt 9 · 修正证据分项并重放当前验证
- Type: validation
- Before: rv-1 manifest 命令夹带 rv-2/测试输出边界，证据目录存在分项探针但需重新核对当前工作树可复跑性；此前 `evidence.json` 按本地证据策略被忽略。
- After: manifest 的 item 1 命令收敛为只输出 rv-1 的真实 CLI 探针；item 2 独立运行同一探针的 `--item 2` 预算场景。重新运行 rv-1 和 rv-2 分项探针后，`kc evidence check` 实际复跑三项并报告 3/3 passed。恢复/CLI/schema 定向测试 39 passed；`uv run mkdocs build --strict` 成功；`git diff --check` 通过。
- Reason: 修复恢复重跑中的验证范围不清问题，并取得当前工作树的可复现结果。
- Impact: 没有因此勾选验收项。rv-1 两次真实 apply-plan 与原草稿回读、rv-2 完整监督服务入口、rv-3 评论保存后丢回执及权限分支、FR-4 安全批量实现、主演示、完整 `just test` 和独立 verifier 仍未完成。`evidence.json` 及原始 CLI 输出受 `.gitignore` 排除，按仓库证据发布策略留在本地供门禁读取。
- Review: 执行侧重采；manifest 自检 3/3 passed，待隔离 forge、缺失产品行为与独立 verifier。

## Change Log

### Recovery attempt 13 · 记录当前重放与未完成行为
- Type: validation
- Before: 最近一条恢复记录为 attempt 12；当前分项报告仍只记录此前的 manifest 运行结果。
- After: 当前执行 `kc evidence check` 实际复跑 rv-1/2/3 并报告 3/3 passed；三份分项记录追加本轮耗时。再次核对 Issue open/`agent/running` 状态及批量 apply 的整体拒绝行为。
- Reason: 满足恢复执行要求，核实当前证据及首要缺失产品行为。
- Impact: 本轮不实现或宣称完成 FR-4；不改变验收边界，不勾选任何项，验证阻塞 banner 保持不变。
- Review: 执行侧记录；安全批量产品实现、剩余真实入口验收与独立 verifier 仍待完成。

### 新建需求

- Type: doc
- Before: 维护者看到实现失败，还得翻子任务日志才能知道卡在检查、取证还是发布。
- After: 先查看任务停在哪一步、已保留什么、谁能继续，再按确认的范围接续。
- Reason: 现有恢复入口已能接续特定中断和发布失败，但普通子步骤失败可能只留下父步骤的失败摘要。草稿存在也无法证明当前提交通过了验证。
- Impact: 只处理现有 Issue 交付链。保留权限、预算、验证和合并条件。
- Review: 待需求方确认，未实施。

### 恢复计划入口与首轮验证

- Type: implementation
- Before: 只有原发布恢复入口；普通失败只显示父步骤摘要，无法按持久化工作流记录预览可接续步骤。
- After: `kc recover` 增加单项诊断、计划预览、计划确认和单仓失败项预览；计划绑定当前工作流/提交/节点历史，确认前重新读取，冲突时停止。现有发布、监督和实现恢复路径复用既有持锁入口；无法证明安全的动作要求人工处理，批量确认拒绝派发。
- Reason: 交付 Issue #784 的第一阶段入口，并保留未知写入与安全批量的 fail-closed 边界。
- Impact: 增加 CLI 旗标及机器输出；同步随包操作指引。此记录不声称 §7.6 完成，恢复步骤粒度、预算与接管的真实验证仍阻塞。
- Review: 实现侧记录；待独立 verifier 与需求方依据 §7.6 证据审阅。

### 追加隔离复跑与证据边界核对

- Type: validation
- Before: rv-1/rv-2 的旧证据文件名与共享 Git 配置副作用未重新核对；rv-3 证据将未配置隔离远端作为唯一结果。
- After: rv-1/rv-2 探针使用临时 HOME，Git 作者身份仅在隔离 commit 子进程环境中设置；分别重采真实 CLI 输出。rv-3 记录了活跃认领单测的局部结果，并明确其不能替代真实 CLI 接管与丢回执验证。结构化 manifest 按三项列出命令、文件、负控和未验证范围。
- Reason: 修复证据可复现性和范围陈述，同时避免探针继续改写共享 `.git/config`。
- Impact: 不改变产品安全边界；完整 §7.6 验收和独立 verifier 仍阻塞，所有 Acceptance Checklist 项保持未勾选。
- Review: 实现侧记录；待 runner evidence gate 和独立 verifier。

### rv-3 真实 CLI 接管拒绝证据与评论回执边界
- Type: validation
- Before: rv-3 只有活跃认领单测，缺少真实 CLI 预览后失去执行权时的旧计划复查证据。
- After: 真实 `kc recover --dry-run` 预览后，在独立 Git worktree 模拟接管方提交新版本；旧 plan_id 返回冲突码 5，新进程诊断为 `request_human`，SQLite 回读 execution 数为 1、attempt 数为 0。manifest 命令复跑 3/3 passed。
- Reason: 补齐一个可独立执行且无需触及生产远端的 rv-3 接管边界，并精确区分该结果与评论丢回执行为。
- Impact: 新增证据见 `tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/rv-3-cli-takeover-evidence.txt`；隔离 forge 评论保存后丢响应、评论 ID 回读与写入次数尚未验证，rv-3 与相关执行项保持未勾选。
- Review: 实现侧证据；待隔离 forge 场景及独立 verifier。

### 本轮重采 rv-3 接管负控
- Type: validation
- Before: 上轮真实 CLI 输出已存在，但本轮尚未重跑；manifest 自检结果不能单独证明当前工作树的探针仍可复现。
- After: 在当前工作树重新运行 rv-1、rv-2、rv-3 隔离 CLI 探针，并运行 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`；三项复跑通过。rv-3 仍观察到预览 exit 10、接管后旧计划 exit 5、fresh process `request_human`、execution 1 / attempts 0。
- Reason: 按恢复要求重跑最近失败检查，并保存可复核的当前结果。
- Impact: 只刷新已有隔离证据，不改变产品或验收范围；rv-1 的双次真实确认、rv-2 的完整监督入口、rv-3 的隔离 forge 评论丢回执和权限分支、主演示及独立 verifier 仍未完成，所有验收项保持未勾选。
- Review: 执行侧重采；待隔离 forge 能力和独立 verifier。

### Recovery attempt 4 · 复跑接管负控与恢复专项回归
- Type: validation
- Before: rv-3 的真实 CLI 接管负控和专项恢复测试在本轮尚未重新执行；人审导航仍将 rv-3 描述为只有单元测试。
- After: 重跑真实 `rv3_recovery_cli_probe.py`，观察到预览 exit 10、接管后旧计划 exit 5、fresh process `request_human`、executions=1 / attempts=0；`kc evidence check` 复跑 manifest 3/3 passed；四个恢复测试文件专项运行 85 passed。证据报告和验证计划已同步本轮结果。
- Reason: 按恢复要求从最近未完成的可隔离检查继续，并修正证据导航与实际产出不一致。
- Impact: 仅证明预览后版本漂移会阻止旧计划派发；没有隔离 forge API/认证/gh 路由，评论保存后丢回执、评论 ID/次数新进程回读和权限分支仍未验证。rv-1 双次计划确认、rv-2 完整监督入口、主演示与独立 verifier 也未完成；验收框保持未勾选。
- Review: 执行侧证据；待 runner 提供隔离 forge 并由独立 verifier 核验最终 tree。

### Recovery attempt 5 · 修复责任方输出与批量预览语法并重采 manifest
- Type: implementation
- Before: recovery plan 的 owner 恒为 unknown；argparse 旧测试把缺少单项 Issue 一律当成语法错误，未覆盖合法批量预览。runner 复核还确认 safe-only 批量确认始终拒绝，PRD 要求的选择文件与逐项安全接续未实现。
- After: 计划按动作推导 runner、human 或 none；旧提交/工作树漂移和额度耗尽改为 human。CLI parser 回归覆盖无 `--issue` 的 `--all-failed --dry-run`。文档解释 owner 并准确说明当前批量仍 fail-closed。结构化 manifest 对三项隔离探针复跑 3/3 passed。
- Reason: 修复 verifier 明确指出且可在本地完成的责任方与入口解析缺口，同时保留未证明安全时停止写入的边界。
- Impact: 未声称完成安全批量派发；它仍缺少认证步骤契约、三元组选项文件、逐项持锁复查和回执。rv-1 双次确认、rv-2 完整监督、rv-3 评论丢回执/权限、主演示、`just test` 与独立 verifier 仍阻塞；所有 Acceptance Checklist 项未勾选。
- Review: 执行侧实现与隔离证据；待完整验证和独立 verifier。

### Recovery attempt 6 · 重采真实 CLI 负控与 manifest 自检
- Type: validation
- Before: 最近工作树已有的 rv-1/rv-2/rv-3 原始输出和 manifest 自检结果需要在本轮恢复尝试重新核实；`just test` 可能因本地有效标记跳过实际测试。
- After: 重跑 rv-1 item 1、rv-2 item 2、rv-3 接管 CLI 探针，刷新各自原始输出；`kc evidence check` 对三条 manifest 命令复跑 3/3 passed。`just test-core` 实际运行 277 passed in 30.59s。`just test` 返回有效标记并跳过测试，未计作本轮通过证据。
- Reason: 按恢复规则从最新缺失的真实入口检查继续，并保留可复核的当前输出；避免把跳过测试误报为通过。
- Impact: 当前证据仍仅覆盖本地真实 CLI 与隔离 Git/SQLite。未执行 rv-1 双次 apply-plan/草稿回读、rv-2 完整监督入口、rv-3 评论保存后丢响应/权限拒绝或主演示；安全批量应用所需的可认证步骤契约和三元组选项入口仍未实现。没有验收项勾选，验证阻塞状态不变。
- Review: 执行侧重采与 manifest 自检；待隔离 forge、缺失行为实现及独立 verifier。

### Recovery attempt 7 · 重放 manifest 并补录真实 core 测试
- Type: validation
- Before: 上次交接要求先核对现有产物并重放首个缺失检查；`just test` 可能只读有效标记，且当前 manifest 的 rv-1 命令未包含本轮实际执行的 core 回归结果。
- After: `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放三项并报告 3/3 passed；另直接运行 `just test-core`，277 passed in 21.76s，原始输出保存为 `rv-1-core-test-run.md`，并加入 item 1 的可复现命令和文件清单。再次调用 `just test` 观察到有效标记后跳过，未计作测试通过。
- Reason: 从当前工作树复核既有证据，并给 manifest 补入新鲜的可执行回归证据，区分缓存跳过与实际测试。
- Impact: 没有 Acceptance Checklist 项因此勾选。rv-1 的双次真实 apply-plan、草稿回读及主演示，rv-2 完整监督入口，rv-3 评论保存后丢回执与权限拒绝、安全批量行为以及独立 verifier 仍未完成；隔离 forge API/认证/gh 路由仍是 rv-3 外部验证阻塞。
- Review: 执行侧重放；修订后的 manifest 自检已 3/3 通过，待缺失场景和独立 verifier。

### Recovery attempt 8 · 复核正向接续阻塞与安全批量缺口
- Type: validation
- Before: 最近通过证据覆盖真实 CLI 的局部 stale-plan、预算与接管反例，但没有记录当前隔离 GitHub 客户端条件；rv-1 双次真实 apply、草稿回读和安全批量行为仍未完成。
- After: 重跑 rv-1 隔离 CLI 探针，观察到计划证明移除、工作树内容变化和新提交都拒绝旧计划；一次重复采集长时间无输出后被中止，不计作通过。使用独立临时 HOME/`GH_CONFIG_DIR` 执行 `gh auth status`，退出 1，确认隔离客户端未登录；将原始结果保存到 `rv-1-apply-plan-blocker.txt` 并关联到 item 1。真实 `safe-only` 批量 CLI 回读为 `permission_denied` / exit 4，原始输出纳入 item 3；它只证明 fail-closed，不代表 FR-4 完成。更新后的完整 `kc evidence check` 最终实际重放三项并报告 3/3 passed（rv-1 81.3s、rv-2 12.4s、rv-3 19.6s）；item 1 命令实际运行 `just test-core`，277 passed。`just test` 命中有效标记并跳过；MkDocs strict 构建通过且保留既有锚点/nav 提示。重新核对调用链，确认批量缺少步骤安全契约、三元组选择文件、逐项持锁复查与回执。
- Reason: 按恢复要求从最近缺失的正向入口继续，并区分局部负控、环境阻塞和未实现的产品行为。
- Impact: 未向真实 GitHub 发送写请求，没有新增验收通过项。manifest 声明的当前命令重放成功不等同于完整 PRD 验收：rv-1 双次确认/草稿回读/独立验证、rv-2 完整监督入口、rv-3 评论丢回执/权限、FR-4 安全批量、主演示、完整 `just test` 与独立 verifier 仍阻塞；验收清单保持未勾选。
- Review: 执行侧只读复核；正向接续需 runner 提供隔离 forge 和可路由配置；安全批量需先建立可证明安全的步骤契约，待独立 verifier。

### Recovery attempt 11 · 重放分项证据与本地增量门禁
- Type: validation
- Before: 最近的 manifest 复跑只在终端汇总 3/3，且 rv-3 命令把批量 fail-closed 拒绝混入接管检查；`just test` 仅命中本地有效标记并跳过测试。
- After: 最终 `kc evidence check` 实际复跑三项并报告 3/3 passed（item 1/2/3 分别 70.6s、20.6s、11.6s）。rv-1 真实 CLI 漂移负控显示移除检查证明、工作树内容变化和新提交后的旧计划均 exit 5；关闭 testmon 后三个恢复/CLI 测试文件实际运行 189 passed。`CI=1 just test` 禁用标记快路径，full lint 通过，AST 增量选择 267 个文件并运行 5,512 项，全部通过（601.16s）。
- Reason: 从恢复快照的首个缺失检查继续，区分缓存跳过、manifest 命令复跑与 PRD 用户行为验收，并取得完整本地增量测试证据。
- Impact: 不因此勾选任何 Acceptance Checklist。rv-1 双次远端 apply-plan、原草稿回读与独立验证等待，rv-2 完整监督入口，rv-3 评论丢回执/权限分支，FR-4 安全批量实现、主演示和独立 verifier 仍未完成。隔离 HOME 的 `gh auth status` 为 exit 1，缺少隔离 forge，未向真实 GitHub 发写请求。当前测试结果只证明本地 lint/增量套件与 manifest 现有探针通过。
- Review: 执行侧重采；runner 后续需提供隔离 forge并完成剩余真实入口 oracle；最终树仍须独立 verifier。

### Recovery attempt 12 · 复核 manifest 并定位首要未完成行为
- Type: validation
- Before: 恢复快照报告相同 PRD delivery failure 且没有新增工作树改动；需要先复核当前 manifest 和可复跑证据，避免把历史状态当成本轮结果。
- After: `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 在当前工作树实际重放三项并报告 3/3 passed（item 1 28.5s、item 2 10.0s、item 3 5.7s）；分项回读更新在 `rv-1-manifest-replay.md`、`rv-2-manifest-replay.md`、`rv-3-manifest-replay.md`。复核 `run_recover_command` 与 `build_recovery_plan` 后确认批量 apply 仍在计划生成后直接返回 permission denied；它没有读取预览三元组选择文件、执行逐项锁内复查或返回逐项回执。现有恢复判断没有可认证的无源码修改、无付费调用、无交付副作用步骤契约。
- Reason: 先完成可独立重放的首个缺失检查，并确认当前产品缺口而非依赖旧文件名或自述推断。
- Impact: 本轮没有擅自把任意恢复动作标记为安全，也没有改变验收范围或勾选项目。安全批量行为不能仅靠 runner 接口外部模拟；在产品缺少认证步骤契约时实现会违反 FR-3/FR-4 的安全边界。rv-1 双次远端 apply-plan/原草稿回读、rv-2 完整监督服务入口、rv-3 评论保存后丢回执/权限分支、FR-4 安全批量、主演示与独立 verifier 仍未完成。隔离 `gh` 客户端未登录的既有证据为 `rv-1-apply-plan-blocker.txt`；本轮未向真实 GitHub 发起写请求。
- Review: 执行侧只读复核与 manifest 重放；完整 §7.6 仍阻塞。安全批量需先定义并实现可验证的步骤安全契约，再补选择文件、逐项锁内复查和回执；远端真实入口需隔离 forge。所有验收项保持未勾选。

### Recovery attempt 13 · 重放 manifest 并核对真实缺口
- Type: validation
- Before: runner 再次报告 PRD delivery failure；本轮需要重新执行当前 manifest，并核对产品实现、Issue 状态和可用验证边界。
- After: `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放三项并报告 3/3 passed（item 1 35.4s、item 2 18.9s、item 3 10.2s）；分项结果已追加到 `rv-1-manifest-replay.md`、`rv-2-manifest-replay.md`、`rv-3-manifest-replay.md`。只读 GitHub 回读显示 Issue #784 为 open，标签含 `agent/running`。复核 CLI 确认批量 apply 仍在计划生成后整体拒绝，尚无选择文件、逐项锁内复查或逐项回执。Issue 交接评论允许用状态化 `gh` 进程替身验证远端评论回执边界，因此真实 GitHub 凭据缺失不阻止该本地替身验证。
- Reason: 复跑当前证据，并将产品缺口、已证实外部条件和未知条件分开。
- Impact: 本轮没有实现安全批量派发，也没有改变需求或勾选任何 Acceptance Checklist。责任方推导、计划事实漂移拒绝和额度诊断仍为 WIP。Section 1 解读确认未勾选；安全步骤契约、预览三元组选项、逐项持锁复查与回执未实现。rv-1 双次 apply-plan/草稿回读、rv-2 完整监督入口、rv-3 评论保存后丢回执/权限分支、主演示和独立 verifier 仍未完成。`rv-1-apply-plan-blocker.txt` 证明隔离 HOME 的 `gh auth status` 退出 1；状态化替身能否覆盖目标评论客户端路径尚未执行，列为未知而非外部服务不可用。
- Review: manifest 3/3 仅证明其声明的局部断言。执行器仍需实现可认证的本地安全步骤及批量选择/逐项锁内复查，再以状态化 `gh` 子进程替身测试未知回执。人类需确认 Section 1 解读；所有验收项保持未勾选。
