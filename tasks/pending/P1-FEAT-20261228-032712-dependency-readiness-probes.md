# PRD: 让跨仓任务等待指定发布版本与目标环境可用

- GitHub Issue: https://github.com/ZataZhang/keda/issues/800

> ⛔ **交付前置**：等待 P0-FEAT-20261228-032712-cross-repository-dependencies 合入主线，需复用稳定的依赖身份、等待原因和权限检查。以 §8 Delivery Dependencies 为准。

> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。以下案例描述预期，尚未执行。

## Feature Overview (功能一览)

需求见 §10，验收场景见 §1。

**现在**　现有 via-main 依据 Issue 关闭状态决定等待。代码已合入时，测试环境可能仍运行旧版本。

**改动**　任务作者可要求指定版本已发布、指定环境实际运行该版本，或项目批准的只读检查通过。

**范围**　KC 只读观察。发版、部署、重启与回滚由现有系统负责。

- **发布确认**（FR-1）解析指定仓库的标签或已发布 Release，核实最终提交对应上游交付。
- **环境确认**（FR-2）按获准环境核实服务实际版本及来源。
- **项目检查**（FR-3）允许项目登记只读来源、字段映射、比较条件、超时和新鲜度。
- **失效与恢复**（FR-4）按范围复用短期结果，关键动作前重读，退避和去重。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

现有 via-main 依据 Issue 关闭状态决定等待。代码已合入时，测试环境可能仍运行旧版本。调用方过早集成会把版本滞后误判为产品缺陷。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 指定发布已存在，测试站仍运行旧版，随后切换到正确版本 | 旧版仅显示等待，版本和来源都一致后才放行。 |
| 👀 人审 + 自动验证 | 任务尝试使用未批准的检查名，获准服务又返回跨域跳转 | 不请求未批准目标，不传递凭据，提供可读且脱敏的原因。 |
| 🤖 自动验证 | 结果过期后服务限流或回退，另一个任务没有附加条件 | 旧成功失效，复查遵守退避，普通任务不增加外部请求。 |

以上行为样例直接成为验收条件。纠正样例时同步修改对应验证。

**我默默定了这些**

- 按精确版本匹配，暂不自动选最新版。
- 发布与部署条件可组合，多个检查全部满足才放行。
- 首版自定义检查限定为受信任的只读结构化响应映射。

**我理解为不做**

- 触发发版
- 写入部署系统
- 运行来自 Issue 的任意命令。

即使上游已合入，下游也要等指定产物在指定地点可用。过期的成功记录不得复用。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

等待记录直接列出期望版本、实际版本、查询时间和下一次检查，方便判断应该等部署还是处理故障。

### Measurable Objectives

- 旧版仅显示等待，版本和来源都一致后才放行。
- 不请求未批准目标，不传递凭据，提供可读且脱敏的原因。
- 旧成功失效，复查遵守退避，普通任务不增加外部请求。

## 2. Human Review Map (介入与风险地图)

### 哪些信号足以证明当前环境可以使用？

建议同时匹配仓库、目标环境、版本和交付来源。发布成功不证明部署完成。自定义检查仅允许项目维护者事先批准的只读来源，遇到过期或冲突继续等待。

- [ ] 请确认：是否拒绝把普通健康响应、其他环境的成功和任意任务脚本作为放行依据？

**验收**　测试站点仍是旧版本时等待，正确版本上线后继续；未批准的检查没有外部请求。

### 自动门禁

旧成功失效，复查遵守退避，普通任务不增加外部请求。

### 本次明确不涉及

触发发版、写入部署系统、运行来自 Issue 的任意命令。

## 3. Usage And Impact After Implementation

维护者在本地配置受信任来源和访问范围。作者仅引用批准的检查名和预期值。开发者从现有等待原因区分版本不符、服务不可达和无权查询。

### Impact On Existing Behavior

没有附加条件时不增加查询。旧合入、验收和单仓调度保持原样，新增检查不隐含部署权限。

## 4. Requirement Shape

- Actor — 任务作者、环境维护者和集成开发者
- Trigger — 上游交付后，下游还需要指定产物或运行环境。
- Expected behavior — 测试站点仍是旧版本时等待，正确版本上线后继续；未批准的检查没有外部请求。
- Scope boundary — KC 只读观察。发版、部署、重启与回滚由现有系统负责。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

