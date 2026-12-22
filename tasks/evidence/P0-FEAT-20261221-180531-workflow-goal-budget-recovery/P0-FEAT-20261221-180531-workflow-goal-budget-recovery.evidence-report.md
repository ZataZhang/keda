# 执行预算与安全恢复 · 证据报告

## 人审导航 / Human Review Navigation

| 场景 | 呈递与打开方式 | 执行方已交叉核对的预期值 |
| --- | --- | --- |
| rv-1 · 首轮只报计划，下一轮补齐交付物 | 本地文本：`/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-702/tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/rv-1-review.txt`；在仓库根目录运行 `cat tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/rv-1-review.txt`，或 `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-702/tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/rv-1-review.txt"` | `agent_process_calls=2`，新进程读到 `state=succeeded`、两条真实尝试、`turn_count=2`、用量高水位 `140`；`last_attempt_id` 等于第二条真实尝试；独立打开的周报含“来源：隔离合并记录”。 |

负对照 `rv-1-negative-control.txt` 显示 Agent 始终只报计划时运行 `failed`、调用两次且周报不存在，随后以 `AssertionError` 明确变红；正向证据末尾为 `RV1_PASS`。集中审查入口：`just prd review tasks/archive/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.md`（由 runner 归档后生效；归档前位于 `tasks/pending/` 同名文件）。

其余 rv-2 至 rv-5 是机器判定的预算、并发、未知回执、人工接管与重复计量边界，已由执行方和 `kc evidence check` 复核，不要求人逐项查看原始 JSON。

## 证据身份

- 实现 HEAD：`93a9710c94444c9122296e67d373cc0227316898`（工作树交付改动随本次 runner 提交进入新提交；证据采集时的产品源码树指纹如下）。
- rv-1 至 rv-6 在最终产品代码上于同一批次重采（负控先变红，再跑正例）。6 个正例及 rv-1 负控记录的产品源码摘要 `product_source_sha256` 均为 `8b4a9ab05e366194ba7b5701d5a2f6828141ec1a69020f7891e89691dfddb055`（覆盖 `src/backend` 全部非 `__pycache__` 文件路径与字节，包含新文件且不受后续 PRD/报告编辑影响）；其余负控记录对抗状态与断言。采集后未再改动任何产品源码。
- 真实入口为当前工作树 `.venv/bin/kc` 的 `workflow apply --create`、`validate`、`run --json`、`resume`、`cancel` 和另一进程 `run-show --json`。每个场景有独立临时 Git 仓库、配置与 SQLite，运行 ID 均取自真实 CLI 响应。
- Agent 和外部写入端点仅是确定性本地进程夹具；产品判断、状态迁移、事务、认领、命令构造和持久化均使用真实实现。

## 逐项结果

### rv-1 · 首轮缺件后只补做一次

证据：`rv-1-review.txt`、`rv-1-negative-control.txt`。

- 正向：真实 Agent 子进程执行两次，第二轮写出非空周报，运行成功且不再追加第三轮；两条 attempt 与 Goal 两轮一一对应，用量高水位为 140。
- 负控：Agent 始终只报计划，两个空转轮后 `no_progress` 停止，周报不存在，正向成功断言以 `AssertionError` 变红。
- 证明链：真实 apply/validate/run → Agent 子进程 → 文件证据 → Goal 判断 → SQLite → fresh run-show 与独立文件读取。

### rv-2 · 空转与三类预算上限

证据：`rv-2-budget-limits.txt`、`rv-2-negative-control.txt`。

- 空转：`no_progress`，真实调用和 attempt 均为 2，缺口保留。
- 轮次：`max_turns`，真实调用和 attempt 均为 1。
- 用量：`tokens`，真实调用和 attempt 均为 1，累计高水位为 100。
- 时间：`seconds`，真实调用和 attempt 均为 1，绝对截止带 UTC 偏移。
- 负控把空转上限改为 3，第三轮被放行，要求两轮停止的断言以 `AssertionError` 变红。
- 另有 `test_cli_goal_deadline_expiry_preserves_gap_without_new_attempt` 证明等待期间到期不产生空调用 attempt，保留缺口和上一真实 `last_attempt_id`。

