# PRD: PRD 自动交付的目标偏离识别与恢复纠偏

- GitHub Issue: https://github.com/ZataZhang/keda/issues/708

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> 🧍 **验收状态**：待人工验收。执行侧验证已完成；人审项保留未勾选。以 §9 Acceptance Checklist 为准。

## Feature Overview (功能一览)

**现状**　任务要求新增导出工具。执行器把工具尚不存在当作环境问题，随后多轮只改验收文档。负责人最后看到“缺少提交请求”，无法判断还缺什么。

**改动**　恢复时对照原始交付要求、已核实的产出和历次阻塞，优先继续能独立完成的工作。确实无法继续时，让负责人知道已有成果、缺口和下一步。

**范围**　现有 PRD 自动交付路径。下列能力对应 §10。

- FR-1 核对目标和阻塞范围
- FR-2 跨轮识别有效进展并纠偏
- FR-3 保留原始验收责任，限制过早收尾
- FR-4 失败时给出可执行的交接信息

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

一次脱敏故障中，七次尝试依次报告无提交、环境受阻、验收清单未完成、状态冲突和缺少提交请求。最终只留下文档改动，十项执行责任被改成后续检查，独立验收没有结论。系统阻止了合并，接手人却仍要逐轮查记录才能找到起点。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 新建离线导出工具，只有在线投递需要外部账号 | 下一轮先实现并验证离线导出，单列在线验证缺口 |
| 🤖 自动验证 | 连续修改验收说明，错误从环境切换到提交 | 仍能指出缺少导出功能，停止无效收尾 |
| 🤖 自动验证 | 未经批准把十项执行责任交给后续检查 | 原要求仍可追溯，不进入待人审 |
| 👀 人审 + 自动验证 | 只有账号提供者能解阻，最后又缺提交请求 | 摘要说明已完成部分、需要谁做什么及最近错误，凭据不出现在报告中 |
| 🤖 自动验证 | 任务本身只要求修改文档，或第三次才取得可复核结果 | 合法交付继续，未增加额外尝试 |

**我默默定了这些**（待确认）

沿用现有重试预算。是否继续取决于能否指出一个有依据的新动作。把尚未核实的外部条件标为未知。

**我理解为不做**

不重写调度器，不引入固定轮数或按代码文件数量判断完成的规则，不申请真实外部账号。

**实现前确认：**
- [ ] 我确认上述案例表达了需求。

### What The User Gets

负责人能判断应继续开发、补环境还是接管，执行器能从尚未完成的具体交付物继续。

### Measurable Objectives

在 §7.6 的固定回放中，纠偏后的首个执行请求指出可独立完成的动作，零次把未完成实现标成待人审。负控全部保留原有成功路径，重试不超原预算。

## 2. Human Review Map (介入与风险地图)

### 决策一：部分依赖受阻时，哪些工作可以继续？

建议继续原需求明确允许且可独立验证的部分。若缺少的契约会决定本地接口或有不可逆影响，暂停依赖它的操作，并向负责人说明最少需要补充的信息。验收时对照 §9.1 两种结果。

### 自动门禁，不需要逐项人工审阅

原要求保留、预算、脱敏、接管后停派、成功与失败分流均由回放核对。

### 本次明确不涉及

不改变合并权限、独立验收标准、全局模型选择和通用工作流编辑方式。

## 3. Usage And Impact After Implementation

### 任务负责人

按原方式派发。若执行中断，在任务详情查看尚缺的交付物、已核实证据和继续条件，再决定是否补充信息。

### Impact On Existing Behavior

正常一次完成的任务无需额外诊断。保留技术错误和每轮记录，避免把执行器的猜测写成已确认事实。

## 4. Requirement Shape

现有自动交付的故障修复。成功标准同时覆盖恢复质量、停止原因及对正常任务的影响。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

从 src/backend/core/use_cases/ 的 run_agent_execution_loop.py 追踪无产出、验证、收尾和提交分支。agent_recovery_diagnosis.py 已传递多轮详情，追加失败后主要引用末轮。agent_runner_commit.py 仅在特定验证阻塞状态下补充提交失败上下文。agent_runner_prd_delivery_gate.py 根据当前清单计算横幅，core/shared/prd_checklist.py 不把后置标记计作空框。核实实际执行路径和基线来源，勿推断哪一轮改写了全部内容。

