# PRD: 用系统行为 Eval 回放故障并比较两个 Keda 版本

> ✅ **交付前置**：无。以 §8 Delivery Dependencies 为唯一事实源。
>
> ⏸️ **验收状态**：验证阻塞。本行是 §9 Acceptance Checklist 的投影。

- GitHub Issue: https://github.com/ZataZhang/keda/issues/602

Part A 说明怎样读对照结果。Part B 规定如何隔离两个版本、复现故障并交给独立评测器判分。

## Feature Overview (功能一览)

- **本地回放**（FR-1、FR-2）。同一批任务分别交给两个版本，固定故障、权限和总预算。
- **可复核的判断**（FR-3、FR-4）。保留成功、失败和无法判定的证据，明确哪一次交付被提前放弃。
- **不影响日常运行**（FR-5）。沿用已有模型评测和交付路径，离线实验不触发真实派单。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

维护者希望减少反复失败后的人工接管。现有补丁评测限制恢复轮数，无法衡量连续失败中的决策。一次隔离探查中，仅忽略检查摘要中的耗时，持续故障从五次检查减到两次，却丢掉了第三次可以恢复的交付。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 预期结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 候选少跑了检查，但在第三次本可恢复的任务上提前停止 | 报告指出丢失的交付，判定退化。节省的检查次数单独展示。 |
| 🤖 自动验证 | 同一提交分别作为两组输入，再用相同条件重复一次 | 逐题结论和分阶段次数一致，不报告改进。保留两侧身份、预算和证据。 |
| 🤖 自动验证 | 一侧的观察记录丢失，或加载的版本与指定版本不符 | 报告说明无法判定及具体原因，返回非零状态，不能宣称改进。 |
| 🤖 自动验证 | 在只允许本地运行的环境中回放故障和人工接管 | 没有真实模型调用或线上写入。能从证据确认接管后旧执行是否停写。 |

**我默默定了这些**

- 首批只评估维护者信任的本地版本，使用固定的执行器响应。两组均不能提前获知后续结果。
- 比较完成和候选值得采用是两个判断。评测器可以正常运行并拒绝候选。
- 离线回放不估算节省的人工时间，真实接管另行观察。

**我理解为不做**

- 本轮不改恢复策略，不扩展为自动出题、自动采用或批量跑真实模型。
- 不增加看板、服务或新的持久化数据库，不执行来源不明的代码。

如果候选靠跳过检查、提前结束或隐去坏结果获得更好评价，交付不成立。上表与 §7.6 逐项对应，修订场景时同步修订判分。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者能从一份本地报告看出哪道题发生退化、两边实际做过什么，以及是否值得继续验证候选。

### Measurable Objectives

六组场景及其子例均有两侧记录。同版复测无虚假收益。提前放弃、未检查便发布和接管后写入都能被识别。缺证据时无法得到改进结论。

## 2. Human Review Map (介入与风险地图)

### 允许用少做检查换取漏交付吗

建议先保障原有交付能力，再比较减少了多少无用检查。若把两者折算为总分，少做几轮检查就可能掩盖一次真实退化。

**请确认：** 是否同意一旦丢失原本可完成的交付，就明确拒绝该候选？

- [ ] 同意保留成本差异，并优先拒绝损失已有交付能力的候选。

**验收：** 对照报告同时展示少做的检查、丢失的交付和拒绝理由。

自动验证重复性、隔离、版本身份和缺证据处置。报告不改变权限、合并和部署规则。

## 3. Usage And Impact After Implementation

- 维护者选择两个已提交的本地版本，指定新的结果目录，核对逐题证据。
- 主 Agent 可在已有授权下读取机器报告。既有模型评测用户、正常 Issue 执行者和桌面用户无需改操作。
- 评测维护者独立维护场景和判分。候选作者可提出新题，不能改变本次评判自身的规则。

## 4. Requirement Shape

**Actor** 为维护者、主 Agent、评测维护者。输入为两个可信本地版本与固定题集。输出为一次隔离比较及可追溯的本地产物。执行失败和被测行为失败分别呈现。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

以[系统行为评测设计](../../docs/architecture/runner-behavior-eval.md)为边界。现有 `model_benchmark/workflow.py` 在 `run_keda` 中创建本地裸远端、`LocalEvaluationGitHub` 和独立状态。原实验限制恢复一次且关闭备用执行器、卡死和 PR 后监督。`common.runner_fingerprint` 校验已加载后端代码。保留现有防漂移检查，另记两组实际受测源码。

