# 人工审查清单 · 工作流目标配置与执行监控

Issue #706 · PRD `P1-FEAT-20261221-180531-workflow-goal-console`

共 2 项决定。交互版：同目录 `human-review-checklist.html`。请按顺序回答“同意”或列出具体差异；不要只回复测试退出码。

## 第 1 项 · 确认 D-01 的选择及 §1 行为范围

**你在决定什么：** 是否接受只编辑仓库自定义工作流，保存只影响新运行，以及 §1 的五条行为边界。**如果判错：** 旧运行会被新配置覆盖，或者把系统模板和拖拽建图误当成交付范围。

术语：**冻结运行快照** = 每次运行启动时保存的定义和 revision，后续编辑不会回写旧运行。

> 只编辑仓库自定义工作流，保存后仅影响新运行。冻结运行快照才能解释为什么某一轮这样执行，也能避免两位编辑者互相覆盖。（PRD §2 D-01 与 §9.2 Human-Confirmed 第 1 条）

![旧运行仍显示原 revision 的真实 Console 截图](rv-1-old-run.png)

真实入口 / live integration：旧运行仍冻结原版本（本地图片）。

证据文件：`tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-1-independent.txt`。可复跑 `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv1`。

- [ ] 同意：只编辑仓库自定义工作流，保存仅影响新运行，§1 行为范围准确。
- [ ] 不同意：在回复中列出解读或范围差异。

## 第 2 项 · 查看 §9.1 的实际证据并确认符合预期

**你在决定什么：** 五个真实场景是否达到 PRD 的用户可见结果。**如果判错：** 可能接受错误驱动、被覆盖草稿、未确认暂停、盲目重跑或不可核对的停止原因。

> 查看 §9.1 的实际证据并确认符合预期。（PRD §9.2 Human-Confirmed 第 2 条）

![rv-1 新运行实际 managed 驱动与目标用量](rv-1-review.png)

rv-1：新版本实际 managed 驱动、缺口和剩余额度（本地图片）。

![rv-2 原生能力限制并禁止保存](rv-2-review.png)

rv-2：具体原生限制和禁用保存（本地图片）。

![rv-3 暂停继续取消的真实回执](rv-3-review.png)

rv-3：pause、resume、cancel 均已生效（本地图片）。

![rv-4 旧版本冲突保留草稿](rv-4-review.png)

rv-4：409 对照最新值且 A 草稿未覆盖，390px 深色（本地图片）。

![rv-5 断连待核对无盲目重跑](rv-5-review.png)

rv-5：断连待核对，不提供盲目重跑（本地图片）。

![rv-5 轮次上限与剩余零轮](rv-5-limit.png)

rv-5：max_turns 与剩余 0 轮（本地图片）。

独立回读：同目录 `rv-1-independent.txt` 至 `rv-5-independent.txt`；主演示 `demo-goal-console.mp4`。

- [ ] 已逐项过目，界面事实符合预期。
- [ ] 有差异：在回复中写明场景、实际值和期望。

## 回复格式

回复“第 1 项同意 / 第 2 项确认”，或按项目列出差异。PRD §9 的 Human-Confirmed 只由人工确认结果回填，执行方不会代勾。