复用 `src/backend/core/use_cases/agent_runner_dependencies.py` 的 evaluate_dependencies 与等待去重，扩展上游提供的身份与结果。`core/shared/interfaces/agent_runner.py`、`infrastructure/github_client.py` 是托管读取边界。

## 6. Recommendation

### Proposed Solution Summary (实现机制)

在已有边上叠加 released、deployed 和 custom 条件。版本和环境身份由可信来源提供，判定只返回满足、未满足或未知。把外部访问限制在受维护者控制的适配器。

### Alternatives Considered

- 版本匹配采用「精确比对来源和版本」。放弃「检查最新标签」。同名标签可移动。
- 部署依据采用「读取目标实际版本」。放弃「仅检查流水线成功」。部署可回退且不同环境不同步。
- 扩展采用「命名只读检查」。放弃「按需求执行 shell」。任务作者无权扩大运行环境的访问权限。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. 在上游边中保留 merged 或 accepted，额外要求例如 released(tag=v2.1.0)、deployed(environment=stage,version=v2.1.0)、custom(name=schema-ready,expected=2)。定义稳定机器输出和配置示例，创建与编辑拒绝未知名称及冲突，旧客户端不认识时不得降级忽略。

2. 区分显式 tag 和 release 来源。解开 annotated tag 取最终对象，记录仓库 ID、版本、提交和可验证的制品摘要或映射。合入树与构建提交不同须有可信溯源。部署读实际运行记录，环境、服务、版本与来源相符才通过。首次核对后同名标签改指其他提交立即失效，不能静默升级。

3. 自定义检查仅由受信任的本机配置登记只读 HTTPS GET 与固定字段等值映射；默认不跟随跳转，限制主机、解析后地址、凭据作用域、响应大小和耗时。工作树、Issue 和模型输出不能扩展目标。内网须明确许可，不允许通配访问。正文和凭据不进日志，仅保留安全字段和失败类别。

4. 以仓库、环境、产物、权限及配置版本合并同轮查询。建议默认 60 秒新鲜期、5 秒请求上限、限流尊重服务端退避。缺字段、撤权和过期一律未知。领取、恢复和最终交付前重新核实；已执行工作保留，停止后续有副作用的动作。等待不占执行槽，状态未变不重复留言。

实施时同步验证三条链路。rv-1 验证 FR-1、FR-2，rv-2 验证 FR-3，rv-3 验证 FR-4 和旧配置。 保持既有单仓用法。记录增量耗时、外部请求数及人工接管次数，证据不足不推断规模收益。

### 7.2 Change Impact Tree

- CLI 和项目配置 → 上游依赖声明与本机受信任设置，沿用现有凭据引用，禁止 PRD 内附密钥。
- core 判断 → 引擎适配与托管 API、受限 HTTP 客户端。缓存仅限进程，本机配置复用既有存储。
- No frontend impact。沿用既有条件和等待原因投影，本项不增加页面或控件。
- 更新 docs/guides/agent-runner.md、相关 CLI 帮助、随包 kedacode-operator 和测试。遵循 API → core → engines → infrastructure 边界，核心判断不直接访问网络或操作凭据。沿用 macOS 与 Windows 支持范围。

### 7.3 Executor Drift Guard

先在仓库根目录核对所有调用点与配置覆盖，特别检查恢复和旁路。若路径移动，按语义追踪并先更新本节。禁止为负控向生产应用添加开关。

```sh
rg -n 'evaluate_dependencies|DependencyVerdict|mark_dependency_waiting|IGitHubClient' src/backend tests
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[确认上游] --> B[解析指定产物] --> C[读取实际部署与批准检查]
    C -->|匹配| D[领取前重查]
    C -->|不符或未知| E[记录原因并退避] --> B
```

```mermaid
erDiagram
    DEPENDENCY ||--o{ CONDITION : requires
    CONDITION }o--|| TRUSTED_SOURCE : uses
```

### 7.5 Risk Classification Register

