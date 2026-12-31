# rv-2 · 第二步失败和成功丢包后的显式对账恢复

**层级：隔离端到端与专项；托管协议、权限与保护为替身，未验证真实 GitHub。**

- 执行：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py tests/test_coordinated_merge_execution.py -k 'recovers or regressed_reconciliation or discards_or_reassigns or stopped_plan_with_pending or allows_confirmed_unapplied'`
- 观察：alpha 合入、beta 失败、gamma 未动；beta 更新隔离 Git 并丢包后，新进程对账和续跑不重复 alpha。另以真实 CLI 注入回包丢失操作编号，客户端先停止，再按真实回执恢复；不同编号、无证明退回待执行及停止后隐式续跑均拒绝。
- 证据关系：独立 Git 进程读取每阶段 refs 并核对合并请求；真实 CLI 访问隔离服务，篡改的对账回包不会直接改写计划终态。旧客户端面对编号回退和停止状态的负控实际失败，修复后的单元及真实入口回归证明停止和可验证续跑。
- 负控：先运行 uv run pytest --no-testmon -q tests/test_coordinated_merge_execution.py -k 'discards_or_reassigns or stopped_plan_with_pending' 验证旧客户端四项失败；对旧实现运行真实 CLI 测试 -k regressed_reconciliation，注入对账回包退回 pending；另在 beta Git 写成功后丢弃响应并终止等待进程。
- 预期红灯：旧客户端对未知操作可能重新发送或接收另一编号的归因，停止状态也可能隐式执行；修复后若发生新写入、误判归属、第三项提前执行或无法显式续跑，断言失败。
- 边界：丢包、服务端回执及错误回包由协议样例模拟，不证明真实 GitHub 的执行权限、保护或生产协调服务；导出叠加未提交候选，不是最终提交检出。
- 执行 HEAD：`b5ec3cb34d327f8488221a9b6f500f12a9db188e`；非证据工作文件摘要：`d43a2bdd57a241f0eebceebff5bebe86d84a37a2a0d1f47512932550e11ccbe6`。不是 Git tree，提交后必须重新绑定。

输出：[rv-2-cli.txt](rv-2-cli.txt)、[rv-2-clean-export.txt](rv-2-clean-export.txt)、[rv-2-owner-negative.txt](rv-2-owner-negative.txt)、[rv-2-owner-recovery.txt](rv-2-owner-recovery.txt)、[rv-2-recovery-state-negative.txt](rv-2-recovery-state-negative.txt)、[rv-2-reconcile-cli-negative.txt](rv-2-reconcile-cli-negative.txt)、[rv-2-recovery-state-tests.txt](rv-2-recovery-state-tests.txt)。

**本轮重采（修改后的工作树，非最终提交树）：**
`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k 'real_cli_recovers_failure_then_a_lost_response or real_daemon_competitor_and_cancellation_preserve_other_work'` 中 rv-2 用例通过。隔离 bare Git refs 显示首步保留、第二步丢回包后由新 home 对账、gamma 只在恢复后合入；请求计数为 `[0, 1, 1, 2]`。注入 gamma 提前移动 ref 的负控被 oracle 拒绝。本记录不证明真实托管服务或最终提交树。
