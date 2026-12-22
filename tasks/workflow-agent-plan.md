# 自定义工作流如何完成目标

**优先让当前节点做完。** 第一轮就给出要交付的内容、判断条件和可用额度。助手正常退出时先读证据，缺件且仍有权限和预算就接着做。进程异常才走恢复。需要另一个角色复核、打回修改时才使用图上的 Loop。

[配置原型说明](../docs/prototypes/configurable-workflows/prototype.md) · [现有 Codex 示例](../docs/guides/workflow-agent-goal.md) · [早停对照记录](evidence/P1-FEAT-20261221-172830-workflow-agent-goal/P1-FEAT-20261221-172830-workflow-agent-goal.evidence-report.md)

## 本轮开发模型

六份 PRD 的开发任务选用 **Kimi K3.1 Pro 标准版**。通过 Kimi Code 执行时显式传入 `--model kimi-code/k3.1-pro`，不使用 Highspeed 版。选择仅用于本组开发任务，保留现有工作流的默认执行器与模型。下文 01 的跨工具验证单独选取测试对象。

2026-12-22 在隔离临时目录用 Kimi Code CLI 2.5.3 进行了两次调用。首轮传入随机编号，要求只回复 `EARLY_STOP`。从 `session.resume_hint` 读取会话 ID，第二次通过 `--session` 指定同一会话，未重发编号。两次会话 ID 一致，返回编号与原值相符。此样本仅验证 CLI 续传，尚未验证 KedaCode 的自动续做、权限、计量与取消。

## 实际入队顺序

使用内置 `delivery`，每个 PRD 顶部声明独立的阶段预设。实现、修复、补证和收尾由 Kimi K3.1 Pro 负责，独立验证用 Luna Max，PR 前审查用 Terra Max，监督和复核用 Terra Medium。程序检查沿用工具节点。PR 后修复沿用执行器选择策略。

**02 → 05 → 01 → 04 → 03 → 06**。02 首先开工，其余每项以 Stack 接续前一项。上游 PR 就绪即可继续。当前执行器只支持单上游 Stack，因此 05 排在 02 后、03 排在 04 后，保证所有功能依赖都被传递。实际调度以各 PRD 的 §8 为准。

## 功能依赖

| 需求 | 优先级 | 前置编号 | 验收关注点 |
| --- | --- | --- | --- |
| [01 通用 Goal 模式与 Agent 能力选择](pending/P1-FEAT-20261221-172830-workflow-agent-goal.md) | P0 | 02、05 | 会话标识与驱动计数 |
| [02 工作流完成检查节点](pending/P0-FEAT-20261221-180531-workflow-completion-check.md) | P0 | 可先做 | 基线、缺口和分支计数 |
| [03 Agent 会话控制与人工接管](pending/P1-FEAT-20261221-180531-workflow-agent-session-control.md) | P1 | 01、05 | 控制对象与请求回执 |
| [04 工作流 Loop 分组与有界返工](pending/P1-FEAT-20261221-180531-workflow-bounded-loop.md) | P1 | 02、05 | 分组轮数及交付次数 |
| [05 执行预算与安全恢复](pending/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.md) | P0 | 可先做 | 外部操作数与预算高水位 |
| [06 工作流目标配置与执行监控](pending/P1-FEAT-20261221-180531-workflow-goal-console.md) | P1 | 01、03、04 | 配置版本、实际驱动和控制状态 |

下图只表示功能间的依赖，不代表队列并发顺序。01 保留早期 P1 文件名及其证据目录，计划按 P0 推进。

```mermaid
flowchart LR
  C[02 完成检查] --> G[01 通用 Goal]
  B[05 预算与恢复] --> G
  C --> L[04 图上返工]
  B --> L
  B --> S[03 会话控制]
  G --> S
  G --> U[06 Console]
  L --> U
  S --> U
```

## 三类任务怎样判断完成

| 场景 | 开工前写清的条件 | 退出时的处理 |
| --- | --- | --- |
| 每周工作总结 | 指定周报有实际内容变化，包含规定章节与可追溯来源 | 只报计划就把缺件交给原会话。只有文件变化还不足以证明内容正确 |
| 阻塞巡检 | 读取指定 Issue，给出阻塞依据和需要谁决定 | 如果目标只是报告阻塞，证据齐全即可完成。若要求解除阻塞却缺授权，转人工 |
| 每日新闻 | 目标日期、有效来源与写入位置可核对 | 查到当天已有合格产物可以按存在条件通过。没有启动记录时先查调度，不能靠节点内续传解决 |