| 变更点 | 最高风险与原因 | 介入方式 | 可判失败的检查 |
|---|---|---|---|
| 指定发布已存在，测试站仍运行旧版，随后切换到正确版本 | R2 · 影响跨仓行为或交付结果 | 负责人确认边界，独立复核 | rv-1 · 版本来源不符仍放行即失败 |
| 任务尝试使用未批准的检查名，获准服务又返回跨域跳转 | R3 · 权限或并发错误可导致越权或错误交付 | 负责人确认边界，独立复核 | rv-2 · 第二服务收到请求或敏感值进入报告即失败 |
| 结果过期后服务限流或回退，另一个任务没有附加条件 | R2 · 失败处理影响多步流程 | 执行者与自动验证 | rv-3 · 沿用旧成功或普通任务额外访问即失败 |
| 指南与入口 | R0 · 使用说明 | 执行者 | 按指南从干净环境复现首项，缺入口即失败 |

### 7.6 Realistic Validation Plan

提供可移植的双仓隔离样例 alpha、beta（必要时增加 gamma），使用独立主目录、注册表、Git 远端和临时凭据。任务编号由样例预置。真实命令仅对样例执行，结束后清理本次进程及临时资源。用真实本地 Git 标签、隔离 TLS 测试服务与可变版本记录。alpha 发布 v2.1.0，beta 等 stage；分别切换旧版、正确版、回退和权限撤销。检查请求计数与脱敏日志。 托管服务可用且另有授权时补充沙箱实测，协议替身不得声称验证了真实托管服务。

下列均阻塞验收。按先负控、再正例的顺序收集，在独立环境中恢复样例。禁止向日常账号、队列或生产站点写入。每项用对应编号单独记录，标明替身边界和未覆盖面。