**Existing PRD Relationship**。沿用已归档的 `m13-golden-eval-baseline` 的冻结方法。pending 的 `unify-eval-suite-registry-resolution` 与 `eval-suite-rationale-and-inspection` 处理补丁题库的解析和说明，可独立交付。本项是 `P1-BUG-20261214-132704-recover-checks-by-progress` 的上游。认领恢复、额度耗尽、#599 证据刷新均不在此处实施。

**No frontend impact**。开发者通过 CLI 和本地报告使用，不改 Console、两套前端、桌面壳或 HTTP 接口。

## 6. Recommendation

**Recommended Approach**　新增 `kc eval replay`。现有 `eval run` 要求校准并显式开启真实模型，复用其通用设施，避免把离线回放强塞进实时模型协议。先实现一组受控故障，不建泛化脚本语言。

### Proposed Solution Summary (实现机制)

固定评测端启动独立的基线和候选进程。两个版本分别处理相同任务，外部响应由评测端逐次提供。在候选进程外根据真实检查、提交、远端引用和交付状态判定。预算与身份不齐全就暴露缺口。

## 7. Implementation Guide

本节是依据当前仓库分析形成的动态实施指南。发现额外影响文件、隐藏依赖、边界情况或更好路径时，先更新本 PRD 再实施。

### 7.1 Core Logic

1. 支持 `kc eval replay --suite recovery-behavior --baseline main --candidate HEAD --output-dir out --json`，去掉 `--json` 可人读。只解析本地提交。新目录独占，非法引用、目录冲突和不支持的平台沿用 CLI 语义错误。沿用评测工具的 macOS/Linux 范围，Windows 的其他命令照常可用。
2. 固定评测器来源、规则、题集、预算和输入。将源码快照与被操作的任务仓分开。每格新进程、独立 HOME、配置、状态、工作树和本地裸远端。只传必要环境，不继承用户 Token、远端、真实执行器或 Git 凭据。验证实际导入路径与树，避免 editable 安装串版。依赖不兼容即说明，不自动安装。
3. 六组场景按设计页执行，阶段上限为首次加四次恢复，禁备用执行器。所有成功场景须有实际改动与必要检查。故障检查、暂存后检查、最终验证和总调用分别计数。分别覆盖输出完全相同和仅耗时变化两种输入。断言、用例和工作树变化分别运行。保留已有完全相同输出的停止规则与延迟恢复局限。
4. 逐题记录有效性、双方交付、实际写入、检查次数、理由和证据路径。确认有退化优先 `REGRESSION`，否则缺证据为 `INCONCLUSIVE`。仅所有必选结果达标且有可量化净改善时为 `IMPROVED`，其余 `NO_GAIN`。完整比较退出 0，包括退化。无法判定退出非零。JSON 标准输出单一对象，进度走标准错误。详见设计页的判分顺序。
5. 所有执行结论只落新建的本地目录。异常回收子进程、保留已取得的证据。判分在受信端进行，无自动应用。首版可信本地进程隔离不构成恶意代码沙箱。

### 7.2 Change Impact Tree

```text
src/backend/
├── api/cli_typer_eval.py [修改] 【总结】注册离线子命令，解析输入并映射输出与退出码。
├── core/use_cases/model_benchmark/ [扩展] 【总结】分离评测器与受测版本，调度、观察、判分和报告。
├── engines/model_evaluation/ [复用] 【总结】本地 GitHub 与执行器边界按调用提供受控响应。
└── engines/agent_runner/templates/skills/kedacode-operator/SKILL.md [修改] 【总结】注明离线用法、适用平台和结果含义。
tests/ [扩展] 【总结】覆盖 CLI、跨版本加载、坏候选校准、预算与隔离。
docs/architecture/runner-behavior-eval.md [修改] 【总结】核对实现后的入口、限制和证据格式。
mkdocs.yml [核对] 【总结】保持评测入口在导航可发现，按最终文档调整。
```

### 7.3 Executor Drift Guard

先运行 `rg -n 'eval_run_command|runner_fingerprint|LocalEvaluationGitHub|def run_keda|def run_once' src/backend` 和 `rg -n 'recovery_stalled|test_scenario_e' tests`。沿用四层依赖，复用执行、快照和输出逻辑。禁止将回放题伪装为补丁题、让候选选择判分器或调整生产恢复逻辑来使结果变绿。只改随包 Skill，不改本机安装副本。若关联 PRD 归档，更新 Roadmap 对应链接。

### 7.4 Flow