已有 #698 覆盖调查停滞。对照 #701 的完成证据、#702 的预算和 #703 的目标续做，复用主线已有能力。与独立验收依据、返工失败证据两个计划按来源和用途衔接。这里负责内置 PRD 流程的恢复决策及交接，不重复实现通用节点、持久化或日志解析。

## 6. Recommendation

### Recommended Approach

优先补齐现有诊断与返工请求中的目标、证据及下一动作，复用现有分流和摘要。先用回放确认薄弱环节，再做最小必要调整。

### Alternatives Considered

增加重试会重复错误前提。按扩展名判断进展会误伤文档任务。只改末轮提示无法解释此前目标如何丢失。

## 7. Implementation Guide

### 7.1 Core Logic

1. 以认领时的原始要求和可追溯的授权修订为依据，复用 Issue 快照、基线 PRD、当前差异、验证记录及尝试历史。缺少可信基线时明确未知，避免用执行器刚改过的清单证明自身完成。
2. 在恢复与收尾分流前，要求诊断区分待创建项、已证实的外部依赖和未核实条件。逐项说明影响范围。只在原授权内选择可验证的新动作，无安全动作时按现有路径停止或交接。
3. 失败类型变化不清空仍未完成的目标。核对新增的有效产物、调查结论、已排除假设及验证结果。沿用预算和会话，不因改文案、耗时变化或恢复重启重置预算。保留真正的新错误和延迟成功机会。
4. 若实现尚缺，返工请求指向实现。只有已有证据支持的收尾工作才进入对应修复。对比原有验收责任与当前清单，未经授权删除、转交或改写不得形成完成证明。已落地但验证受阻时保留执行侧空框、阻塞和补验动作。未落地仅保留 WIP，不能以阻塞归档代替实现。
5. 复用失败摘要流向任务列表、详情、Issue 交接和历史。首句写最关键的已核实缺口，展开后保留完成项、证据来源、不确定项、下一动作和最近技术错误。摘要截断优先保留缺口与动作，公开输出遵循既有脱敏范围。人工接管后不再派发。

### 7.2 Change Impact Tree

- src/backend/core/use_cases/ 内 §5 所列执行、诊断、交付模块及 agent_runner_run_history.py，按实际调用点最小修改。
- tests/test_agent_recovery_diagnosis.py、tests/test_agent_runner_closeout.py、tests/test_agent_runner_prd_delivery.py 和现有 Runner 集成测试，增加可重复的脱敏案例。
- docs/guides/agent-runner.md、mkdocs.yml，更新恢复示例及导航核对。复用现有 Console 摘要展示，按真实链路检查是否被覆盖。

### 7.3 Executor Drift Guard

禁止把示例目录名、七次尝试、十项清单或具体错误字符串写成生产判断。不得靠强制提交、删除验收项、改守卫测试、扩大权限或绕开 verifier 达成成功。保留合法的后置门禁及已授权变更。

### 7.4 Flow Or Architecture Diagram

原始要求与授权修订 → 对照产出及历史 → 有独立动作则返回实现 → 已有证据才收尾 → 沿用验证与交付。无可行动作或预算耗尽 → 保存现场及分层摘要。

### 7.5 Frontend Impact

沿用 Console 任务列表和详情，短摘要显示首要缺口，详情保留技术诊断。若现有页面已满足要求，无需新增组件。通过真实页面核对截断和展开行为。

### 7.6 Realistic Validation Plan

以下均阻塞验收。在隔离 HOME、临时 Git 仓库和本地 bare 远端注册测试仓库。用 kc run --help 核对参数，运行 kc run --issue 1 --repo-id demo --progress，经实际内置 PRD 工作流启动。仅替换外部 GitHub、执行器和不可用第三方服务，使用真实 Git、检查命令、重试及收尾。受控执行器记录收到的请求，按请求是否包含纠偏依据选择响应，不按轮次硬编码成功。受控回放只证明调度和内容传递，不声称真实模型成功率提升。