### rv-3 · 写入后崩溃与并发恢复

证据：`rv-3-concurrent-recovery.txt`、`rv-3-negative-control.txt`。

- 写入后 SIGKILL：运行保留 `in_flight` 操作意图；两个恢复者一个退出 0、一个退出 5；独立账本中写入、只读查询、已提交写入和后继均为 1。
- 写入前 SIGKILL：只读回执明确 `missing`，原写入进程组已静止且身份可核对，安全补写一次，后继一次。
- 晚写对抗：旧写入子进程在父 CLI 被杀后继续存活，首次恢复为 `needs_reconciliation`，当时写入与后继均为 0；进程组静止后按已提交回执只补记，最终账本与后继各为 1。
- 负控实际执行无回执和晚写两个场景，把“不能补记成功”和“存活时不得重放成功”两项失败汇总为同一个 `AssertionError`，退出码 1，避免先置断言遮蔽另一项。

### rv-4 · 未知回执与人工接管

证据：`rv-4-unknown-and-takeover.txt`、`rv-4-negative-control.txt`。

- 查询失败：运行保持 `needs_reconciliation`，写入仍为 1，后继为 0。
- `workflow cancel`：运行变为 `cancelled` 且 `manual_takeover=true`；之后 `resume` 退出 1，新增查询、写入和后继均为 0。
- 负控省略取消且回执明确 `missing`，自动补写并成功，要求 `cancelled` 的断言以 `AssertionError` 变红。

### rv-5 · 重复累计用量与重启更新

证据：`rv-5-usage-restart.txt`、`rv-5-negative-control.txt`。

- 前两次同会话累计值均为 100，总扣减保持 100；`--max-nodes 2` 在等待边界退出后由新进程 `resume`，第三次更新到 140。
- 最终三轮、三个事件 ID、三个真实 Agent 进程，原绝对截止不变，Goal 摘要与第三条真实 attempt 对齐。
- 负控去掉会话累计语义，两份合法增量累计为 200，要求高水位 100 的断言以 `AssertionError` 变红。

### 槽位 6 · Issue 尾部共享计划附件与 05 共同契约核对

证据：`rv-6-plan-contract.txt`、`rv-6-negative-control.txt`。

- 来源说明（非新增业务 oracle）：线上 Issue 正文的 `## Realistic Validation` 小节尾部包含 `<!-- kc:attachments -->` 下的链接行 `- [tasks/workflow-agent-plan.md](...)`。门禁的 `extract_realistic_validation_items` 在无 YAML oracle 块时回退匹配 `startswith("- [")`，把该行计为第 6 个清单项（已用运行中 daemon 的同一解释器复现 `count=6`）。因 daemon 进程从主检出加载已导入的解析器代码，本工作树修改解析器不会改变本次门禁输入，也不修改线上 Issue 正文，故在 manifest 中补齐 `item_number: 6`。
- 正向：读取该链接指向的真实文件 `tasks/workflow-agent-plan.md`，断言交付顺序 `02 → 05 → 01 → 04 → 03 → 06`、05 计划行链接本 PRD 且口径为“外部操作数与预算高水位”、`05 计量` 共同契约五条款齐全；同时交叉核对本 canonical PRD 的 FR-1..FR-4 与 `rv-1`/`rv-5` 标记，并通过真实 `kc schema --json` 确认 `cancel` 与 `max-nodes` 存在。末尾输出 `RV6_PASS`。
- 负控：在临时副本中把共同契约条款“重启不刷新额度”篡改为“重启刷新额度”，同一校验函数以 `AssertionError: 05 共同契约缺少条款：重启不刷新额度` 退出 1（记录于 `rv-6-negative-control.txt`）。
- 产品源码未因此改动；`product_source_sha256` 仍为 `8b4a9ab05e366194ba7b5701d5a2f6828141ec1a69020f7891e89691dfddb055`（与 rv-1 至 rv-5 一致）。

## 自动验证记录

本轮实际执行的验证记录：

- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery`：最终源码上 6/6 PASS（清单槽位 1..6）；每项 `RV*_PASS` 必须出现且 `Traceback` 不得出现，单项耗时约 0.7s 至 13.5s（远低于 300s 上限）。
- 六项负控均在最终源码上先执行 `scripts/rv*_*.py --negative-control` 并以退出码 1 和预期 `AssertionError` 变红，随后正例才执行并输出 `RV*_PASS`；rv-3 同次负控汇总两项失败原因，不遮蔽无回执对照。
- `uv run pytest tests/test_workflow_goal_recovery.py tests/test_workflow_cli_recovery.py tests/test_workflow_execution.py tests/test_workflow_completion.py tests/test_kedacode_operator_skill.py -q --no-testmon`：120 passed。
- `uv run pytest tests/test_daemon_parallel_concurrency.py tests/test_agent_runner_orchestration_routing.py tests/test_agent_daemon_shutdown.py -q --no-testmon`：21 passed；其中环境白名单与 `on_spawn` 透传、底层缺参失败闭合均先有红色对照再转绿。`uv run pytest tests/test_process_runner.py -q --no-testmon`：74 passed。
- 首轮完整核心档 `just test`：6662 passed、3 skipped；该轮后补的输出路由小修已由上述 21 条最终源码定向回归覆盖，最终核心档复跑结果由本次交付命令记录。
- `just lint --reuse`：最终源码上 jscpd、pylint-duplicate-code、architecture、guidelines-consistency、max-file-lines 全部 Passed。
- `uv run mkdocs build --strict --site-dir "$(mktemp -d)"`：构建成功；`git diff --check` 通过。PRD 通过 prd skill `check_prd_structure.py` 与 `check_prd_acceptance_checklist.py`。
- 代码复用自检：无复制粘贴微调；复用既有 `IProcessRunner` 端口和进程组终止语义，未用数据加载操作充当业务规则；新增写入身份 helper 均为 2–3 个参数，既有进程端口按 `cancel_check` 的同一模式增加 `on_spawn`；导入方向保持 `api -> core -> engines -> infrastructure`，变量名带来源语义；已同步 `docs/guides/configurable-workflows.md` 与随包 workflow 参考，`mkdocs.yml` 已有该页导航；未新增仅调用一次的小包装函数。

## Checks 记录

- `RECOVERY-001 · PASS`：相同证据空转两轮停止，真实文件变化可继续；重启保留预算和原期限，证据见 rv-1、rv-2、rv-5。
- `RECOVERY-002 · PASS`：同一操作标识的并发恢复与重复累计事件均不重复扣减或派发，证据见 rv-3、rv-5。
- `RECOVERY-003 · PASS`：已提交、明确未发生与不可读取回执分别补记、补写和待核对，证据见 rv-3、rv-4。
- `RECOVERY-004 · PASS`：写入前后真实 SIGKILL、双恢复者竞争、取消后旧写入拒绝均由独立账本和 fresh run-show 核对，证据见 rv-3、rv-4。
- `RECOVERY-009 · PASS`：同一会话累计高水位跨进程保留，后续更新不重置期限，证据见 rv-5。
- `HANDOFF-002 · PASS`：人工取消覆盖自动恢复并阻止后续写入，证据见 rv-4 与认领版本回归。
- `WORKFLOW-001 · PASS`：Goal 阈值、命令回执和后继均来自冻结定义，证据见 rv-1 至 rv-5。
- 未新增通用 Check；现有 RECOVERY/HANDOFF/WORKFLOW 条目已覆盖本次风险，无额外回传项。

## 风险与未覆盖范围

- 互斥与认领版本保证限同机 SQLite，不声称跨设备锁。
- 本地 Agent 协议夹具验证计量去重与持久化，不验证供应商账单，也不承诺精确费用封顶。
- 外部写入端点是隔离仓库内可审计本地进程；未访问生产系统或真实业务数据。
- 独立 verifier 报告由 runner 后续生成结论；本报告不提前声明独立 PASS，PRD 归档由 runner 独占执行。