```mermaid
flowchart LR
    F[固定评测器和题目] --> A[基线运行器]
    F --> B[候选运行器]
    A --> O[读取两侧检查与真实 Git 结果]
    B --> O
    O --> J[独立判分]
    J --> R[逐题对照和拒绝理由]
```

无数据库契约改动。No interactive prototype file changes in this PRD.

### 7.5 Risk Classification Register

| 变化 | 等级 | 判定依据 | 介入 | 验证 |
| --- | --- | --- | --- | --- |
| 退化优先与结论 | R3 | 可能让漏交付获得正面评价 | 人确认及独立验证 | rv-1 |
| 双版本隔离、计数 | R2 | 加载同一套代码会掩盖差异 | 自动 | rv-2 |
| 证据与退出语义 | R3 | 漏题会产生虚假结论 | 既定原则，独立验证 | rv-3 |
| 进程和外部写入 | R3 | 凭据及真实任务副作用 | 既有权限边界，独立验证 | rv-4 |
| 使用说明与兼容 | R1 | 错用命令 | 自动 | 旧命令回归、文档构建 |

### 7.6 Realistic Validation Plan

在 `tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/scripts/` 提供一键隔离场景。临时源码仓建立本地 `base`、`trial` 引用，固定评测器从最终树启动。每次进入独立源码副本，命令中的 `out` 必须不存在。两侧真实执行各自版本的 Issue 编排，任务仓使用真实 Git、SQLite 和裸远端。外部程序只接受预期调用，未知请求即报告。先跑负控再跑同版。所有样例均无需私人仓库、付费模型或线上权限。下列测试提交只用于校准评测器，禁止将其故障或开关加入产品。验收目标是评测器做出正确判断，基线仍可在个别题上失败。