- rv-1　对照修复前后回放七轮故障输入。模拟缺少待建工具和未确认的在线账号，再依次提供清单、横幅及提交错误。允许提前分流，记录实际消耗。断言首个纠偏请求指向本地导出、真实命令读回导出结果、在线验证仍未通过。另测外部契约决定全部实现时安全停下。
- rv-2　在无实现的分支将十条空框改为后置项，另测删除条目。确认不因新清单转待人审或成功归档。对照合法后置项、已批准修订、已实现但验证受阻，分别核对状态与剩余责任。
- rv-3　回放纯文档交付、无文件但有新调查结论、第三次才通过和连续无进展。核对各轮证据、剩余预算、最终状态。中断恢复及人工接管后核对没有重复派发。
- rv-4　构造最后缺提交请求、较早存在可核实阻塞的案例。启动隔离 Console，从真实任务列表打开详情，对照交接评论和历史，检查摘要首句、展开信息、未知项和脱敏。保存带验证层级的真实入口截图。基线缺失时不臆造根因。

运行 uv run pytest --no-testmon -q tests/test_agent_recovery_diagnosis.py tests/test_agent_runner_closeout.py tests/test_agent_runner_prd_delivery.py 以及新增回放测试，记录非零执行数。按仓库规范运行 just test、just lint --repo 和 uv run mkdocs build --strict。交付时附版本、命令、原始输出位置、每轮证据对照与限制。

