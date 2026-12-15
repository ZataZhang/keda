# Workflow 执行迁移证据

[验证计划](P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration.verification-plan.md) · [PRD §9](../../archive/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration.md)

基于 bbe0b2d8 的本地工作树。状态为 **INCONCLUSIVE，部分覆盖**。本报告记录执行侧观察，未做独立验收。原始日志和图片仅保存在本地。重放入口在 tests/support/workflow_delivery/，沿用仓库已有的恢复夹具，使用本地 HTTPS 服务、gh 适配脚本和模拟付费 Agent，隔离回放未向线上发布。真实运行另见下节。

## rv-1 默认启动与浏览器读回

`uv run python tests/support/workflow_delivery/replay.py --browser` 通过，见 rv-1-cli.log。工单 73 的预览返回 0，来源为 builtin_default。显式指定 not-installed 时出错，未写工单评论、启动 Agent 或创建运行。正常启动后，第三个 CLI 进程读取运行 bab2f4f6-f426-419f-a6c2-162007347918，节点依次为 claim、prepare、reuse、implement、publish，状态 succeeded。未写入 .kedacode/workflows/delivery.json。

真实 Console 浏览器验证。打开 Backlog 建单窗口，确认工作流空值选项显示内置交付。未点击创建。

![真实 Console 浏览器端到端验证，建单窗口默认值](rv-1-backlog.png)

本地图片。`open "$HOME/code/keda/tasks/evidence/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration/rv-1-backlog.png"`

另一个浏览器上下文经生命周期页输入 CLI 返回的 ID，确认来源为内置默认，状态成功且展示 publish 节点。

![真实 Console 浏览器端到端验证，持久化运行详情](rv-1-delivery.png)

本地图片。`open "$HOME/code/keda/tasks/evidence/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration/rv-1-delivery.png"`

未覆盖浏览器提交、入队到 daemon 消费的连续路径、清除覆盖、历史未知来源、混合批次纠错重试及权限的完整界面对照。

## rv-2 发布中断

`uv run python tests/support/workflow_delivery/replay.py --recovery` 使用候选版启动工单，在已有提交、尚无 PR 时制造故障。夹具先断言 waiting、一次 Agent、零 PR，再仅将 resume_at 提前触发扫描。新进程启动 daemon，检查 recovery 运行成功、一个 PR、仍仅一次 Agent。见 rv-2-daemon.log。

此场景只覆盖同版本发布前接续。尚未证明旧版已经创建 PR 却丢失回执时的升级核对，也没有跨进程完成等待 CI 时变更默认流程的实验。不得据此推断旧任务可直接无损迁移。

## rv-3 竞争与删除复核

两个 kc run 进程在同一工作副本竞争工单 73，均返回 0。rv-1-cli.log 中只有一个 delivery、一个 commit-stages、一个 publication。断言 Agent 日志一条、PR 一条，bare remote 分支与 PR 的 HEAD 均为 4542371fe0aa81d602624ab59ccb954bd7d45ba2。未做双工作副本、双仓同号、真实隔离卷磁盘水位及 §7.1 所有模式的端到端对照。

| §5 入口 | 当前路径与证据 |
| --- | --- |
| routing / queue_pass | _process_routed_issue 保留锁、进度与日志，移除旧 process_issue 回退和 _process_single_issue 转发。 |
| runtime / issue_handlers | run_issue_workflow 选择绑定。四个旧 _process_* handler 已删除。交付、返修、解阻和发布恢复的步骤由随包图和 run_bound_steps 驱动。 |
| execution_loop / supervisor | 删除 execute_agent_request、run_agent_until_committed、_run_supervisor_with_repair_loop。run_commit_workflow 绑定提交阶段，监督与修复由工作流能力执行。保留主线 #626 的超时观测和测试断言。 |
| CLI runner | _run_configurable_workflow 保留参数和退出码适配，调用 resolve_issue_workflow 和 start_selected_issue_workflow。 |
| 存储与文档 | workflow_bound_steps 经工厂使用统一执行引擎。内置流程与用户显式指定的同名公开流程可通过来源与快照区分。指南、导航和随包技能同步更新。 |

源码搜索和上述入口重放支持主路径迁移。没有验证所有失败重试只重跑单个节点。既有诊断策略可能重新执行提交前的子图。未完成独立审查、提交关联或归档。

## 本地检查

- 定向回归通过 897 项，覆盖变更涉及的测试、PRD 生成、孤立运行、修复、验证门、讨论与聚合等，见 rv-3-regression.log。
- 另按计划集中检查选择、路由、提交超时、直发、准入、恢复和 CI 等待，通过 126 项，见 rv-3-controls.log。测试范围有交集，数量不累加。
- just lint --reuse 通过，包含重复代码、层级依赖、规范和文件行数。just console-sync、严格 MkDocs 构建、git diff --check 和 check_prd_evidence.sh 通过。图片检查只证明报告嵌图完整。
- rv-3-files.sha256 保存 102 个变更源码、测试及文档文件的校验值，rv-3-source.diff 保存 core 用例和 CLI 现有文件的删除及替换差异。新增文件另见工作树。
- just test 的完整 lint 通过，核心档 974 项通过，1216 项未选中，见 rv-3-core.log。未在本地执行全量 CI。

## 真实 GitHub 交付与 CI 等待接续

新版在独立工作树中执行 `uv run kc run --repo /Users/zata/code/keda --issue 633 --agent codex --progress`。目标为[真实工单 #633](https://github.com/ZataZhang/keda/issues/633)，普通模式，未给队列设置 ready。实际 Codex 在独立工单工作树修改一行安装文档，提交 e720839f。主运行 5b9cd0d6-2059-4994-bb1a-2c3a6a5d9482 来源 builtin_default，五个节点均成功。提交、发布子运行各一次。纯文档工单按策略跳过 Runner 的完整验证命令，提交前仍执行仓库测试和严格文档构建。

[PR #635](https://github.com/ZataZhang/keda/pull/635) 的 macOS 安装检查因执行机不足取消，单独重跑同一提交成功。[最终明细](https://github.com/ZataZhang/keda/pull/635#issuecomment-7742963011)为 13 项通过、2 项条件跳过。监督运行 b7da2d5b-de86-48c5-9cc3-4f84565132e5 首轮停在 wait_for_ci，另一个进程执行 `kc workflow resume --run <运行 ID>`，同一提交继续监督。该进程使用修复前的代码，摘要为空导致三次多余等待。补充检查明细后，监督在第五轮给出 approve_for_human_review，运行 succeeded。合并提交 053ac2c7。脱敏节点记录见本地 rv-3-live-*.json。

由此补充 GitHub 摘要语义，并将监督已观察的终态与摘要用于去重。160 项定向测试通过，含 SUCCESS、FAILURE 同状态等待和重新进入 PENDING 后完成的对照，见 rv-3-ci-supervision.log。上述线上 PR 不能证明新去重逻辑已在线上触发。未实测 daemon 自动接续此次线上等待。此前 102 个文件的摘要和 897 项回归对应修复前的树，最终代码由本次 PR 的提交和 CI 标识。
