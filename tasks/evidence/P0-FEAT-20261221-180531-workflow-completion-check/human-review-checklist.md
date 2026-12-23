# 工作流完成检查节点 · 人工审查清单

本页汇总 PRD §9 中仍未确认的两个 Human-Confirmed 项。完成检查（completion check）是读取文件、Git、Issue 和批准命令的真实证据，全部必需条件通过才允许工作流进入成功分支的机制。

回复方式：每项可回复“同意”，或列出与预期不符的具体差异。不要在未查看证据时替他人勾选。

## 1. 是否确认 D-01 与 §1 的行为边界？

判断错误会让“助手自称完成”或陈旧文件被误当成真实交付。

PRD 原话：

> 确认 D-01 的选择及 §1 行为范围。

D-01 选择“全部必需证据通过才放行”，拒绝“允许助手自述完成就放行”。范围包括文件、Git 新提交、精确 Issue 和批准命令；不支持通用脚本解释器、自动发布或用模型覆盖硬条件。权限不足交人工，结果未知待核对，均不自动返工。

可对照证据报告 `P0-FEAT-20261221-180531-workflow-completion-check.evidence-report.md` 的 rv-2 至 rv-5 摘要；这些机器项无需逐个打开原始 JSON。

## 2. §9.1 的周报实际证据是否符合预期？

判断错误会让缺章节的周报进入成功分支，或让补齐后的正确周报仍被阻塞。

PRD 原话：

> 查看 §9.1 的实际证据并确认符合预期。

[查看周报两次真实运行的输出](https://github.com/ZataZhang/keda/blob/kc-evidence/issue-701/rv-1-review.txt)。缺章节时运行 `14f47a26-8ff1-488b-8d69-52068fb92c60` 停止，补齐后运行 `02beedbc-123a-4867-a41f-8393636eeecb` 仅发布一次。

在保留原始记录的工作树中也可以执行

```bash
cat tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/rv-1-review.txt
```

请核对以下实际值：

- 第一段 `missing-sections`：文件 digest 已变化，但 `sections` 为 `incomplete`，`gaps` 只有 `sections`，`publish_execution_count=0`。
- 第二段 `complete`：两个规定章节由批准命令核实，`verdict=complete`、`gaps=[]`、`publish_execution_count=1`。
- 两次运行均有独立 run ID 和生产前 `baseline_ref`，终态由另一进程 `run-show` 回读，不是只看生产命令退出码。

证据报告中的关键原文：`PASS rv-1：第一次指出 sections 缺口且无成功后继；第二次 complete，成功后继恰好一次。`
