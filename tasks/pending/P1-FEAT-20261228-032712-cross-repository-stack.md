# PRD: 跨仓库 Stack 开发：隔离试用上游候选版本并按最终版本复验

- GitHub Issue: https://github.com/ZataZhang/keda/issues/801

> ✅ **交付前置**：P0-FEAT-20261228-032712-cross-repository-dependencies 已通过 #810 合入当前 main 祖先；§8 开工顺序已满足。

> ⏸️ **验收状态**：验证阻塞 — 候选进程宿主文件/网络隔离未实现，rv-1 与完整真实验证项保持开放；runner 独立复核和 PR 呈递门禁也未决。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> Part A 供需求方确认，Part B 供实施与验证。以下案例描述预期，尚未执行。

## Feature Overview (功能一览)

需求见 §10，验收场景见 §1。

**现在**　同仓 Stack 可接续上游分支。另一个仓库的 Git 提交不能直接成为本仓业务分支的开发基线。

**改动**　上游开出 PR 后，下游就可以在自己的分支中试用固定候选版本。最终交付前切回实际集成来源并重新验证。

**范围**　仅限一个受信任的跨仓开发来源，显式启用。保留其他交付条件，不替用户发布、合并或更新全局工具。

- **开发资格**（FR-1）仅一个显式跨仓 Stack 来源，唯一 PR、目标分支和当前提交可核验。
- **隔离准备**（FR-2）为 Python、npm、服务或 CLI 创建任务专用环境，验证实际消费版本，限制凭据与网络，不改全局安装和下游正式依赖。
- **漂移处理**（FR-3）每次恢复、提交和交付前核对候选。
- **正式交付**（FR-4）上游先合入。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

同仓 Stack 可接续上游分支。另一个仓库的 Git 提交不能直接成为本仓业务分支的开发基线。等待上游合入会延长交付时间，手工替换本机工具又会影响其他任务。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 两个任务并发试用不同候选，系统已有另一版本 | 每个消费者读到自己的候选，系统版本、另一任务和用户配置都不受影响。 |
| 👀 人审 + 自动验证 | 上游改写候选，最终合入时又改变行为 | 旧成绩失效，候选阶段无法合并；正式来源重验通过后才恢复交付资格。 |
| 🤖 自动验证 | 任务中断后上游被取消，另有同名进程运行 | 保留未提交工作，仅清理自有资源，恢复后仍暂停交付。 |

以上行为样例直接成为验收条件。纠正样例时同步修改对应验证。

**我默默定了这些**

- 提前开发仅靠明确选择，未指定时等待上游合入。
- 首次覆盖 Python 包、npm 包、回环服务和隔离 CLI，使用项目批准的准备方式。
- 候选发生变化时保存已有工作，下次验证先重新绑定。

**我理解为不做**

- 跨仓 Git 变基
- 自动安装不可信分支
- 同时叠加多个候选来源。

候选版本可以缩短开发等待，但只有经过最终来源验证的改动才有资格进入正常交付流程。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

报告可查实际加载了哪个版本、哪些检查已失效、何时可合并以及如何在不丢改动的前提下继续。

### Measurable Objectives

- 每个消费者读到自己的候选，系统版本、另一任务和用户配置都不受影响。
- 旧成绩失效，候选阶段无法合并；正式来源重验通过后才恢复交付资格。
- 保留未提交工作，仅清理自有资源，恢复后仍暂停交付。

## 2. Human Review Map (介入与风险地图)

### 试用尚未合入的代码时，哪些边界必须保留？

建议只在获准的临时环境试用固定版本。候选更新会让原验证失效；上游关闭未合入时保留已有代码，暂停交付。最终版本即使内容相近也要重新验证。

- [ ] 请确认：是否允许提前开发，同时禁止污染共享环境和凭候选结果合并？

**验收**　两个下游可同时使用不同版本，系统工具不变，最终验证记录指向合入后的真实来源。