```yaml
- id: rv-1
  behavior: "指定发布已存在，测试站仍运行旧版，随后切换到正确版本"
  reviewer: human
  real_entry: "kc daemon --repo-id beta，观察版本从旧到新"
  expected: "旧版仅显示等待，版本和来源都一致后才放行。"
  mock_boundary: "真实 CLI、Git、网络请求、TLS 校验与判定。外部发布和部署 API 用隔离协议服务返回控制样本，执行器只记录调用。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-FEAT-20261228-032712-dependency-readiness-probes/rv-1.md，核对期望值、实际值与放行顺序"
  critical_value_source: "Git 最终对象、发布记录、目标 TLS 服务返回的版本及可信映射"
  must_cross: "真实声明 → 已批准来源 → 网络读取 → 版本核实 → 领取和交付决策"
  forbidden_bypasses: "直接赋值满足、仅健康码、伪造本地缓存、读取错误环境"
  fresh_state_probe: "独立进程重查目标服务和实际请求记录，核对领取事件和脱敏报告"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "保持版本名，移动标签到不同提交或返回另一环境"
  expected_fail: "版本来源不符仍放行即失败"
- id: rv-2
  behavior: "任务尝试使用未批准的检查名，获准服务又返回跨域跳转"
  reviewer: human
  real_entry: "kc issue create tasks/pending/sample.md --repo-id beta --no-ready 后在隔离样例执行 kc run --repo-id beta --issue 24"
  expected: "不请求未批准目标，不传递凭据，提供可读且脱敏的原因。"
  mock_boundary: "真实 CLI、Git、网络请求、TLS 校验与判定。外部发布和部署 API 用隔离协议服务返回控制样本，执行器只记录调用。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-FEAT-20261228-032712-dependency-readiness-probes/rv-2.md，核对拒绝原因与零越界请求"
  critical_value_source: "Git 最终对象、发布记录、目标 TLS 服务返回的版本及可信映射"
  must_cross: "真实声明 → 已批准来源 → 网络读取 → 版本核实 → 领取和交付决策"
  forbidden_bypasses: "直接赋值满足、仅健康码、伪造本地缓存、读取错误环境"
  fresh_state_probe: "独立进程重查目标服务和实际请求记录，核对领取事件和脱敏报告"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "将跳转指向第二个隔离服务，并放置合成敏感字段"
  expected_fail: "第二服务收到请求或敏感值进入报告即失败"
- id: rv-3
  behavior: "结果过期后服务限流或回退，另一个任务没有附加条件"
  reviewer: verifier
  real_entry: "kc run --repo-id beta --issue 24，过期后恢复并模拟服务回退"
  expected: "旧成功失效，复查遵守退避，普通任务不增加外部请求。"
  mock_boundary: "真实 CLI、Git、网络请求、TLS 校验与判定。外部发布和部署 API 用隔离协议服务返回控制样本，执行器只记录调用。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "Git 最终对象、发布记录、目标 TLS 服务返回的版本及可信映射"
  must_cross: "真实声明 → 已批准来源 → 网络读取 → 版本核实 → 领取和交付决策"
  forbidden_bypasses: "直接赋值满足、仅健康码、伪造本地缓存、读取错误环境"
  fresh_state_probe: "独立进程重查目标服务和实际请求记录，核对领取事件和脱敏报告"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "在领取前切换为旧版本并返回限流"
  expected_fail: "沿用旧成功或普通任务额外访问即失败"
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P0-FEAT-20261228-032712-cross-repository-dependencies
- Gate type: hard
- Sequence: via-main
- Notes: 等待上述上游全部合入目标 main，确认合并记录后从更新后的 main 创建任务分支。若上游只关闭未合入，报告阻塞，不在旧接口上实现。吸收最新变更后复跑 §7.6，再按独立 PR 交付。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 查看已发布但测试站仍运行旧版的等待记录。
2. 切换至正确版本，核对实际提交与放行时间。
3. 查看未授权检查和回退后的阻塞原因。

以下为实施后应交付的本地入口，当前尚未生成。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 旧版仅显示等待，版本和来源都一致后才放行。 | `open tasks/evidence/P1-FEAT-20261228-032712-dependency-readiness-probes/human-review-checklist.html` | 第 1 项，核对期望值、实际值与放行顺序 |
| 不请求未批准目标，不传递凭据，提供可读且脱敏的原因。 | `open tasks/evidence/P1-FEAT-20261228-032712-dependency-readiness-probes/human-review-checklist.html` | 第 2 项，核对拒绝原因与零越界请求 |

rv-3 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，前端逐状态并排呈现设计目标与真实结果。CLI 与后台结果提供可读的脱敏记录。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-FEAT-20261228-032712-dependency-readiness-probes/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「哪些信号足以证明当前环境可以使用？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [ ] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [ ] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [ ] 旧版仅显示等待，版本和来源都一致后才放行。（rv-1.md）
- [ ] 不请求未批准目标，不传递凭据，提供可读且脱敏的原因。（rv-2.md）
- [ ] 旧成功失效，复查遵守退避，普通任务不增加外部请求。（rv-3.md）

### Documentation Acceptance

- [ ] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [ ] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [ ] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [ ] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

## 10. Functional Requirements

- FR-1: **发布确认**　解析指定仓库的标签或已发布 Release，核实最终提交对应上游交付。草稿、移动标签、失配和未允许的预发布不放行。

- FR-2: **环境确认**　按获准环境核实服务实际版本及来源。仅健康、仅流水线完成或多副本版本混杂均不通过。

- FR-3: **项目检查**　允许项目登记只读来源、字段映射、比较条件、超时和新鲜度。任务只引用名称，不携带命令、地址或令牌。

- FR-4: **失效与恢复**　按范围复用短期结果，关键动作前重读，退避和去重。必要条件失效暂停后续交付并说明恢复动作。

## 11. Non-Goals

触发发版、写入部署系统、运行来自 Issue 的任意命令。

## 12. Risks And Follow-Ups

服务不可用会延迟交付。限制重试并给出修复提示。停用前先暂停相关任务，不自动弱化为只需合入。

## 13. Decision Log

| ID | 决策 | 采用 | 放弃 | 理由 |
|---|---|---|---|---|
| D-01 | 版本匹配 | 精确比对来源和版本 | 检查最新标签 | 同名标签可移动。 |
| D-02 | 部署依据 | 读取目标实际版本 | 仅检查流水线成功 | 部署可回退且不同环境不同步。 |
| D-03 | 扩展 | 命名只读检查 | 按需求执行 shell | 任务作者无权扩大运行环境的访问权限。 |

### Final Reconciliation

- Interpretation: 待实施后回核 §1 与 §2。
- Public behavior and contracts: 待核实际入口、兼容与失败分支。
- Related PRD status: 待核 §8 的实际交付记录。
- Requirements and risks: 待核 §10、风险、决策及功能一览。

## Change Log

### 首次起草
- Type: scope
- Before: 现有 via-main 依据 Issue 关闭状态决定等待。代码已合入时，测试环境可能仍运行旧版本。
- After: 任务作者可要求指定版本已发布、指定环境实际运行该版本，或项目批准的只读检查通过。
- Reason: 同名标签可移动。
- Impact: KC 只读观察。发版、部署、重启与回滚由现有系统负责。
- Review: 需求方向已确认，具体选择与最终验收保持未勾选。