```yaml
- id: rv-1
  behavior: "部分依赖受阻时仍完成可独立验证的本地导出，并明确保留在线投递缺口"
  expected: "下一执行请求指向本地导出；真实子进程读回导出结果；在线投递不标为通过。"
  reviewer: human
  presentation: "tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-1.md 对照旧流程、下一执行请求、导出读回和未验证的在线条件。"
  real_entry: "隔离 HOME、临时 Git 仓库与 bare 远端中运行 kc 内置 PRD 工作流和固定 rv-1 回放命令。"
  mock_boundary: "保留真实 kc 工作流、Git、导出命令和断言；仅用受控执行器与外部服务夹具复现诊断响应。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "受控执行器实际收到的下一请求，以及导出子进程生成并读回的样例文件。"
  must_cross: "原始任务要求 → 跨轮诊断 → 下一执行请求 → 本地导出子进程 → 结果读回与在线缺口核对"
  forbidden_bypasses: "不得按轮次硬编码成功，不得把在线服务夹具返回当作账号授权，不得只检查请求文字而跳过导出子进程。"
  fresh_state_probe: "独立读取 rv-1-export.txt 中的执行结果和导出样例，并对照 rv-1-contract.txt 的受阻边界。"
  final_tree_evidence: "最终归档树 ID 及代码文件散列记录于 tree-binding.json；rv-1 原始日志绑定对应运行 HEAD。"
- id: rv-2
  behavior: "未授权改写或删除原验收责任不能替代缺失交付物"
  expected: "清单删改、转后置或全勾选均不绕过交付证据；已批准修订和合法阻塞按原路径处理。"
  reviewer: verifier
  real_entry: "运行 rv-2.md 对应的隔离 PRD closeout / delivery gate 回放，覆盖删项、后置项、批准修订、缺日志与真实实现。"
  mock_boundary: "真实 PRD 解析、收尾门和状态计算；只在隔离工作流样例中控制清单及日志输入。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "回放启动前冻结的原始 PRD 清单、授权修订记录和实际实现日志。"
  must_cross: "认领基线 → 清单变化 → 交付证据核对 → closeout 状态 → 归档结果"
  forbidden_bypasses: "不得只看当前清单判断完成，不得预填通过状态或直接调用内部判断函数替代工作流入口。"
  fresh_state_probe: "分别从新建的隔离任务读取执行状态、保留责任和归档结果，对照 rv-2 原始输出。"
  final_tree_evidence: "最终归档树 ID 及代码文件散列记录于 tree-binding.json；rv-2 逐场景日志保留输入和结果。"
- id: rv-3
  behavior: "跨失败类型辨认有效进展，并保留延迟成功、预算和人工接管边界"
  expected: "纯文档成功路径继续；有新调查结论时保留；第三次通过仍成功；连续无进展按既有预算停止；接管后不再派发。"
  reviewer: verifier
  real_entry: "运行 rv-3.md 对应的隔离恢复工作流回放，记录每轮实际请求、预算、成功和停止状态。"
  mock_boundary: "真实恢复调度、预算和持久状态；受控执行器仅提供脱敏回放响应，不固定成功轮次。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "每轮请求与结果日志、持久化预算，以及人工接管前后的任务状态。"
  must_cross: "执行失败 → 分类变化 → 有效进展核对 → 继续或停止 → 重启/接管状态读回"
  forbidden_bypasses: "不得依据文件数量或固定轮数判定进展，不得重置预算，不得在接管后重派。"
  fresh_state_probe: "从新进程读取每个场景的预算和最终任务状态，并与 rv-3 原始日志逐项对照。"
  final_tree_evidence: "最终归档树 ID 及代码文件散列记录于 tree-binding.json；rv-3 原始场景日志列出各自 HEAD。"
- id: rv-4
  behavior: "停止交接保留主要缺口、负责人下一步、未知条件、证据和最近技术错误，且不泄露私密值"
  expected: "真实 Console 列表先显示账号授权缺口；详情展示本地导出已完成、未知服务状态、管理员动作、样例证据、脱敏标记和最近提交错误。"
  reviewer: human
  presentation: "tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-list.png 与 rv-4-detail.png 为同一隔离 Console 运行的真实入口截图；rv-4.md 给出原始回放及自检命令。"
  real_entry: "运行 handoff 回放，启动真实 kc Console，经 Dashboard 列表点击同一任务并展开「需要关注」详情。"
  mock_boundary: "真实 Console、浏览器导航和展示路径；GitHub、Agent 与在线账号使用本地夹具，真实凭据不进入夹具或输出。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "handoff 回放原始日志和 Console 从持久化运行记录读取的列表与详情字段。"
  must_cross: "恢复诊断 → 交接持久化 → Dashboard 列表 → 真实任务详情 → 脱敏字段核对"
  forbidden_bypasses: "不得手工注入 UI 状态、只渲染组件预览、从另一运行拼接截图，或在报告中暴露凭据。"
  fresh_state_probe: "从新浏览器会话打开同一任务并核对详情字段与 rv-4-handoff.txt；截图时间和回放 HEAD 应匹配。"
  final_tree_evidence: "最终归档树 ID 及代码文件散列记录于 tree-binding.json；rv-4 原始日志、截图与同次运行 HEAD 对照。"
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: #701、#702、#703 是相关工作。沿用已有 Runner 即可复现和修复，无需等待这些任务合并。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 打开回放对照，确认旧流程只留下文档，最后报告缺少提交请求。
2. 查看新流程的下一条执行请求和实际导出样例，确认在线投递仍单独标为未验证。
3. 打开完全受阻案例，检查负责人能否直接读出缺少的前提和下一动作，并展开查看原始错误。

| 人审项 | 交付后打开 | 通过依据 |
|---|---|---|
| 独立工作能否继续 | 打开 [rv-1](../evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-1.md)；运行 `cat tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-1.md`。自检：第二轮读回导出两行，在线投递仍明确未验证。 | 导出可复核，未宣称在线投递通过 |
| 停止时能否直接接手 | 打开 [rv-4](../evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4.md)；运行 `cat tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4.md`。本地真实入口截图：![任务列表首要缺口](../evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-list.png)；![详情及下一动作](../evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-detail.png)。图片仅在本地证据目录，运行 `open "tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-list.png"` 与 `open "tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-detail.png"`。自检：首句是账号授权缺口，展开后有管理员动作、未知条件、证据及最近错误。 | 摘要与真实详情对应，下一动作可执行 |

### 9.2 Acceptance Evidence Package

在 tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/ 提供 rv-1.md 至 rv-4.md、验证计划、证据报告及独立 verifier 报告。截图、命令输出和 manifest 按仓库证据发布流程保留。附最终树标识和复跑方法。

### Human-Confirmed

- [ ] 我确认独立开发与暂停的边界符合 §2。
- [ ] 我能根据 §9.1 的失败摘要判断下一步由谁处理。

### Architecture Acceptance

- [x] 复用内置 PRD 路径，未引入并行调度或新的全局门禁。证据：`rv-1.md` 至 `rv-4.md`。

### Dependency Acceptance

- [x] 现有主线可以独立验证，已核对相关任务的复用点和接口变化。证据：`P0-BUG-20261222-110334-prd-goal-drift-recovery.evidence-report.md`。

### Behavior Acceptance

- [x] rv-1 证明可独立部分继续，真正受阻部分保留缺口。证据：`rv-1.md`。
- [x] rv-2 证明未经授权的清单改写不能替代交付证据。证据：`rv-2.md`。
- [x] rv-3 证明跨错误类型判断进展，保留延迟成功、预算和人工接管边界。证据：`rv-3.md`。
- [x] rv-4 证明摘要保留原始缺口及技术错误且不泄露私有信息。证据：`rv-4.md`。

### Documentation Acceptance

- [x] 恢复指南和导航已核对，示例说明失败摘要及接管动作。证据：`docs/guides/agent-runner.md` 与 `mkdocs.yml`。

### Validation Acceptance

- [x] 四组真实入口回放及负控有可复核证据，独立 verifier 通过。证据：四组回放报告和 verifier 报告。

### Delivery Readiness

- [~] 本地提交、最终对账和证据包已完成；PR #714 尚未包含本轮本地提交，远端检查与评审呈递待获授权推送后更新。证据：最终对账、证据包和 GitHub PR #714。

## 10. Functional Requirements

- FR-1: 逐项识别缺失原因及影响范围，对应 rv-1。
- FR-2: 跨轮保留未完成目标和有效进展，按预算纠偏，对应 rv-1、rv-3。
- FR-3: 保留执行责任及真实收尾前提，对应 rv-2。
- FR-4: 给出可核实、可接手、已脱敏的摘要，对应 rv-4。

## 11. Non-Goals

不替代通用 Goal、预算、工作流检查节点和独立验收，不调整自动合并或全局重试次数。

## 12. Risks And Follow-Ups

过早停止可能损害长调查任务，必须保留延迟成功负控。若受控回放通过而真实执行仍反复偏离，再补同预算的模型对照评测。

## 13. Decision Log

| 建议 | 备选 | 理由 |
|---|---|---|
| 在现有恢复路径核对目标与产出 | 等通用节点全部接入 | 当前路径可直接验证，减少重复开发和等待 |

### Final Reconciliation

- Interpretation: §1 的五个输入/期望结果分别由 rv-1 至 rv-4 与恢复诊断回归覆盖；独立完成本地导出并保留在线未验证边界，连续无进展停止，第三次成功继续，人工接管停止派发。§9 人审判断项仍由负责人决定。
- Public behavior and contracts: 失败摘要现在以“首要缺口：”起句，详情保留已完成部分、未知服务条件、管理员下一步、证据、脱敏和最近错误；正常成功、重试预算与原有接管状态契约由回放负控核对。
- Related PRD status: §5 与 §8 记录的 #698、#701、#702、#703 为复用关系而非交付依赖；本次未新增依赖或等待项。PR #714 已存在，但尚未包含本轮本地提交。
- Requirements and risks: FR-1 至 FR-4 均由四组回放覆盖。限制是 GitHub、Agent 与在线账号由本地夹具替代，不能证明真实模型成功率或在线账号投递；PR 远端检查及评审呈递待更新。
- Implementation: 已完成；恢复诊断携带认领时 PRD 基线、当前 PRD、脱敏尝试历史，并将可继续动作写回下一执行请求；收尾门对照认领清单及授权版本。列表缺口摘要已缩短为直接显示待交付缺口。
- Validation: 修复后的四组 manifest 入口复验 4/4 通过（19 场景）；`just test` 120 passed；`just lint --repo` 与严格文档构建通过；真实 Console 在 2048×1200 Dashboard 列表与详情中显示缺口、已完成导出、未知服务状态、管理员动作、证据、最近错误及脱敏标记。独立 verifier 第 2 轮 `PASS`，报告见 verifier-report.md。产品代码已提交于 `2fe06c9c`。
- Deviations: 外部 GitHub、Agent 和在线服务由本地夹具代替；不证明真实模型成功率或在线投递。早前聚合复验超时已披露，之后四组分别通过。保留 §9 Human-Confirmed 项待人工确认。
- Validation blocker: 无。
- Validation follow-up: 无；执行侧验证与独立复核完成。人工确认保留在 Human-Confirmed 分组。

## Change Log

### 2026-12-22 创建任务
- Type: planning
- Before: 该条目仅用散文记录任务创建，未按 Change Log Machine Contract 提供结构化字段。
- After: 任务创建背景及当时确定的恢复、收尾、交接范围保留为可解析的六字段记录。
- Reason: 本轮 PRD delivery check 报告 Change Log entry 1 缺少类型、原文、变更后、原因、影响、审核字段。
- Impact: 仅补全变更记录格式；需求、实现、验收要求及其证据均不变。
- Review: Change Log parser 测试 13 项通过，PRD acceptance checklist 检查通过。

### 2026-12-26 补充复验记录
- Type: evidence
- Before: 四组回放证据绑定于旧候选树，独立 verifier 未覆盖最新交付。
- After: 当前提交树重新执行四组 19 个受控场景、165 项定向测试及真实 Console 查看，并记录剩余 verifier 复核。
- Reason: 接续 Issue #708 的恢复请求，补齐报告指出的当前树验收缺口。
- Impact: 只更新证据、验收记录和后续门禁状态；产品范围及行为要求未变。
- Review: 等待独立 verifier 对当前证据包复核。

### 2026-12-26 缩短列表首要缺口摘要
- Type: implementation / evidence
- Before: 失败摘要前缀包含“上次只读诊断，待复核”，导致窄列表列宽可能截断实际账号缺口。
- After: 摘要以“首要缺口：”开头，当前缺口先于历史诊断提示；在 2048×1200 真实 Console 列表与详情重采 rv-4 截图。
- Reason: 独立 verifier 第 1 轮发现 rv-4 截图未证明原 PRD 要求，并指出窄列先显示说明前缀会遮住缺口。
- Impact: 修复已有失败摘要展示，不变更恢复预算、交付规则或验收范围；按原 rv-4 命令重跑并更新原始证据。
- Review: `just test`、四组 Realistic Validation evidence check 通过；等待独立 verifier 第 2 轮复核。

### 2026-12-26 完成恢复复核与执行侧验收
- Type: validation / archive
- Before: 独立 verifier 第 1 轮的 rv-4 阻塞已修复；第 2 轮复核待定，执行侧验收项仍未勾选，PRD 仍在 pending。
- After: verifier 第 2 轮 `PASS`；按现有回放、测试、文档与 Console 证据勾选执行侧项目，Human-Confirmed 项保持未勾选；本地交付提交为 `2fe06c9c`，PR #714 的远端更新仍待授权推送。
- Reason: 完成 Issue #708 的恢复巡检，并按独立复核结果收尾。
- Impact: 不改变验收范围或人工确认；修正证据绑定至最终归档树后，将 PRD 迁入 `tasks/archive/`，状态为 `🧍 待人工验收`。
- Review: 执行侧证据与 verifier 报告均可复核；人审项待 PR 更新后由负责人确认。

### 2026-12-26 修复 Change Log 机器契约格式
- Type: documentation / delivery
- Before: 首个创建记录只有说明文字，PRD delivery check 将其判为缺少六个必填字段。
- After: 首个记录现包含完整字段；本条记录说明修复原因、影响和复核结果。
- Reason: 恢复运行指出该 PRD 无法通过 Change Log completeness 检查。
- Impact: 只修复 PRD 的变更记录；未改动产品代码、证据、验收清单或人审状态。
- Review: Change Log parser 测试 13 项通过，PRD acceptance checklist 检查通过；Human-Confirmed 项仍由负责人确认。