### 自动门禁

保留未提交工作，仅清理自有资源，恢复后仍暂停交付。

### 本次明确不涉及

跨仓 Git 变基、自动安装不可信分支、同时叠加多个候选来源。

## 3. Usage And Impact After Implementation

维护者批准依赖准备方式。作者指定上游和开发模式。执行者在隔离环境编写下游改动。审查人看到候选与最终来源、重验结果和清理记录。

### Impact On Existing Behavior

旧同仓 Stack、普通等待及用户当前工具链保持原样。不可信来源退回等待，不能隐式使用系统版本。

## 4. Requirement Shape

- Actor — 上下游开发者、环境维护者与审查人
- Trigger — 下游选择提前开发，上游存在唯一可用的候选提交。
- Expected behavior — 两个下游可同时使用不同版本，系统工具不变，最终验证记录指向合入后的真实来源。
- Scope boundary — 仅限一个受信任的跨仓开发来源，显式启用。保留其他交付条件，不替用户发布、合并或更新全局工具。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`agent_runner_dependencies.py` 的 stack 分支负责接续资格，`issue_workspace.py` 选择任务工作树，`worktree_dependency_context.py` 提供环境准备报告。跨仓依赖的候选来源和下游 Git 基线必须分开。

## 6. Recommendation

### Proposed Solution Summary (实现机制)

把依赖版本绑定到任务尝试。复用现有执行、工作树和依赖准备流程，通过受信任配置选择安装或服务适配方式。把可开发与可交付分成两项判定。

### Alternatives Considered

- 隔离单位采用「每个任务和候选提交独立」。放弃「修改全局安装」。并发任务会互相改版本。
- 版本来源采用「实际加载路径和制品摘要」。放弃「只记录分支名」。同一分支可以移动。
- 最终验证采用「切换到合入后的约定依赖重跑」。放弃「继承候选绿灯」。合并结果与候选可能不同。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. 扩展跨仓依赖中的显式 stack 声明，维护上游仓库身份、目标 base、PR 号、不可变 head、可信环境配置版本和本次租约。只提前满足此来源的开发条件，其他必需依赖照常。拒绝环路、多候选、未批准 fork 和身份漂移。不可在本地高权限环境执行来源不明的构建脚本。

2. 下游从自身目标分支创建工作树。上游按已核实 SHA 只读检出到临时目录。使用本机受信任模板及隔离进程，仅允许明确需要的环境变量，无写仓凭据、生产令牌和用户配置。无法满足隔离要求则保持等待。不要在日常机器上替换正在运行的 KC 或 daemon。

3. Python 在临时 venv 安装构建的 wheel，记录导入路径和制品摘要。npm 在独立安装目录消费打包文件，核对模块解析与锁文件。服务只绑定回环动态端口，核对进程归属、健康与版本。CLI 仅对子进程调整路径，记录实际可执行文件和版本。所有类型都以消费者读到的标识为准，样例须能区分全局旧版。

4. 候选变化，先冻结旧报告，再为新版本重新准备并重跑受影响检查。崩溃恢复先核实分支、租约和进程身份。清理仅限本次目录和自有进程；保留下游未提交工作。取消、上游拒绝合入、准备失败均不得回落共享工具或自动重试有副作用操作。

5. 标注候选结果不可用于正式交付。上游 squash 或 rebase 后解析实际合入对象，按项目正式消费方式绑定。若项目需正式发布包或部署，等待该来源证明可用。检查最终 diff 不含临时路径、候选地址和非预期锁文件改动。核对上下游最新树，刷新所有验收证据后才允许进入原合并队列。

实施时同步验证三条链路。rv-1 覆盖 FR-1、FR-2 四种消费者，rv-2 覆盖 FR-3、FR-4，rv-3 覆盖恢复和禁止旁路。 保持既有单仓用法。记录增量耗时、外部请求数及人工接管次数，证据不足不推断规模收益。