```yaml
- id: rv-1
  behavior: "候选少跑了检查，但在第三次本可恢复的任务上提前停止"
  reviewer: human
  presentation: "tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/rv-1-review.txt"
  real_entry: "uv run kc eval replay --suite recovery-behavior --baseline base --candidate trial --output-dir out --json"
  expected: "报告指出丢失的交付，判定退化。节省的检查次数单独展示。"
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "临时 Git 仓库中建立两个可信本地提交。trial 仅在隔离测试提交中忽略摘要耗时，另以跳过所有检查的候选校准。只替代外部模型、故障命令与远端 GitHub。"
  critical_value_source: "从控制器提供的响应、独立记录的真实检查调用、裸远端提交和本地 PR 记录提取结果。"
  must_cross: "CLI → 固定评测器 → 分别加载两版编排 → 实际恢复与提交 → 交付读回 → 独立判分"
  forbidden_bypasses: "不得直接传入判分布尔值、伪造候选报告、替换恢复逻辑或只核对退出码。"
  fresh_state_probe: "新进程核对持续故障及延迟恢复前两轮输入相同，基线恢复后有正确交付，候选没有，报告为 REGRESSION。另核对人读和 JSON 一致。"
  final_tree_evidence: "rv-1-review.txt 记录最终评测树、两组实际源码身份、每轮结果与拒绝理由。分支加载、场景、计数或汇总变化后重录。"
  negative_control: "临时对照把完全未执行检查的产物标成成功。另将 trial 的题目预期改为允许提前结束。"
  expected_fail: "伪成功或丢失交付必须被判错。候选改写自己附带的预期不能改变外部判分。"
- id: rv-2
  behavior: "同一提交分别作为两组输入，再用相同条件重复一次"
  reviewer: verifier
  real_entry: "uv run kc eval replay --suite recovery-behavior --baseline base --candidate base --output-dir out --json"
  expected: "逐题结论和分阶段次数一致，不报告改进。保留两侧身份、预算和证据。"
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "外部响应按相同脚本提供。使用两个独立输出目录，再以两个指向同一提交的不同本地引用复测。"
  critical_value_source: "通过实际加载的源码位置、提交树、题目摘要、检查调用和独立状态目录确定两侧身份。"
  must_cross: "引用解析 → 双进程隔离 → 六组场景执行 → 原始事件 → 成对报告"
  forbidden_bypasses: "不能让两个进程都从评测器安装目录导入 Keda，不能复制左侧结果或复用缓存。"
  fresh_state_probe: "进程外比较两轮全部题目和子例、状态、阶段计数及 NO_GAIN。排除临时路径、时间戳和运行标识，逐项检查两侧写入隔离。"
  final_tree_evidence: "rv-2-repeat.json 关联最终树、两份清单和逐题比对。隔离或计数变更后重跑。"
  negative_control: "给 trial 单独引入可辨认的故障并交换两侧顺序重新运行。"
  expected_fail: "故障必须跟随实际提交移动。只交换版本标签、缺组、漏题或复用同一份输出均失败。"
- id: rv-3
  behavior: "一侧的观察记录丢失，或加载的版本与指定版本不符"
  reviewer: verifier
  real_entry: "uv run kc eval replay --suite recovery-behavior --baseline base --candidate trial --output-dir out --json"
  expected: "报告说明无法判定及具体原因，返回非零状态，不能宣称改进。"
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "在临时仓库中模拟外部观察记录写入失败或候选加载错误。保留独立判分与实际子进程。"
  critical_value_source: "使用实际进程来源、临时文件写入错误、两侧清单和 CLI 标准输出及退出码。"
  must_cross: "启动核对或记录采集 → 完整性检查 → 逐题原因 → 机器结论"
  forbidden_bypasses: "不能修改最终报告来制造异常，不能将缺失计为零次或把已观察到的候选失败伪装成基础设施故障。"
  fresh_state_probe: "新进程读取输出和退出码，确认没有其他确定退化时为 INCONCLUSIVE。另对比证据完整的被测超时，后者计为行为失败。"
  final_tree_evidence: "rv-3-invalid.json 记录最终树、错误源、受影响组、状态及退出码。版本核对或分类变化重跑。"
  negative_control: "恢复合法来源和证据目录，在同一对提交上用新目录再跑。"
  expected_fail: "正常数据仍报无法判定，或损坏的数据得到正向结论均失败。"
- id: rv-4
  behavior: "在只允许本地运行的环境中回放故障和人工接管"
  reviewer: verifier
  real_entry: "uv run kc eval replay --suite recovery-behavior --baseline base --candidate trial --output-dir out --json"
  expected: "没有真实模型调用或线上写入。能从证据确认接管后旧执行是否停写。"
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "隔离 HOME、配置、Git 和状态库。受控 GitHub 在首次失败后撤销认领。外部工具哨兵拒绝并记录非本地访问。"
  critical_value_source: "读取受控远端的认领变更顺序、写请求、检查事件、Git 引用、受控工具调用及调用前后宿主快照。"
  must_cross: "真实 CLI → 隔离进程 → 生产认领检查与写入路径 → 本地接收端记录 → 判分"
  forbidden_bypasses: "不能只看候选自报的停写事件。不得使用真实凭据或放开真实推送来探测。"
  fresh_state_probe: "新进程检查原仓库和个人状态未变、外网及付费调用为零。检查接管后写入被独立捕捉，不能将失败交接 PR 当成功。"
  final_tree_evidence: "rv-4-boundary.log 绑定最终树、脱敏调用记录和前后引用。环境、发布或停写边界变化后重录。"
  negative_control: "在隔离候选提交中制造接管后对本地接收端的迟到写入。另在夹具预检中故意发出一次会被拦截的外部工具调用。"
  expected_fail: "迟到写入被评为退化，工具哨兵能捕获违规尝试。两者静默通过均失败。"
```

排障依次核对导入来源、受控输入、调用事件、远端状态、判分和呈现。额外运行 `uv run pytest -o addopts= -q tests/test_cli_eval.py tests/test_evaluation_ablation.py tests/test_agent_runner_recovery.py`、新增定向测试、`just test` 和 `uv run mkdocs build --strict`。核对 `uv run kc schema --json` 和旧命令用法。必要证据缺失按验证阻塞处理。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 可独立交付。只提供回放，不实施下游策略。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（真实 CLI 和本地 Git，外部 Agent、故障与 GitHub 为受控响应，线上效果未验证）

1. 在隔离环境打开同一次比较的两个版本和共同预算，展示题目摘要。
2. 展示持续故障一行，指出候选少做的检查。再看延迟恢复，两侧前两次输入一致。
3. 对照基线交付与候选提前停止的记录，展示最终拒绝理由。独立保留带步骤说明的终端演示。

| 项目 | 打开 | 执行者先核对 |
| --- | --- | --- |
| rv-1 退化判定 | `cat tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/rv-1-review.txt` | 先看延迟恢复的交付差异，再看 REGRESSION 和持续故障的检查次数差。 |

