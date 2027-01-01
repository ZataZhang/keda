# rv-3 · 竞争队列、取消及无关任务

## 最新复跑（2026-12-31 超时根因修复后）

**结果：隔离真实 CLI/daemon 场景通过（98.45s），`kc evidence check` 第 3 项通过（27.7s）。协调端为 `tests/support` 隔离协议服务，非产品协调服务或真实 GitHub。**

- 原始输出：[rv-3-current-cli.txt](rv-3-current-cli.txt)；完整自检输出：[rv-evidence-check-current.txt](rv-evidence-check-current.txt)。
- 命令：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k real_daemon_competitor_and_cancellation_preserve_other_work`。
- 负控：先把 beta 目标 ref 移到竞争提交，oracle refs 断言如预期失败（`f385ca3a…` → `097d8ccd…` rejected），随后恢复。
- 竞争与取消：并发第二协调者与普通队列争抢成员；重叠取消 A 不影响 B 的预留；取消主计划后 alpha 已合入提交 `8aeda08f…` 保留、beta 预留释放。无关普通 PR #4 由真实普通队列 `gh pr merge` 写入 beta bare Git `main`（merge SHA `2bc2e55c…`），gamma 未参与任务保持 `f385ca3a…`。协调 merge 请求为 `[0, 1]`，普通租约记录为 `[(2, 'reserved'), (4, 'acquired'), (2, 'reserved'), (2, 'acquired')]`。

## 产品账本补充证据与历史记录

产品账本的独立连接原子争用、旧代次与释放归属见 [rv-3-product-ledger.txt](rv-3-product-ledger.txt)；产品服务与普通队列的真实托管写入 fencing 尚未接通。早期超时失败日志（`rv-3-real-entry-recovery2.txt`、`rv-3-gate-failure.txt` 等）保留供追溯，已被上方最新结果取代。

## 原清单呈递信息（早期记录）

**层级：隔离端到端与专项；托管协议、权限与保护为替身，未验证真实 GitHub。**

- 执行：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py tests/test_coordinated_merge_queue_guard.py tests/test_coordinated_merge_context_drift.py -k 'daemon_competitor or overlapping_cancel or completed_plan_reconcile or unmanaged_queue_member or case_insensitive or queue_stops_when_refreshed'`
- 观察：重叠计划 B 取消时不能释放 A 的预留，普通 daemon 仍被拒绝；非受控答复后 Issue 改指向不同 PR 时不再 retarget，未变化的普通 PR 仍可推进；取消所有者保留已合入历史。 普通队列在 rebase、Draft 转换和 checks 后重新核对 PR 与稳定仓库节点，变化或未知时停止。
- 证据关系：真实 daemon 与协调 CLI 使用隔离协议端并发，比较成员保留及 Git refs；另从真实普通队列入口改变两次读取的 PR 身份，旧版本错误 retarget PR 12，修复后拒绝且同身份正例仍前进。 刷新上下文的独立负控证明旧实现仍会合并原 PR；修复后多个刷新点的漂移及缺失分别停止，稳定上下文仍可合并。 刷新上下文测试中的 PR #11 合并日志来自 FakeGitHubClient，仅记录模拟调用，未修改 Git 引用。
- 负控：旧实现分别运行 uv run pytest --no-testmon -q tests/test_coordinated_merge_queue_guard.py -k unmanaged_queue_member（两次读取指向不同 PR）和 uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k overlapping_cancel（A 预留后取消 B）。 再运行 uv run pytest --no-testmon -q tests/test_coordinated_merge_context_drift.py，令重新读取的 PR、节点或可用性发生变化。
- 预期红灯：旧实现对未经查询的 PR 12 发起 retarget，且错误释放其他计划预留使普通队列取得成员；若修复后仍允许这些写入或阻止未变化的普通任务，断言失败。 如果后续上下文改为其他 PR、同名仓库节点变化或读取失败时仍发起合并，断言失败。
- 边界：预留 fencing 仅在隔离协议样例中实现；早期专项中的无关普通 PR 只推进至人审等待，本轮另有隔离 daemon 完成合并的记录。PR 身份绑定本身不能证明生产端安全改变受控范围，或旧客户端与 GitHub 原生自动合并受到约束。
- 执行 HEAD：`b5ec3cb34d327f8488221a9b6f500f12a9db188e`；非证据工作文件摘要：`d43a2bdd57a241f0eebceebff5bebe86d84a37a2a0d1f47512932550e11ccbe6`。不是 Git tree，提交后必须重新绑定。

输出：[rv-3-cli.txt](rv-3-cli.txt)、[rv-3-clean-export.txt](rv-3-clean-export.txt)、[rv-3-overlap-negative.txt](rv-3-overlap-negative.txt)、[rv-3-identity-negative.txt](rv-3-identity-negative.txt)、[rv-3-identity-tests.txt](rv-3-identity-tests.txt)、[rv-3-context-negative.txt](rv-3-context-negative.txt)、[rv-3-context-tests.txt](rv-3-context-tests.txt)。

**本轮重采（修改后的工作树，非最终提交树）：**
`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k real_daemon_competitor_and_cancellation_preserve_other_work` 通过。注入 beta 竞争 ref 的负控被 oracle 拒绝；并发取消期间 beta 仍由 daemon 保留。普通无关 PR #4 获得租约、完成签核并走 `gh pr merge`；独立读取 bare Git `refs/heads/main` 得到该 PR 的 merge SHA。取消协调计划后 alpha 的已合入 ref 保留，beta 的普通 PR merge ref 也保留，gamma 未动。原始输出见 [rv-3-ordinary-queue-merge.txt](rv-3-ordinary-queue-merge.txt)。隔离托管端仍是替身；真实 GitHub 与生产 fencing 未验证。