### 7.2 Change Impact Tree

- 声明与开发资格 → src/backend/core/use_cases 下依赖判断和工作树选择，保持现有同仓 stack 逻辑。
- 运行与恢复 → 依赖准备报告、进程与文件端口、检查点、PR 监督及合并资格。复用现有任务元数据，不引入共享环境服务。
- No frontend impact。候选与正式结果经 CLI、现有执行证据和 PR 说明展示。
- 更新 docs/guides/agent-runner.md、相关 CLI 帮助、随包 kedacode-operator 和测试。遵循 API → core → engines → infrastructure 边界，核心判断不直接访问网络或操作凭据。沿用 macOS 与 Windows 支持范围。

### 7.3 Executor Drift Guard

先在仓库根目录核对所有调用点与配置覆盖，特别检查恢复和旁路。若路径移动，按语义追踪并先更新本节。禁止为负控向生产应用添加开关。

```sh
rg -n 'evaluate_dependencies|issue_branch_candidates|DependencyPreparationReport|process_merge_queue' src/backend tests
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[固定候选提交] --> B[隔离准备与真实消费] --> C[下游开发]
    C -->|候选变化| A
    C -->|已合入| D[绑定正式来源并重验] --> E[进入正常交付]
    C -->|取消| F[保留工作并停止]
```

```mermaid
erDiagram
    ATTEMPT ||--o{ VERSION_BINDING : records
    VERSION_BINDING ||--o{ CONSUMER_PROOF : verifies
```

### 7.5 Risk Classification Register

| 变更点 | 最高风险与原因 | 介入方式 | 可判失败的检查 |
|---|---|---|---|
| 两个任务并发试用不同候选，系统已有另一版本 | R3 · 权限或并发错误可导致越权或错误交付 | 负责人确认边界，独立复核 | rv-1 · 加载全局包、凭据可见或交叉使用即失败 |
| 上游改写候选，最终合入时又改变行为 | R2 · 影响跨仓行为或交付结果 | 负责人确认边界，独立复核 | rv-2 · 沿用候选绿灯或未重新加载即失败 |
| 任务中断后上游被取消，另有同名进程运行 | R2 · 失败处理影响多步流程 | 执行者与自动验证 | rv-3 · 误杀进程、丢失改动或错误继续即失败 |
| 指南与入口 | R0 · 使用说明 | 执行者 | 按指南从干净环境复现首项，缺入口即失败 |

### 7.6 Realistic Validation Plan

提供可移植的双仓隔离样例 alpha、beta（必要时增加 gamma），使用独立主目录、注册表、Git 远端和临时凭据。任务编号由样例预置。真实命令仅对样例执行，结束后清理本次进程及临时资源。样例 alpha 提供可离线构建的微型 wheel、npm tarball、本地服务和 CLI，分别输出可区分的候选标识 A、B、正式标识 M。beta 两个任务并发运行，另放全局对照 G。实测更新、取消、崩溃后恢复，检查 Python、Node、端口与文件系统。 托管服务可用且另有授权时补充沙箱实测，协议替身不得声称验证了真实托管服务。

下列均阻塞验收。按先负控、再正例的顺序收集，在独立环境中恢复样例。禁止向日常账号、队列或生产站点写入。每项用对应编号单独记录，标明替身边界和未覆盖面。

