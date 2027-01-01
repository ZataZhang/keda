# rv-2 · 第二步失败和成功丢包后的显式对账恢复

## 最新复跑（2026-12-31 超时根因修复后）

**结果：隔离真实 CLI 场景通过（33.47s），`kc evidence check` 第 2 项通过（49.5s）。协调端为 `tests/support` 隔离协议服务，非产品协调服务或真实 GitHub。**

- 原始输出：[rv-2-current-cli.txt](rv-2-current-cli.txt)；完整自检输出：[rv-evidence-check-current.txt](rv-evidence-check-current.txt)。
- 命令：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k real_cli_recovers_failure_then_a_lost_response`（`invoke` 30s、`drop_started` 15s 限制均未修改）。
- 负控：先将 gamma 目标 ref 提前移动，oracle 断言如预期失败（`a48ffeb8…` → `fc5e08c7…` rejected），随后恢复。
- 第二步失败：alpha main 合入为 `77033d7d…`，beta main 保持 `3821c587…`、gamma main 保持 `a48ffeb8…`，步骤状态为 `merged / failed / pending`，merge 请求索引 `[0, 1]`。
- 远端成功但回包丢失：beta 真实 Git ref 更新为 `5f10a2f5…` 后服务端丢回包，客户端仍在等待时被强制终止（`SIGKILL`）。新进程（独立 HOME、空本地历史库）先 `status` 看到 `unknown` 未重发，再 `reconcile` 确认 beta 已合入且 `attempt_id` 不变，gamma 仍停在 `a48ffeb8…`。
- 显式续跑：`resume` 跳过 alpha/beta，只合并 gamma 至 `fc5e08c7…`；全程 merge 请求索引为 `[0, 1, 1, 2]`，没有自动回滚或重复合并 alpha。
- 超时根因：此前 `resume` 到达丢包点前做了 3 次完整预览刷新（约 18–20s），超过 15s 同步点预算；去除意图后之前的重复刷新、保留意图后的单次复查后，到达丢包点显著提前。

## 产品组件补充证据与历史记录

产品账本与写入器组件的分步失败、持久意图、崩溃及隔离 Git 丢包对账见 [rv-2-product-components.txt](rv-2-product-components.txt)，但尚未贯通产品协调服务的三仓 CLI 正例。早期超时失败日志（`rv-2-gate-recovery2.txt`、`rv-2-real-entry-recovery2.txt` 等）保留供追溯，已被上方最新结果取代。

## 原清单呈递信息（早期记录）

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
