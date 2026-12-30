# PRD 交付复查验证计划

所有操作在隔离的本地仓库进行。只读核对真实账本不改变任务状态。不得调用真实业务 API 或以测试输出签署人审。

| 验收项 | 验证入口和反例 | 关键观察 |
|---|---|---|
| rv-1 | 在项目虚拟环境执行 `python tests/support/workflow_delivery/goal_replay.py batch` | 实际 kc run、Git、SQLite 与本地 forge 显示成组交接，两项同轮修复后完整复查 |
| rv-2 | 同上改为 `repeated`，另执行 test_delivery_diagnosis.py | 重复项保留，变更文案不算进展，冻结预算仍生效 |
| rv-3 | 同一反例与 test_agent_recovery_diagnosis.py | 终止摘要和评论读回包含最新核实结果，凭据不泄漏 |
| rv-4 | test_issue_prd_resume.py、test_workflow_owned_delivery.py，真实 Git 与 bare 远端 | 验证正常导航追加、附件篡改、落后基线、脏树、冲突、认领撤销和持久化 |
| rv-5 | test_prd_delivery_metrics.py 和只读报告入口 | 统计同号跨仓、同仓多轮、缺失费用、无签字和签字提交漂移 |

验证边界包括确定性模型、隔离 forge 和测试仓库。rv-4 使用运行器的工作树准备入口，不在日常仓库执行写操作。验证失败应修复后重新运行。保留人工核对和最终独立验证。