```yaml
- id: rv-1
  behavior: "两个任务并发试用不同候选，系统已有另一版本"
  reviewer: human
  real_entry: "kc daemon --repo-id beta，运行两个已就绪隔离任务"
  expected: "每个消费者读到自己的候选，系统版本、另一任务和用户配置都不受影响。"
  mock_boundary: "真实 Git、构建安装工具、下游进程和回环服务。只替代托管传输及编程 Agent，真实消费者必须读取版本。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/rv-1.md，核对四种消费者实际路径与标识"
  critical_value_source: "远端 PR head、合入对象、制品摘要以及下游实际导入或调用结果"
  must_cross: "上游身份 → 隔离准备 → 下游运行 → 恢复核对 → 最终交付资格"
  forbidden_bypasses: "全局安装、只读配置声称版本、用候选报告签发最终通过"
  fresh_state_probe: "新进程核对正式依赖、全局对照、未提交改动和残留进程；核对原 PR 交付资格"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "让一个样例隔离环境缺少指定包，系统有同名旧版"
  expected_fail: "加载全局包、凭据可见或交叉使用即失败"
- id: rv-2
  behavior: "上游改写候选，最终合入时又改变行为"
  reviewer: human
  real_entry: "kc run --repo-id beta --issue 24，切换候选并以 squash 合入后续跑"
  expected: "旧成绩失效，候选阶段无法合并；正式来源重验通过后才恢复交付资格。"
  mock_boundary: "真实 Git、构建安装工具、下游进程和回环服务。只替代托管传输及编程 Agent，真实消费者必须读取版本。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/rv-2.md，核对候选变更、正式版本与验证时间"
  critical_value_source: "远端 PR head、合入对象、制品摘要以及下游实际导入或调用结果"
  must_cross: "上游身份 → 隔离准备 → 下游运行 → 恢复核对 → 最终交付资格"
  forbidden_bypasses: "全局安装、只读配置声称版本、用候选报告签发最终通过"
  fresh_state_probe: "新进程核对正式依赖、全局对照、未提交改动和残留进程；核对原 PR 交付资格"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "让最终版本与候选返回不同结果，首次正式验证应失败"
  expected_fail: "沿用候选绿灯或未重新加载即失败"
- id: rv-3
  behavior: "任务中断后上游被取消，另有同名进程运行"
  reviewer: verifier
  real_entry: "kc run --repo-id beta --issue 25，取消上游后从新进程恢复"
  expected: "保留未提交工作，仅清理自有资源，恢复后仍暂停交付。"
  mock_boundary: "真实 Git、构建安装工具、下游进程和回环服务。只替代托管传输及编程 Agent，真实消费者必须读取版本。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "远端 PR head、合入对象、制品摘要以及下游实际导入或调用结果"
  must_cross: "上游身份 → 隔离准备 → 下游运行 → 恢复核对 → 最终交付资格"
  forbidden_bypasses: "全局安装、只读配置声称版本、用候选报告签发最终通过"
  fresh_state_probe: "新进程核对正式依赖、全局对照、未提交改动和残留进程；核对原 PR 交付资格"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "给无关进程相同名称并替换旧租约"
  expected_fail: "误杀进程、丢失改动或错误继续即失败"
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

1. 并排查看两个任务实际读到的版本与系统默认版本。
2. 更新候选，观察旧验证失效。
3. 查看合入后的新来源与业务重验，核对临时资源已释放。

以下为已交付的本地入口（验证层级与替身范围见 evidence-report，主演示录屏见下方播放器）。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 每个消费者读到自己的候选，系统版本、另一任务和用户配置都不受影响。 | `open tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/human-review-checklist.html` | 第 1 项，核对四种消费者实际路径与标识 |
| 旧成绩失效，候选阶段无法合并；正式来源重验通过后才恢复交付资格。 | `open tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/human-review-checklist.html` | 第 2 项，核对候选变更、正式版本与验证时间 |

<video controls src="../evidence/P1-FEAT-20261228-032712-cross-repository-stack/demo-cross-repo-stack.mp4"></video>

rv-3 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，前端逐状态并排呈现设计目标与真实结果。CLI 与后台结果提供可读的脱敏记录。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「试用尚未合入的代码时，哪些边界必须保留？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [x] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [x] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [ ] 每个消费者读到自己的候选，系统版本、另一任务和用户配置都不受影响。（rv-1.md；候选代码文件/网络隔离尚未实现）
- [x] 旧成绩失效，候选阶段无法合并；正式来源重验通过后才恢复交付资格。（rv-2.md）
- [x] 保留未提交工作，仅清理自有资源，恢复后仍暂停交付。（rv-3.md）

### Documentation Acceptance

- [x] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [ ] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。（rv-1 仍缺宿主文件/网络沙箱负控；本轮其余 RV 已重采）
- [ ] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [ ] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

## 10. Functional Requirements

- FR-1: **开发资格**　仅一个显式跨仓 Stack 来源，唯一 PR、目标分支和当前提交可核验。无权限、来源不可信或重复匹配时等待。

- FR-2: **隔离准备**　为 Python、npm、服务或 CLI 创建任务专用环境，验证实际消费版本，限制凭据与网络，不改全局安装和下游正式依赖。

- FR-3: **漂移处理**　每次恢复、提交和交付前核对候选。变更后旧验证立即失效，保留下游代码，撤销或未合入关闭时停止推进。

- FR-4: **正式交付**　上游先合入。按最终版本移除候选覆盖，重验依赖和业务；正常合并条件与验收仍然适用。

## 11. Non-Goals

跨仓 Git 变基、自动安装不可信分支、同时叠加多个候选来源。

## 12. Risks And Follow-Ups

运行外部代码有权限风险。保守拒绝未知来源。暂停功能时保留业务改动，停止本任务临时资源并改用合入后开发。

## 13. Decision Log

| ID | 决策 | 采用 | 放弃 | 理由 |
|---|---|---|---|---|
| D-01 | 隔离单位 | 每个任务和候选提交独立 | 修改全局安装 | 并发任务会互相改版本。 |
| D-02 | 版本来源 | 实际加载路径和制品摘要 | 只记录分支名 | 同一分支可以移动。 |
| D-03 | 最终验证 | 切换到合入后的约定依赖重跑 | 继承候选绿灯 | 合并结果与候选可能不同。 |

### Final Reconciliation

- Interpretation: 实现与验证按 §1 三条行为样例落地：两个任务并发各读 A/B 而系统 G 与用户配置不变；候选改写令旧报告冻结且候选阶段不可交付，正式 M 重验通过后才恢复交付；中断与取消后保留未提交工作、只清理自有资源并保持暂停。§1/§2 人属确认框按规则保持未勾选，未修改其范围。
- Public behavior and contracts: 跨仓 `Sequence: stack`（单个跨仓 URL）在来源 `delivery-sources.toml` 显式 `allow_stack = true` 且配置 `stack_config_version` 时放行开放候选 PR 开发；候选只用于任务隔离环境与提交前核对，不能用于推送/建 PR/合并。`recheck_publication`、`push_changes` 与 `create_draft_pr` 统一要求上游满足合入/验收条件且工作树完成绑定实际 merge_sha 的正式环境重验（final_verified、HEAD/tree/干净树/远端 base 指针一致、diff 无候选路径与锁文件改动）。暂停统一归 `agent/waiting` 并保留 `agent/ready` 供重评；上游未合入关闭转 `cancelled`。本仓 stack 与跨仓 via-main 行为保持原样，No frontend impact。
- Related PRD status: 前置 P0-FEAT-20261228-032712-cross-repository-dependencies 已由合入主线的 #810 提供（提交 60373861 为当前基线祖先，当前 main 无未吸收提交），§8 开工与独立 PR 顺序满足；P0 原有 via-main 契约未削弱。
- Requirements and risks: FR-1 租约身份（来源节点/仓库、PR、base、head、配置版本）与跨仓 Stack 混合本仓必需依赖入口已补回归；FR-4 空验证列表不能产生正式复验通过。rv-1/2/3 的既有真实入口材料仍只证明它们实际覆盖的范围。FR-2 沙箱要求尚未实现：候选构建与消费者目前缺少可跨 macOS/Linux/Windows 的文件系统与网络隔离，环境变量白名单不能替代该边界；Agent 主进程继承 runner 环境。托管传输与编程 Agent 是 PRD 允许的 RV 隔离替身，未声称真实 GitHub 账号实测。
- Validation blocker: 本轮最终代码树上 rv-1/2/3 的真实入口和负控均由 `kc evidence check` 复跑通过；`CI=1 just test` 的 6,055 项与 `uv run mkdocs build --strict` 也通过。但 FR-2 要求的候选构建/消费者/Agent 主进程宿主文件、凭据与网络隔离未落地：`clean_candidate_env` 只过滤环境变量，候选进程仍能使用 runner 用户权限读宿主文件和访问网络；macOS 有可见的 `sandbox-exec`/Docker 可执行文件不等于生产调用链已接入，Linux/Windows 也没有已验证的 fail-closed 适配。现有 rv-1 只证明任务版本/目录隔离与缺包时不回落 G，不能证明安全沙箱。独立 verifier 和 PR 呈递门禁仍由 runner 承担。保持受影响的 FR-2/rv-1 与完整真实验证项未勾；§1/§2 与 Human-Confirmed 项保留给人工。
- Validation follow-up: 接入并验证能包住候选构建、消费者、服务与 Agent 子进程的 macOS/Linux/Windows 隔离边界，缺少或不支持时拒绝启动；以宿主文件哨兵、凭据哨兵、外网拒绝和允许回环服务的负控证明隔离，再从 §7.6 真实入口重采 rv-1/受影响 RV，复跑 `kc evidence check`、`CI=1 just test` 和 `uv run mkdocs build --strict`。runner 在最终 HEAD 执行独立 verifier 并完成 PR 呈递门禁后，按实际证据更新阻塞状态。人工仍负责 Human-Confirmed 与 §1/§2 确认。

## Change Log

### 首次起草
- Type: scope
- Before: 同仓 Stack 可接续上游分支。另一个仓库的 Git 提交不能直接成为本仓业务分支的开发基线。
- After: 上游开出 PR 后，下游就可以在自己的分支中试用固定候选版本。最终交付前切回实际集成来源并重新验证。
- Reason: 并发任务会互相改版本。
- Impact: 仅限一个受信任的跨仓开发来源，显式启用。保留其他交付条件，不替用户发布、合并或更新全局工具。
- Review: 需求方向已确认，具体选择与最终验收保持未勾选。

### 2026-12-30 · 实现与真实验证阻塞复核
- Type: evidence
- Before: PRD 保持未开工横幅，且交付横幅仍写等待 P0 合入；实施缺口和验证状态未核实。
- After: 交付横幅更新为 P0 已合入且开工顺序满足；验收横幅设为验证阻塞。保留全部未证实验收项，并记录实际调用点、现状测试回执和验证阻塞/后续安排。
- Reason: 源码确认跨仓 stack 被拒绝、候选 PR/head/租约契约不存在，且当前 worktree 前端准备会共享主检出 node_modules；不能安全声称候选隔离或生命周期行为已实现。
- Impact: 不开放候选执行旁路；rv-1、rv-2、rv-3 仍未通过。对应现状回执在 evidence 目录，测试只能证明当前边界，不构成目标行为证据。
- Review: 执行侧阻塞记录；§1/§2 与 Human-Confirmed 仍待人工确认，未代勾。

### 2026-12-30 · 实现跨仓候选 Stack 并补齐真实入口验证
- Type: implementation, evidence
- Before: 跨仓 stack 在创建与调度路径被拒绝，候选 PR/head/租约与四消费者隔离不存在，RV 只有旧边界测试，PRD 处于实现缺口阻塞状态，§8 验收标签曾被追加后缀。
- After: 实现 FR-1 单候选身份/批准 fork/不可变 head/环路资格、FR-2 四类消费者任务隔离构建与真实路径消费证明、FR-3 漂移冻结重备与崩溃/取消租约收敛、FR-4 正式 merge_sha 来源复验与推送/建 PR/合并队列统一门禁；恢复 §8 原标签文本，交付横幅与验证阻塞横幅保持和清单一致；更新指南、CLI 帮助与随包 operator 参考；按真实入口正负控采集 rv-1/rv-2/rv-3 证据、对照页与主演示视频。
- Reason: 前序多次尝试停在只写阻塞材料与共享回退风险未闭环；需落地可独立验证的完整产品行为，同时封住验证中发现的 npm 主检出解析与 WIP checkpoint 草稿 PR 旁路。
- Impact: 开放显式受信的跨仓 Stack 试用，默认 via-main、单仓 stack、accepted/merged 与受限别名隐私语义不变；验收清单只勾选已实际执行并留证的执行侧项，独立复核项与人属项保持未勾选并记录补验路径。
- Review: 执行侧已完成 RV 复跑、just test、mkdocs strict build 与结构检查；独立复核结论留给 runner verifier，Human-Confirmed 与 §1/§2 人审勾选留给人工。

### 2026-12-30 · 补齐候选身份与空复验门禁并纠正沙箱状态
- Type: implementation, evidence
- Before: 租约复用与提交门禁只比较 head/config，跨仓候选来源身份可能漂移；混合多个本仓必需 Issue 的跨仓 Stack 被误拒；空正式验证列表可能产生 `final_verified`；Final Reconciliation 把环境白名单误写成候选代码隔离。
- After: 租约准备和提交复核完整比较来源节点/仓库、PR、base、head 与配置版本；允许一个跨仓候选搭配多个本仓必需 Issue；正式复验要求至少一条已配置且全部通过的命令。PRD 明确记录宿主文件/网络沙箱仍缺失并保持验证阻塞。
- Reason: 本轮源码与运行时复核证实历史实现说明高估了隔离边界，不能将凭据环境过滤等同于文件系统与网络隔离。
- Impact: FR-1 身份及混合依赖、FR-4 空验证列表新增回归覆盖；现有 rv-1/2/3 不因这次修复自动重获安全沙箱证明；独立 verifier 与人属项继续按原门禁处理。
- Review: 定向测试与证据门禁需在本次最终代码树上重跑；沙箱能力需要跨平台隔离实现后补测，未代勾未覆盖的 Acceptance Checklist。

### 2026-12-30 · 最终树复验与沙箱边界披露
- Type: evidence
- Before: rv-1/2/3、完整测试及文档构建需要在本次最终代码树复跑；rv-1 的消费者隔离记录没有明确列出宿主文件/网络覆盖边界；生命周期事件拆分后完整 AST 测试还暴露了租约到期时间回执回归和旧测试替身绑定位置漂移。
- After: `kc evidence check --evidence tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack` 在 300 秒门禁内完成 3/3；`CI=1 just test` lint 通过且 6,055 项通过；`uv run mkdocs build --strict` 构建成功。修复恢复事件的心跳提供器注入，并让发布测试替身绑定实际实现模块；在 rv-1、evidence report 与 verification plan 中明确记录当前实现没有候选宿主文件/网络隔离且 Agent 子进程仍继承 runner 环境。
- Reason: 复验用于确认先前 17 项完整增量失败已收敛并重采真实入口；披露边界避免把隔离目录、环境变量白名单或进程组清理误称为安全沙箱。
- Impact: rv-1/2/3 的已声明负控和正例在最终树通过，但 rv-1 的 FR-2 文件/网络安全边界仍无产品实现或负控；相关 Behavior/Validation Acceptance 保持未勾，PRD 横幅继续为验证阻塞。
- Review: 执行侧可复现实验与常规验证通过；沙箱实现、独立 verifier、PR 呈递门禁和人属确认仍未完成，不据此宣称 PRD 已验收。