这些是根据最初三个场景设计的验收样例。单凭截图无法证明三次失败都由提前结束造成。

## 当前证据与接入标准

- 本工作树 Codex CLI 0.179.0 原生 Goal 已做隔离对照。故意让首轮只报告进度，单次执行未生成文件，Goal 在一次激活内三轮交付且后继核验通过。样本没有访问真实 Issue。旧报告的 rv 编号只对应首版。
- Codex、Claude、Kimi、Pi、CodeBuddy、Qoder、OpenCode、MCode、DSH 在本仓库存在续传声明。声明只让工具进入候选清单。尤其不能从 Codex 原生样本推出同一工具的托管续传也可靠。
- 01 的首选非 Codex 候选是 Claude Code。每个实际工具须记录版本、入口、配置档、同会话随机值复现、取消回执、权限与计量证据。只对通过的能力标记 verified。版本或配置超出范围回到 unknown。只有安全且满足预算的路径才可选择。
- 06 的原型使用模拟回执。其他工具尚未实测通过，以下新增字段、接口和恢复行为仍是设计。相关的[工作流记忆与评估](pending/P1-FEAT-20261214-145135-standalone-workflow-memory-and-eval.md)和[节点化讨论](pending/P1-REFACTOR-20261211-153000-node-composed-deliberation-and-sunset-planning-entries.md)独立推进。

## 六项共同使用的契约草案

这是节点配置片段。当前可运行的格式见上方 Codex 示例。旧定义没有 goal 就保持单次，已有 goal 省略 strategy 时保持原生，新编辑器创建 Goal 时显式写 auto。

```json
{
  "id": "write",
  "name": "撰写周报",
  "kind": "agent",
  "capability": "agent.lifecycle",
  "budget_seconds": 900,
  "parameters": {
    "role": "writer",
    "goal": {
      "strategy": "auto",
      "objective": "按本周合并记录写周报，列出来源，区分合并与部署。",
      "expected_outputs": ["reports/weekly.md"],
      "checks": [{"id": "sections", "type": "command", "check_id": "weekly-sections"}],
      "max_turns": 4,
      "token_budget": 90000,
      "no_progress_turns": 2
    }
  }
}
```

| 谁负责 | 传递的信息和规则 |
| --- | --- |
| 02 判断 | `goal.checks` 和 `tool.completion_check.parameters.checks` 共用同一结构。每项有唯一 id 与 type。file 提供 path 和规则，git 提供基线引用，issue 提供目标仓库、编号和期望状态，command 只引用已批准的 check_id。旧 expected_outputs 合并为全部必需的非空变更条件 |
| 05 计量 | `run_id → execution_id → attempt_id` 定位运行、激活与尝试。检查点记录所有权版本、确认位置、预算和进展指纹。重启不刷新额度。分组轮数、节点激活、会话轮次分别记账 |
| 01 续做 | `auto` 优先验证过的 native，其次 verified managed。活动原生目标只有一个驱动。托管驱动在明确空闲后送入缺口。`outputs.goal` 保留选择、轮次、用量来源与停止原因 |
| 04 返工 | `loops` 只标注已有回边。仅独立检查节点缺件才能沿已声明的返工边前进。目标预算耗尽或系统失败均不能借回边重开 |
| 03 干预 | 请求包含运行、激活、尝试、预期版本、请求 ID 和动作。能力与操作者权限取交集。重复请求不重复投递，暂停或接管优先于自动续做 |
| 06 展示 | 定义以 expected_revision 保存。运行详情按冻结版本、真实驱动和最近回执展示。操作已发送与已生效分开展示 |

### 同一个判断在节点内和图上的含义

| 证据结论 | 目标节点 | 独立检查节点 |
| --- | --- | --- |
| complete | 执行器确认静止且目标完成后成功 | success |
| incomplete | 预算允许且安全则继续。用尽则 failed 并记录原因 | failed，只有显式分组且缺件可修正才返工 |
| blocked | 等待授权或人工处理 | needs_human，不自动返工 |
| unknown | 停止并核对已有操作 | needs_reconciliation，不触发后继 |

遇到真实执行故障，保留原有错误处理。取消和人工接管优先。仅有进程退出码 0、助手自报成功或旧文件都不能单独证明本次交付。所有判断以冻结条件、明确基线和当前证据为准。
