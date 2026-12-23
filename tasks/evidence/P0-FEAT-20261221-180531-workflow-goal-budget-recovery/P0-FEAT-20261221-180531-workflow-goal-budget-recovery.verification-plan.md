# 执行预算与安全恢复 · 执行侧验证计划

适用范围为 [#702](https://github.com/ZataZhang/keda/issues/702) 和 [已归档 PRD](../../archive/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.md) §7.6、§9、FR-1 至 FR-4。以 PRD 原有验收口径为准。第六项来自 Issue 尾部附件链接，单独检查契约，不扩充业务验收项。

## 复跑方式

在指定工作树根目录运行。需要现有项目虚拟环境、Git 和支持独立进程组的 POSIX 系统。本轮在 macOS 上验证。每个场景使用临时 Git 仓库、独立配置与 SQLite，隔离 GitHub 凭据。测试只用本地 Agent 和写入端点控制产出、计量输入和中断时机。由真实 CLI 创建、推进和查询运行，用新的 `run-show` 进程回读，计数另取自文件和进程探针。

```bash
E=tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery
UV_NO_SYNC=1 uv run python "$E/scripts/capture.py" 4 3 2 5 1 6
UV_NO_SYNC=1 uv run kc evidence check --evidence "$E" --json
```

第一条命令逐项先跑负控再跑正例，更新本地文本并追加 `capture.jsonl`。需要单项时只传对应数字。rv-3 正例的四个独立沙盒最多同时运行两个，各自使用文件信号控制中断与恢复顺序。直接复跑单个原始命令可查 `evidence.json` 的 `negative_control`、`command` 字段，不覆盖采集文件。第二条命令按 manifest 复跑正例。执行侧检查与外部独立验证分开记录。

## 正反例矩阵

下表脚本均位于 `$E/scripts/`。负控加 `--negative-control`，要求退出 1 且最后一行是命中具体原因的 AssertionError。超时、启动失败、其他异常或只出现部分预期原因均算采集失败。正例要求退出 0、输出对应 `RVn_PASS` 且无 Traceback。

| 脚本 | 正例的关键观察 | 负控应暴露的差异 |
| --- | --- | --- |
| `rv1_second_turn.py` | 第二轮生成周报，两次真实尝试，末次 ID 一致，用量 140 | 不交付时两轮空转后失败。再按 PRD 断开写入回执、撤销查询权限，验证零重放和零后继 |
| `rv2_budget_limits.py` | 空转、轮次、用量、时间分别调用 2/1/1/1 次。两 Goal 各 100 时均可完成，增加运行总额 100 后仅一次调用。Agent 退出 17 且允许一次重试时，分别设置节点和运行上限一轮，均应只调用一次并保存 100 token、失败尝试和缺口 | 空转上限 3 放行第三轮。运行总额耗尽后第二个 Goal 没有调用，不能满足两个本地额度均可用完的对照 |
| `rv3_concurrent_recovery.py` | 写后中断，首个恢复者卡在查询时启动第二个，检查退出 0/5、一次写入和一次验收。写入真实文件后崩溃，补记时核对原意图、输出及确认检查点的基线逐字段相等，后继 `changed_nonempty` 必须通过。另测确认后再恢复、写前退出、晚写和查询期间落账 | 撤掉只读查询和保留活跃旧进程时分别保持待核对。两个成功断言的差异都应出现 |
| `rv4_unknown_and_takeover.py` | 查询失败后等待核对，取消后查询、写入、后继均无增加。另在写前崩溃后阻塞第二次查询，待取消成功并回读再放行，要求运行快照不变、无新增写入和后继 | 写前退出且省略取消，静止前后都查到 missing，成功补写后无法满足 cancelled 断言 |
| `rv5_usage_restart.py` | 等待前两次累计 100，恢复至 140，期限和前两条尝试不变 | 去掉会话累计语义后两份增量合计 200 |
| `rv6_plan_contract.py` | 05 链接指向存在的归档文件，检查计划契约、FR-1 至 FR-4、rv-1 至 rv-5 和真实工作流命令 schema | 两个临时副本分别破坏计量条款和归档路径，必须同时报告两处差异 |

## R1–R4 定向回归与证据绑定

以下命令均在工作树根目录运行。负控和正例沿用原有 manifest，原文、预期和验收槽位不变。此前版本的脚本和输出在 `$E/pre-r1-r4/`，故障重现记录为 `r1-before.txt`、`r3-before.txt`、`r234-before.txt`。复现基点含上一轮未提交改动，不能单用 HEAD 代替。仅在当前版本复验时执行以下命令，无需还原旧源码。

```bash
export UV_NO_SYNC=1
uv run pytest --no-testmon -v tests/test_workflow_goal_recovery.py tests/test_workflow_cli_recovery.py tests/test_agent_runner_agent_invocation.py -k 'released_writer or operation_launch or committed_receipt or failed_goal_turn or single_attempt_returns'
uv run pytest --no-testmon -q tests/test_workflow_goal_recovery.py tests/test_workflow_cli_recovery.py tests/test_workflow_execution.py tests/test_workflow_owned_delivery.py tests/test_agent_runner_agent_invocation.py tests/test_supervisor_ci_resume.py::test_recover_original_supervision tests/test_agent_runner_run_history.py::test_queued_task_reconciles_latest_needs_reconciliation_workflow tests/test_workflow_completion.py::test_file_rules_reject_stale_empty_and_symlink_but_accept_real_change tests/test_kedacode_operator_skill.py
uv run mkdocs build --strict --site-dir "$(mktemp -d "$PWD/build/issue-702-docs.XXXXXX")"
git diff --check
```

- R1 比对 rv-4 的 `during_query.before`、`cancelled`、`after` 与 `final`。原写入进程在落账前退出，故写入程序启动计数应保持 1，落账与后继为 0。另用 SQLite 测试复核同一实例换版本、独立连接取消后的启动权限。
- R2 在首次释放、另一实例持有和第二次释放三种状态下，使用仍在运行的真实 attempt 尝试提交并创建后继。独立连接回读运行、尝试和全部激活。另覆盖已取得父运行认领后接续失败子图的正常路径。
- R3 从 rv-3 的 `after_write.interrupted_operation.operation.baseline_ref` 对照 `fresh_run_show.executions` 中写入者的输出、检查点与检查节点的 verdict。既有写前、写后、晚写和撤销查询能力的对照全部保留。
- R4 用真实 CLI 的节点轮数、运行轮数、运行 token、缺失用量和跨进程重试五种场景检查退出 17 后的持久状态。额度足够时在第一轮后退出 CLI 并重新 resume，用量累计 200，原失败尝试和截止时间保持不变。另核对拒绝会话续传的单次调用不会在预算判定前另起进程。

将只读获取的 #702 正文原样送入 `uv run python "$E/scripts/audit.py"` 的标准输入。核对最新六组负控均先于正例、HEAD、产品源码摘要、命令、退出码、输出断言及文件摘要。原始输出和脚本按仓库约定仅保存在本地证据目录。独立复核由外部另做，人审项和归档 PRD 不作改动。

## R4 补充复验 · Agent 返回后的异常

沿用 FR-1、FR-2 和 rv-2。下列命令从工作树根目录运行，聚焦用例包含在定向回归内。最后一条只输出现场观察，不覆盖历史文件。

```bash
export UV_NO_SYNC=1
E=tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery
uv run pytest --no-testmon -v tests/test_workflow_goal_recovery.py -k 'goal_definition_requires or goal_postprocessing'
uv run pytest --no-testmon -q tests/test_workflow_goal_recovery.py tests/test_workflow_cli_recovery.py tests/test_workflow_execution.py tests/test_workflow_completion.py::test_condition_validation_and_priority_are_fail_closed tests/test_workflow_completion.py::test_definition_requires_explicit_upstream_baseline tests/test_workflow_completion.py::test_file_rules_reject_stale_empty_and_symlink_but_accept_real_change tests/test_agent_runner_agent_invocation.py::TestSessionResumeInvocation tests/test_kedacode_operator_skill.py
uv run python "$E/scripts/r4_post.py"
```

- 通过定义校验和直接消费冻结节点两条路径检查合并条件。33 个产物、32 个产物加一项显式检查、显式 ID 与自动 ID 重复都应在调用前拒绝。31 个产物加一项显式检查应通过。
- 集成用例在 Agent 返回后分别注入完成检查、回复提取、用量提取异常，重试额度和轮次都有余量。用另一个 SQLite 连接读取尝试、检查点、完成结论及用量。前两种须保留 100 token，最后一种无法核对计量，不得凭空添加事件。三者均只调用一次并进入待核对。
- 真实入口用同一份本地 Agent 和两组输入，节点限一轮且允许重试一次。33 个产物应被 `workflow apply` 拒绝。单个 116 字符文件名使 `file:` 来源超过 120 字符，进程已经返回，此时应保留一轮、一个用量事件和 100 token。用 `workflow run-show` 回读，显式 `resume` 后再查，运行快照和调用次数都不得改变。修复前后原始记录见 `r4-post-before.txt`、`r4-post-after.txt`。