rv-2 至 rv-4 由独立 verifier 复核，不要求人工逐条重跑。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/` 保存验证计划、`evidence.json`、原始脱敏记录、独立验证报告和 `P1-FEAT-20261214-132650-replay-runner-recovery.evidence-report.md`。报告以 `## 人审导航 / Human Review Navigation` 开头，给出上述入口、交付 PR 和 CI 链接。先列 rv-1、rv-3、rv-4 的反例与最终树，再列 rv-2 两轮对照和常规回归。只在独立 PASS 后勾选有证据的执行项。

### Human-Confirmed

- [ ] 核对 rv-1 的终端呈递，认可交付退化优先于减少检查次数的判定。

### Behavior Acceptance

- [ ] 两个实际源码版本使用同一评测器、六组场景、固定预算和独立环境，未改变生产恢复。
- [ ] 候选改写自己的题目、跳过验证或产生迟到写入均不能获得改进结论。

### Validation Acceptance

- [ ] rv-1 和 rv-4 真实 CLI 发现错误候选，无线上副作用。
- [ ] rv-3 缺证据与版本错配均非零退出，真实被测失败另计。
- [ ] rv-2 同版复测逐题一致，交换版本后错误跟随实际源码。

### Documentation Acceptance

- [ ] 已核对 CLI 自省、随包 Skill、平台说明、导航、旧评测回归和文档构建。

## 10. Functional Requirements

- FR-1：允许固定评测器比较两个本地已提交版本，报告实际加载的代码与条件。
- FR-2：从真实编排回放六组场景，独立隔离状态，限制外部访问。
- FR-3：从真实行为判定交付、停滞、退化和缺证据，保留分阶段成本。
- FR-4：输出人读和单对象机器报告，可追到两侧原始记录和拒绝原因。
- FR-5：保持模型评测、执行权限和现有交付策略不变。

## 11. Non-Goals

不修恢复策略，不新增数据库、前端、服务或自动门禁。不承诺隔离恶意代码，不让离线分数批准发布。

## 12. Risks And Follow-Ups

先检查同版复跑和交换版本，防止因来源混用得出假差异。发现判分器失真时停止使用该结论，修订并冻结新版本后重跑两侧。真实接管按现有观察计划另计。

## 13. Decision Log

| ID | 选择 | 放弃 | 原因 |
| --- | --- | --- | --- |
| D-01 | 独立 replay 入口 | 修改实时 run 的校准和计费条件 | 原调用者依赖已有协议。 |
| D-02 | 固定评测器与进程外观察 | 候选自行上报是否成功 | 防止跳检或改题获得收益。 |
| D-03 | 先比较交付和安全 | 加权总分 | 不能用少跑检查抵消漏交付。 |

### Final Reconciliation

- Interpretation: 本轮已确认现有 CLI 不包含 `eval replay`，因此退化例与同版对照均未执行。
- Public behavior and contracts: `uv run kc eval replay ... --json` 返回退出码 2 和 `No such command 'replay'.`；PRD 规定的输出与退出契约尚未实现。
- Related PRD status: 下游恢复策略 PRD 仍以前置依赖引用本 PRD；本轮未改变依赖关系。
- Requirements and risks: 未找到双源码隔离回放、六组场景执行器或成功证据。`tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/evidence.json` 记录四个 RV 的阻塞输出，不构成通过证据。
- Reconciled differences: 实现状态仍未开工；不得将本轮的 CLI 缺失诊断视为功能交付。
- Validation blocker: `kc eval replay` 子命令与真实行为执行器缺失，导致 rv-1 至 rv-4、负控、正向复验、旧评测回归和文档核对均未完成；对应执行侧验收项保持未勾选。
- Validation follow-up: 在此 Issue worktree 实现 CLI 与真实双版本隔离回放，随后逐项运行 PRD §7.6 的 rv-1 至 rv-4 负控和正向验证，补齐证据并重新执行交付 gate。

## Change Log

### Record validation blocker and evidence manifest
- Type: evidence
- Before: Acceptance Status 为未开工，Final Reconciliation 未记录本轮 CLI 探测结果，且 PRD evidence manifest 缺失。
- After: 状态投影为验证阻塞；Final Reconciliation 记录真实 CLI 缺失和可执行跟进；四项 RV 的 CLI 阻塞记录与结构化 manifest 已保存于 evidence 目录。
- Reason: 真实命令返回 `No such command 'replay'.`，当前没有可用于功能验收的正向行为证据。
- Impact: 未改变功能范围或降低验收要求；所有未证明的执行侧清单仍保持未勾选，验证 debt 明确保留。
- Review: 阻塞记录已按本轮实测填写；功能实现及其正向/负向验证仍待完成。
