# #704 人工验收清单

本页集中 PRD §9.2 仍未确认的两项 Human-Confirmed。Loop 分组是用现有节点和连线标出的有界返工范围，不会递归执行任意子图。每项请回复「同意」，或列出与预期不符的具体差异；不要只依据测试退出码验收。

## 1. 确认 D-01 的方案和行为范围

**要决定什么：** 是否接受沿用现有图与激活上限实现有界返工。若判断错误，可能引入第二套递归图执行器，或让系统故障、重复发布进入返工路径。

**PRD 原文（§9.2 Human-Confirmed 第 1 项）：**

> 确认 D-01 的选择及 §1 行为范围。

**实际交付：** 仅 `agent.lifecycle` 和只读 `tool.completion_check` 可作为分组成员；命令、发布、通知、外部写入和等待节点留在组外。只有检查 `failed + incomplete + 非空结构化 gaps` 才返工。首轮完成、达到上限、无进展、权限等待、未知结果和系统故障均不借道。旧图与旧式有界回路不变，不做无限或嵌套循环。

**证据：**

- `rv-1-command.txt`：`RV1 PASS ... review=2 revise=1 collect=1 deliver=1`。
- `rv-3-command.txt`：`RV3 PASS ... state=failed review=2 revise=1 deliver=0`。
- `rv-4-command.txt`：异常、权限等待和未知三例均只有 review=1，零交付。
- `rv-5-command.txt`：`old_review=2 old_revise=1 repeated_resume_duplicates=0`。
- 可复跑：`kc evidence check --evidence tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop`，已实际得到 5/5 passed。

**回复：** 「同意 D-01 与行为范围」，或列出差异。

## 2. 查看 rv-1 人审证据

**要决定什么：** 首轮缺来源、第二轮通过时，是否只重复修订和复核，初始收集与最终交付各一次并记录两轮。若判断错误，可能重复付费收集、重复发布或丢失返工轮次。

**PRD 原文（§9.2 Human-Confirmed 第 2 项）：**

> 查看 §9.1 的实际证据并确认符合预期。

**证据：**

打开 `tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/rv-1-review.txt` 的「人审摘要」：

```text
activation_counts: collect=1, draft=1, review=2, revise=1, deliver=1
collect_file_count: 1
deliver_file_count: 1
agent_sequence: draft, revise
rework_input.iteration: 2
second_review_loop.exit_reason: complete
```

运行 ID、revision 和执行 ID 均来自真实 CLI 响应；同文件保留新进程 `run-show` 原始回读。可执行：

```bash
open "tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/rv-1-review.txt"
```

**回复：** 「同意 rv-1 证据符合预期」，或列出差异。
