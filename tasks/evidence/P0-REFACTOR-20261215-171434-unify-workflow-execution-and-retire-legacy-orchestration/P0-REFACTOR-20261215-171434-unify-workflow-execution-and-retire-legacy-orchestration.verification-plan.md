# Workflow 单一执行引擎验证计划

对应 [PRD](../../archive/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration.md) §5、§7.6 和 §9。以下命令在候选源码根目录执行。每次重放使用临时 HOME、本地 HTTPS 服务、独立 SQLite、真实 Git 及 bare remote，替代 GitHub 传输和付费 Agent。不得指向日常队列。

## rv-1 选择、准入、界面与执行记录

1. 安装仓库和 tests/playwright-e2e 的 pnpm 依赖及 Chromium，运行 `just console-sync`，再运行 `uv run python tests/support/workflow_delivery/replay.py --browser`。检查无效显式选择、预览不产生副作用、默认来源、运行节点、仓库无自动写入定义、Console 默认文案与新页面详情。
2. 运行 `uv run pytest -q --no-testmon tests/test_workflow_selection.py tests/test_agent_runner_orchestration_routing.py tests/test_agent_runner_run_once.py`，对照权限、仓库默认、批次错误隔离和运行归属。
3. 完整验收还须按 §7.6 经浏览器创建、入队、清除覆盖并由 daemon 消费，同批提交错误和有效选择，对照历史来源及修复后重试。

## rv-2 中断、版本升级和等待

1. 运行 `uv run python tests/support/workflow_delivery/replay.py --recovery`。验证发布前中断后由新 daemon 继续，外部成果不重复。
2. 运行 `uv run pytest -q --no-testmon tests/test_workflow_cli_recovery.py tests/test_supervisor_ci_resume.py tests/test_workflow_owned_delivery.py tests/test_rv_timeout_progress.py`。检查恢复、等待、超时预算和未知写入。
3. 完整验收另需运行旧版本，在外部写成功后丢弃响应，再启动候选版本，对照原 PR、待核对状态及重新读取。等待 CI 时改变默认流程并重启，比较新旧任务的快照和提交。

## rv-3 竞争、资源、特殊入口与删除审计

1. 复用 rv-1 两个独立 CLI 进程和第三个查询进程，核对 Agent、远端分支和 PR 计数。完整验收增加两份工作副本、跨仓同号、托管低磁盘隔离卷和恢复水位。
2. 按 §7.1 逐入口核对合法与拒绝路径。运行 `uv run pytest -q --no-testmon tests/test_workflow_execution.py tests/test_workflow_repair_pr.py tests/test_validation_gate_workflow.py tests/test_agent_runner_deliberation_issues.py tests/test_agent_runner_batch_aggregate*.py`。
3. 复核 §5 删除清单、模板边及入口调用，检查上游恢复修复。运行 `just lint --reuse`、`just test`、`uv run mkdocs build --strict` 和 `git diff --check`。核对指南、导航、随包技能。提交与 PR 关联、独立验证及人工验收单独记录，缺项保持待办。
