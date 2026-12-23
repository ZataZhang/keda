# Goal 模式人工审查清单

本页对应 PRD §9 的两项 Human-Confirmed。Goal 的“驱动”指实际推进助手续做的路径：原生目标事件，或由系统在原会话发送缺口。请按顺序回复“同意”或列出具体差异；不要仅根据测试退出码验收。

## 1. 确认驱动选择及行为范围

**决定与风险**：确认是否采用“限轮能力优先，原生无法保证预算时由原会话托管”，且不自动换模型、换工具或另开会话。若判断错误，可能丢失上下文、扩大权限，或把单次任务悄悄改成多轮。

PRD §9 Human-Confirmed 第 1 项原文：

> 确认 D-01 的选择及 §1 行为范围。

执行侧观察：Codex 0.179.0 在一轮上限下只启动一次。auto 和省略策略均选 managed 并在同一会话完成两轮交付。显式 native 不能保证限轮，因此调用前拒绝。无 Goal 的任务仍只执行一次。

证据见同目录 evidence-report 开头的运行 ID 与 `checks/merge-64f57e19/` 下的 auto-recheck、default-recheck、one、native、tokens 日志。请核对限制的是调用次数，单次调用仍可能超出令牌预算。

**回复**：同意该选择及范围，或指出与 §1 行为样例不符的行。

## 2. 核对真实非 Codex 交付证据

**决定与风险**：确认真实 dsh 是否在同一次激活、同一会话内补齐周报，且成功后下游只执行一次。若误判，可能把新会话、重复激活或伪造后继当成安全续做。

PRD §9 Human-Confirmed 第 2 项原文：

> 查看 §9.1 的实际证据并确认符合预期。

执行侧已交叉核对新进程 `run-show`、调用账本和磁盘文件。`checks/merge-64f57e19/rv1_managed_live.log` 中应看到：`write_activation_index=1`、`write_attempts=2`、两个调用使用同一 `session_id`、第二轮 `resumed_session_id` 等于该值、续传提示不含首轮随机值、周报包含该随机值、`downstream_count="1"`。`checks/merge-64f57e19/rv1_managed_cancel.log` 另证明真实取消后只有一次调用且无下游。

打开命令：

```bash
cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/checks/merge-64f57e19/rv1_managed_live.log
cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/checks/merge-64f57e19/rv1_managed_cancel.log
```

**回复**：同意证据符合预期，或列出缺失、身份不符、计数不符及内容不符之处。
