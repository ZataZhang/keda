# PRD: 修复推送后只刷新一次对应提交的 PR 验证证据

> ✅ **交付前置**：无。以 §8 Delivery Dependencies 为唯一事实源。
>
> ✅ **验收状态**：已验收。项目负责人确认 §9 的决定后合并了 [PR #603](https://github.com/ZataZhang/keda/pull/603)，合并内容与已验证版本一致。

- GitHub Issue: https://github.com/ZataZhang/keda/issues/599

Part A 描述审阅者会看到什么。Part B 列出两条返工路径、提交核对和验证计划。

## Feature Overview (功能一览)

本节概括 §10 的要求，行为以 §1 为准。

- **证据对应新提交**（FR-1、FR-2）。监督者直接修复和恢复中的返工各自只刷新一次。
- **无法确认就暂缓发布**（FR-3）。不把旧材料标成新结果，保留已推送的提交和原有审查条件。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

自动修复可能已经推送成功，审阅者却只看到上一版的验证材料。另一条恢复路径会自己再发一次。如果两处同时发布，用户会收到重复评论。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 预期结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 监督者直接修复，提交从 A 变到 B，并生成本轮证据 | 原 PR 只新增一条证据评论，指向 B 和本轮材料，旧记录保留。 |
| 🤖 自动验证 | 重新接手一条尚未完成的修复请求，成功推送 B | 本轮证据只上传一次，只新增一条对应 B 的证据评论，返工照常收尾。 |
| 🤖 自动验证 | 推送 B 后发现 PR 已前进到 C，或本轮证据上传失败 | 不发布错版或虚假的成功证据，保留已推送的修复和可追查原因，审查条件不变。 |

**我默默定了这些**

- “一次”按一次成功修复的处理过程计算。原 PR 上的旧记录供追溯，普通进度评论另计。
- 仅在有本轮可发布材料且能核实目标时刷新。发布遇错沿用已有的提示方式。

**我理解为不做**

- 不补发历史评论，不追溯修改已完成的验收。
- 不新增自动批准、自动合并或重新执行整轮修复的权限。

只要本轮有有效材料且发布成功，审阅者就能从原 PR 找到唯一对应本次修复的证据评论。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

审阅者直接核对正在审查的提交和材料。维护者可以从记录分辨推送和证据发布各自的结果。

### Measurable Objectives

两个成功样例每轮各上传一次、发布一条证据评论。目标已变的样例不向错误版本发布。上传失败不增加修复轮次。

## 2. Human Review Map (介入与风险地图)

### 推送与证据发布的边界

建议发布失败时保留已推送的提交，明确记录缺失原因。审查者可能暂时看不到新材料，原有验证和签收条件仍须满足。

**请确认：** 是否同意将证据评论的失败单独记录，保持原有交付和签收规则？

- [ ] 同意按修复后的提交核对证据，并独立记录发布失败。

**验收：** 看到唯一一条对应新提交的证据评论。缺少证据时没有新增的通过结论。

自动验证检查上传次数、提交身份和失败路径。首次发布、历史补发与变基策略不在本次范围。

## 3. Usage And Impact After Implementation

- 审阅者仍在原 PR 查看材料，沿用原签收流程。维护者无须手动发起第二次修复来验证这条评论。
- 主 Agent 和开发者沿用原委派方式、修复预算和验证配置。无新增操作。

## 4. Requirement Shape

**Actor** 为 PR 审阅者和负责修复的执行器。覆盖监督者当轮修复及已开始返工的恢复。以本次实际推送的提交为准。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

在 `7dad2ef3` 上隔离调用 `execute_repair`，替代外部修复、推送和远端查找，保留真实发布函数签名。返回修复结果的同时出现缺少必填关键字 `head_sha` 的警告。该复现证明调用契约已断，未对线上 PR 执行修复。

- `pr_supervisor_repair.py` 在 `mutate_git_ref_with_recovery` 后调用 `publish_validation_evidence_best_effort` 时漏传提交。`pr_supervision_nodes.execute_pr_rework_once` 随后只写返工完成记录。
- `agent_runner_issue_handlers._process_running_rework` 在修复或变基后已带新提交刷新。只给内层补参会使这条路径重复发布。
- `agent_runner_validation_publication.py` 现有发布逻辑先上传，再尝试读取 PR 上下文补充指纹。上下文不匹配不会自动阻止旧版评论，不能依赖指纹计算来拦截已知错版。

**Existing PRD Relationship**。承接 [#599](https://github.com/ZataZhang/keda/issues/599)，沿用[证据自检](../archive/P1-FEAT-20261030-163441-evidence-self-check.md)与[中断恢复](../archive/P1-FEAT-20261024-162357-agent-interruption-recovery.md)。现有 pending 中的状态刷新、认领和额度处置均不提供此前置契约。

**No frontend impact**。复用现有 PR 证据评论和日志格式，不修改 Console、管理站、桌面或 CLI 表面。daemon 场景在 macOS/Linux 验证。

## 6. Recommendation

### Recommended Approach

让共享修复路径负责本次推送后的证据刷新，恢复路径的外层仅保留原有变基刷新。沿用既有发布函数，避免引入跨进程去重存储。

### Proposed Solution Summary (实现机制)

一次取出经过验证、欲推送的提交，供 Git 变更与发布使用。推送确认后核对目标 PR 和新提交，满足现有材料条件时调用一次。保持证据失败的非致命语义，不能吞掉失权退出。不能将发现旧证据目录视作新验证成功。

## 7. Implementation Guide

本节是基于当前仓库的动态实施指南。发现额外影响、隐藏依赖、边界情况或更优路径时，先更新本 PRD 再继续。

### 7.1 Core Logic

1. 先用保留关键字签名的测试覆盖两个真实调用方。区分修复前的 `expected_head` 和推送的 `desired_sha`。用后者绑定新证据，禁止从稍后漂移的本地 HEAD 或另一个 PR 推算。判断证据目录是否有本轮材料时比较文件内容摘要，不依赖可能保持不变的大小和 mtime。
2. 仅在推送成功或远端对账确认成功后，按原分支、已知 PR 身份和提交核对开放 PR。目标已变、不明确或读失败时跳过本轮发布并留诊断。无客户端、无可用材料按原逻辑跳过。检查实际生成的评论标记、材料内容和最终证据分支。若发布中途 PR 前移，材料仍只能标明原始 B，不能给 C 背书。
3. 删除恢复路径对修复的第二次发布，保留其变基行为和后续仍需要的 PR 查询。验证或推送失败沿用失败路径。仅证据上传或评论写入失败时记录脱敏警告，保持原修复结果。证据评论不替代独立验证、checks、人工签收或失权保护。

### 7.2 Change Impact Tree

```text
src/backend/core/use_cases/
├── pr_supervisor_repair.py                 推送与证据使用同一 SHA
├── agent_runner_issue_handlers.py          仅保留变基的外层刷新
├── pr_supervision_nodes.py                 核对直接修复和完成记录
└── agent_runner_validation_publication.py  复用发布与评论格式
tests/ → test_pr_supervisor_repair.py、test_pr_supervision_nodes.py、test_agent_runner_rework_guard.py
docs/guides/agent-runner.md → 说明修复成功与证据缺失的区别
```

逻辑留在 core，远端读写走既有 GitHub 与进程端口。无需新的服务、表或通用发布接口。

### 7.3 Executor Drift Guard

运行 `rg -n 'execute_repair\(|publish_validation_evidence_best_effort\(|build_rebase_repair_complete_comment\(' src/backend/core/use_cases`。确认调用方及提交来源，检查首次发布和手动恢复仍独立。若已有修复，先用两条路径的调用次数确认剩余范围。

### 7.4 Flow

```mermaid
flowchart LR
    A[监督直接修复] --> C[验证并推送 B]
    B[恢复修复请求] --> C
    C --> D{开放 PR 与 B 匹配且有本轮材料}
    D -->|是| E[尝试发布一次]
    D -->|否| F[保留修复结果并说明原因]
    E -->|发布失败| F
    E -->|成功| G[证据指向 B]
```

### 7.5 Risk Classification Register

| 变化 | 等级 | 判定依据 | 介入 | 验证 |
| --- | --- | --- | --- | --- |
| 证据与修复提交绑定 | R3 | 对外发布与人工签收依据 | 人确认 | rv-1、rv-3 |
| 消除重复调用 | R2 | 返工及变基共用处理器 | 自动 | rv-2、变基回归 |
| 文档 | R1 | 误解发布状态 | 自动 | 严格构建 |

### 7.6 Realistic Validation Plan

实施时在 `tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/` 准备隔离脚本。每例使用独立 HOME、真实临时 Git 仓库和裸远端、SQLite、受控 gh 及外部执行器。远端按实际推送返回 PR 的 head，记录每次上传和评论。只在临时仓库执行，不使用真实账号。先运行反例。保留真实验证命令、评论渲染、推送与读回。首次发布和本轮发布按 SHA 分开计数。

```yaml
- id: rv-1
  behavior: 监督者直接修复，提交从 A 变到 B，并生成本轮证据
  reviewer: human
  presentation: "tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-comment.txt"
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 原 PR 只新增一条证据评论，指向 B 和本轮材料，旧记录保留。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "外部 gh 与执行器。启用发布后监督，第一轮要求修复，执行器产生修改、提交请求和独有的材料内容。"
  critical_value_source: "从真实远端分支取得 A 和 B，从实际发出的证据评论与证据分支读取标记和内容。"
  must_cross: "daemon → 监督决策 → execute_pr_rework_once → 实际修复与推送 → 发布 → PR 评论"
  forbidden_bypasses: "不替换发布器或拼接预期评论，不手填新 SHA，不把返工完成评论当证据。"
  fresh_state_probe: "独立进程拉取分支和材料，读回全部评论，比较 PR、提交、次数和材料内容。"
  final_tree_evidence: "rv-1-comment.txt 与 rv-1-real-daemon.txt 保留最终 tree、A、B、评论原文与材料校验。发布或绑定逻辑变化后重录。"
  negative_control: "同一场景先跑未修复树，确认修复确实推送。"
  expected_fail: "基线出现缺少 head_sha 的警告，找不到对应 B 的证据评论。"
- id: rv-2
  behavior: 重新接手一条尚未完成的修复请求，成功推送 B
  reviewer: verifier
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 本轮证据只上传一次，只新增一条对应 B 的证据评论，返工照常收尾。
  tier: R2
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "受控 gh 提供 running 标签、可信未消费请求和既有 PR，保留真实关联工作区。外部执行器完成修复。"
  critical_value_source: "实际返工标记、队列选择、Git 引用变更、gh 请求序列和完成记录。"
  must_cross: "队列 → running_rework → _process_running_rework → 推送 → 证据发布与返工完成"
  forbidden_bypasses: "禁止直接调用修复函数，禁止按内容去重后再计数，不能从直接监督路径替代。"
  fresh_state_probe: "新进程分别核对上传请求数、评论数、完成标记和下一轮对同一请求的处理。"
  final_tree_evidence: "rv-2-real-daemon.txt 含最终 tree、两类写入和下一轮结果。队列或处理器变化后重跑。"
  negative_control: "仅补 head_sha 而保留两个调用点的隔离对照，另跑原有变基路径。"
  expected_fail: "重复发布、漏掉原变基刷新、残留缺参警告或再次消费同一返工请求均失败。"
- id: rv-3
  behavior: 推送 B 后发现 PR 已前进到 C，或本轮证据上传失败
  reviewer: verifier
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 不发布错版或虚假的成功证据，保留已推送的修复和可追查原因，审查条件不变。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "分别在推送后由第二个真实 Git 工作区推进到 C，或让证据远端拒绝上传。外部 gh 与执行器受控。"
  critical_value_source: "真实远端引用、拒绝上传的退出码、评论、标签和日志。"
  must_cross: "确认修复推送 → 重读 PR → 版本核对或上传失败 → 保留原审查条件"
  forbidden_bypasses: "不人为抛出内部异常，不伪造通过标签，不跳过推送。"
  fresh_state_probe: "在新进程检查 B 仍在历史中、没有错版证据或额外修复，日志可说明原因。"
  final_tree_evidence: "rv-3-real-daemon.txt 与 rv-3-upload.txt 绑定最终 tree、两组远端读回与处置。异常处理改动后重跑。"
  negative_control: "恢复 PR 匹配和上传能力后，在独立初始状态重跑。"
  expected_fail: "正常对照也没有证据，或失败样例出现错版发布、回滚和额外批准，均失败。"
```

失败先检查是否进了目标路径，再按验证、推送、远端读取、上传、评论顺序定位。补测无客户端、无材料、评论失败和推送失败。运行 `uv run pytest -o addopts= -q tests/test_pr_supervisor_repair.py tests/test_pr_supervision_nodes.py tests/test_agent_runner_rework_guard.py tests/test_agent_runner_validation.py`、`just test` 和 `uv run mkdocs build --strict`。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 关联既有 Issue 599。本项独立实施，合入前同步主线并复跑两条返工路径。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（隔离 Git 与受控 GitHub 的真实发布请求）

1. 从仓库根打开下表中的记录，找到原 PR、旧提交 A 和新提交 B。
2. 查看新增证据评论的原文，核对其中的提交与远端实际 B 一致。
3. 核对所引材料包含本轮独有内容，原记录仍在。恢复和失败对照由 verifier 复核。

| 项目 | 打开 | 执行者先核对 |
| --- | --- | --- |
| rv-1 隔离 PR 证据 | `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-comment.txt`；读回摘要 `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-real-daemon.txt` | 受控 forge 中 PR 从 A 推到 B；新进程读到一条绑定 B 的证据评论和本轮材料，旧 A 记录仍在。 |

### 9.2 Acceptance Evidence Package

见[验证报告](../evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/P1-BUG-20261214-112741-refresh-post-repair-evidence-once.evidence-report.md)与[人工核对清单](../evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/human-review-checklist.md)。

在 `tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/` 保存 `evidence.json`、验证计划、证据报告与独立验证报告。`P1-BUG-20261214-112741-refresh-post-repair-evidence-once.evidence-report.md` 以 `## 人审导航 / Human Review Navigation` 开头。先放可直接打开的记录、执行者核对结论和交付 PR、CI 链接，再列机器复核的请求次数和失败对照。标明受控远端来源，隐去凭据。

### Human-Confirmed

- [x] 核对 rv-1 的证据评论与新提交，并认可发布失败时保留修复及原签收条件。见[签收与合并](https://github.com/ZataZhang/keda/pull/603)、[对应证据](https://github.com/ZataZhang/keda/pull/603#issuecomment-7696019893)。

### Behavior Acceptance

- [x] 推送目标与证据引用同一提交，首次发布、手动恢复、变基和无客户端行为保持原样。证据：`rv-1-real-daemon.txt`、`rv-2-real-daemon.txt`、`rv-1-repair-sha.txt`。
- [x] 缺材料、读失败和写失败不会虚构通过或破坏认领保护。证据：`rv-3-real-daemon.txt`、`rv-3-upload.txt`、`rv-3-failure-paths.txt`。

### Validation Acceptance

- [x] rv-1 通过 `kc daemon run` 核对原 PR、B、材料内容和唯一新增记录。证据：`rv-1-comment.txt`、`rv-1-real-daemon.txt`、`rv-1-unfixed-daemon.txt`、`rv-1-negative-control-same-metadata.txt`。
- [x] rv-2 核对恢复路径的上传次数、评论次数、完成标记和变基对照。证据：`rv-2-real-daemon.txt`、`rv-2-rework-once.txt`、`rv-2-negative-control.txt`。
- [x] rv-3 核对错版及发布失败场景的远端读回。证据：`rv-3-real-daemon.txt`、`rv-3-upload.txt`、`rv-3-failure-paths.txt`、`rv-3-negative-control.txt`。

### Documentation Acceptance

- [x] 指南区分推送与证据状态，附定向回归、本地核心测试及文档构建结果。

## 10. Functional Requirements

- FR-1：在确认本轮推送和目标身份后，按该提交刷新符合要求的证据。
- FR-2：两条修复入口各自只尝试发布一次，保留既有变基、首次发布与手动恢复语义。
- FR-3：版本冲突或发布错误留下可查原因，不回滚修复、不制造通过结论、不扩大写权限。

## 11. Non-Goals

不改评论协议、历史验收、审查门禁、变基策略或跨进程重试账本。不承诺网络超时后的全局恰好一次投递。

## 12. Risks And Follow-Ups

远端可能在读取后继续改变。保留精确提交身份，由现有消费者按版本判断。若观测到跨进程重放造成重复，再评估复用现有副作用账本。发生错版时先停用新增刷新路径并保留推送记录。

## 13. Decision Log

| ID | 选择 | 放弃 | 原因 |
| --- | --- | --- | --- |
| D-01 | 共享修复路径持有发布责任 | 只补缺参 | 恢复处理器已有完整调用。 |
| D-02 | 精确绑定本次推送并独立记录错误 | 评论失败触发再次修复 | 已成功的提交不应重复执行。 |

### Final Reconciliation

- Interpretation: 监督修复和恢复返工共享一次发布。证据绑定本次推送的提交。远端前进或证据上传失败时保留修复和审查条件，等待人工核对。
- Public behavior and contracts: 上传前和评论前重读开放 PR 的编号、来源分支和提交。失权立即向上传播。首次发布、变基、手动恢复、评论协议和签收规则保持原样。
- Related PRD status: 沿用证据自检与中断恢复流程，保留历史验收记录。
- Requirements and risks: 187 项定向测试通过。真实 daemon 三项通过，五组变异如预期失败。直接修复与恢复返工各一条新评论。另一执行者推到 C 时零上传。远端拒收证据时 Git 退出码 1，B 与完成记录保留，零证据评论。正常对照退出码 0，证据评论一条。模型和 GitHub API 使用受控进程。
- Reconciled differences: 仅计成功尝试后新增或内容变化的可上传文件。隐藏路径、缓存、只删除和同分支同提交的替代 PR 均零发布。普通与结构化评论只展示本轮材料，完整证据供重放。人工项留空。只保证单次成功修复内的一次尝试。

## Change Log

### 记录实现进度与真实验证阻塞
- Type: evidence
- Before: `⬜ 未开工`；最终对账尚未执行。
- After: `⏸️ 验证阻塞`；文档与定向验证已完成，RV-1 至 RV-3 保持未勾。
- Reason: 当前实现已落地，但 PRD 要求的真实 daemon sandbox 场景及 fresh-process 远端读回没有在本次 runner recovery 中完成。
- Impact: 不改变需求、风险等级或验收范围；执行侧开放项和后续验证任务保持可见，PRD 不得作为正常待人工验收归档。
- Review: 未经独立 verifier；待 runner 按验证计划完成后复核。

### 使用内容摘要识别本轮证据更新
- Type: behavior
- Before: 文件新旧识别只比较 mtime 与大小；内容等长替换且恢复时间戳时，成功修复仍会跳过证据刷新。
- After: 文件新旧识别比较路径与 SHA-256 内容摘要；mtime 与大小不变的内容替换也会触发本轮发布判定。
- Reason: 独立 verifier 通过实际 `execute_repair` 反例发现用户可见证据漏刷新。
- Impact: 修正 FR-1 的材料更新识别，不改变推送、发布次数、权限或签收条件；同样场景的负控先红，正向测试及 RV-1 至 RV-3 daemon 读回通过。
- Review: 独立 verifier 最终树复核待完成；Human-Confirmed 仍保持未勾选。

### 审查后绑定原 PR 并补验远端拒收
- Type: behavior
- Before: 推送后才查找 PR，快照仅删除也触发刷新，拒收缺少真实记录，验收状态与独立报告不一致。
- After: 修复前绑定 PR，仅新增或改写触发发布。补录真实 daemon 的 Git 拒收及成功对照，恢复验证阻塞和执行侧空框。
- Reason: 防止把旧材料或本轮结果发布到替代 PR。
- Impact: 保持修复推送和原审查条件，不更改验收标准。
- Review: 工作树独立复核 INCONCLUSIVE，正式复核待 runner 提交。

### 2026-12-14 人工接手后的复验修正

- 类型：实现边界与反例
- 原文：成功修复有证据文件变化时刷新，发布错误保留非致命语义。
- 变更后：用发布器的真实文件清单比较内容，忽略隐藏路径与缓存。证据分支保留完整依赖，修复评论仅展示本次新增或改变的文件。失权继续走专用退出。
- 原因：独立复核发现只修改缓存就可能重发旧材料。旧实现把上一版样例也展示在新版评论里，并将失去认领误记为普通发布错误。
- 影响：增加隐藏文件、缓存、失权和混合材料回归。失权覆盖查找、上传、Git 指纹计算和评论。rv-1 同时核对 A、B 的评论与内容，补未修复主线的 daemon 对照。
- 审核：保持原有人工签收和合入条件。

### 2026-12-14 补验完成

- 类型：独立复核与验收记录
- 原文：因缺少干净提交复核而验证阻塞，执行侧清单留空。
- 变更后：对修正后的候选树重新采集证据，独立审阅通过后勾选六项执行侧验收。推送前在干净的最终提交重跑三项场景和 KC 独立验证。
- 影响：仅更新有证据的执行侧结论，保留 Part A 和 §9 人工确认。

### 2026-12-14 合并后记录验收

- 类型：人工验收记录
- 原文：执行侧已完成，待核对修复后的证据评论及发布失败的处理。
- 变更后：项目负责人确认三项验证结果及失败处理决定，在 [PR #603](https://github.com/ZataZhang/keda/pull/603) 完成签收并合并。勾选 §9 的一项人工确认，验收状态更新为已验收。
- 合并事件：`ZataZhang` 于 2026-12-14 20:03:27（UTC+08:00）使用合并提交方式合入。合并提交为 [`21a4b462b0a0c56531faf551e56d1d0e71dc7095`](https://github.com/ZataZhang/keda/commit/21a4b462b0a0c56531faf551e56d1d0e71dc7095)。
- 版本核对：已验证提交 `91841bd218ae4a64bea23c984a585f4158923322` 与合并提交的完整 Git 树均为 `0e04b8d42ba7caf68ee8245d60a7a19125baebe0`。排除本任务的 PRD 与证据记录后，两者的 Git 树均为 `6df51f4c7b4b68cbcf388a74cb42ffa27a0b41ee`。
- 证据：独立验证器 [GREEN](https://github.com/ZataZhang/keda/blob/39bba1e275655838ecd1102c0f33acb74f556eb5/verifier-response.txt)，三项演练均通过。[PR 检查](https://github.com/ZataZhang/keda/pull/603/checks) 中最新的 13 项通过，2 项按配置跳过。[证据清单](https://github.com/ZataZhang/keda/blob/39bba1e275655838ecd1102c0f33acb74f556eb5/evidence.json) 的 SHA-256 为 `9d06f4d278b80ebec0890fc86368d8e2fecf06c4a2b3873fcaa401d3b3797963`。
- 影响：仅记录已完成的验收，保持历史决策、需求与实现不变。
