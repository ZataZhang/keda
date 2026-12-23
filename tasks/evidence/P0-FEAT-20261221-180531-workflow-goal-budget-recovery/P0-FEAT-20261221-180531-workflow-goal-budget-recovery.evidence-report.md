# 执行预算与安全恢复 · 执行侧证据报告

## 人审导航 / Human Review Navigation

| 场景 | 本地证据与打开命令 | 执行侧核对结果 |
| --- | --- | --- |
| rv-1 · 首轮只报计划，下一轮补齐交付物 | `open "tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/rv-1-review.txt"` | 两次调用、两条尝试，第二次生成含“来源：隔离合并记录”的周报。新进程读到 succeeded，轮数 2、累计 140，末次尝试 ID 一致。 |

[归档 PRD](../../archive/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.md) 的 D-01 和 §9.1 仍由人审确认。本报告仅记录 [#702](https://github.com/ZataZhang/keda/issues/702) 的执行侧复验。合入主线后的结论见[独立复核报告](P0-FEAT-20261221-180531-workflow-goal-budget-recovery.verifier-report.md)。前两轮拒绝分别涉及 R1–R4 和 R4 调用后异常，详见本地 `independent-20261223/`。

## 本轮代码与复现

- 本轮基点 `883d999d` 加上身份保存失败修复后的 `product_source_sha256` 为 `b0b4997f5d567e3dc215f638313aa72e68e7d1056451218a9e9b144afb4845cb`。按 `scripts/rv_common.py` 的规则逐个拼接排序后的 `src/backend` 文件相对路径和字节，排除 `__pycache__`。
- 复跑见[验证计划](P0-FEAT-20261221-180531-workflow-goal-budget-recovery.verification-plan.md)。`evidence.json` 给出正反例命令。每例新建临时 Git 仓库、配置和 SQLite。实际使用本工作树的 `.venv/bin/kc workflow`，由真实子进程生成运行、尝试、文件和账本，另起进程读回。仅控制本地 Agent、写入端点和故障时机。未调用供应商、生产服务或顶层调度命令。
- `capture.jsonl` 逐次追加命令、实际退出码、耗时与脱敏输出摘要。以 `audit.json` 中按文件名核对的最新一批为准，包含脚本、计划、PRD、关键源码和测试文件的摘要。旧样本保存在 `previous-d81da3ac/`，两次复核对应的原始文件、脚本及报告副本依次在 `pre-r1-r4/`、`pre-r4-post/`。后者保留了本次修复前的 12 份采集记录、审计摘要和报告，报告副本追加了 `.txt` 后缀。原始记录与复跑脚本仅留本工作树，未进入 Git 差异。

## 启动回调失败后的恢复

Runner 在 `883d999d` 上确认了固定参数修复，又发现身份落盘失败时可能同时出现外部写入和成功的失败分支。真实 CLI 回归将身份目录替换成普通文件，配置一次重试和一条失败连线。修复前，延迟写入及失败分支都创建了文件。修复后，独立读取 SQLite 确认首次尝试为 unknown，意图保持 in_flight。显式恢复收到 missing 时无法确认旧进程身份，仍停在 needs_reconciliation。未生成失败分支或延迟写入文件。检查运行使用 `run-show`，不把 CLI 退出 0 当作交付成功。

`scripts/spawn_failure.py` 在真实子进程写出标记后让回调抛错，确认原错误传回、进程已回收、独立进程组消失。已经写出的标记仍在，说明终止无法撤销外部结果。日志见 `identity-failure/` 下的 `identity-red.log`、`identity-green.log`、`spawn-failure.txt` 和 `independent.txt`。运行 `uv run pytest --no-testmon -q tests/test_workflow_cli_recovery.py -k writer_identity_failure` 可复验失败连线与恢复路径。

## 固定命令参数复验

合入主线后，批准命令和普通命令的 argv 中出现 `{{operation_id}}` 时，执行器会把它替换成动态运行标识。新增真实子进程回归在修复前读到动态的 `:check` 后缀。修复后原样输出占位符，声明回执查询的命令仍能补记已有操作并拒绝不可信回执。详见 `literal-fix/literal-red.log` 与 `literal-fix/literal-green.log`，7 条聚焦测试通过。

第 3 组负控撤掉回执查询后，旧端点曾因仍要求系统生成标识而在写入前退出。这份无效结果留在 `literal-fix/rv3-invalid-no-receipt.txt`。更新后的端点收到未展开的字面量时，以自身 PID 标识外部流水。脚本额外核对原进程被杀、未产生可恢复意图且流水号与真实写入者一致，仍要求一笔写入、零次查询、零个后继和待核对状态。重跑了引用同一端点的第 3、4 组。

## R4 补充复验 · 调用后异常

`scripts/r4_post.py` 复用 rv-2 的本地 Agent，每次启动都会更新独立计数文件并报告同会话累计 100 token。两组定义均设置 `max_turns=1`、`retry_budget=1`。先在产品摘要 `df7d53cc063907ca1cd25647e5d08e48cf24fac4f9256daf67e655289b2d0863` 上执行，再在合入主线后用相同输入复测。记录分别见 `r4-post-before.txt`（断言失败，退出 1）和 `identity-failure/identity-r4.txt`（退出 0）。

| 真实 CLI 输入 | 修复前 | 本轮回读 |
| --- | --- | --- |
| 33 个合法相对路径 | apply 通过，两次启动后均报超过 32 项，检查点为空 | apply 退出 2，明确提示 1 到 32 项，启动 0 次 |
| 一个 116 字符的文件名 | 加上 `file:` 后超过证据来源的 120 字符限制。两次启动、两次检查抛错，检查点为空 | 运行 `0fadc265-6941-48f4-a729-4ec36110c472` 只启动一次。唯一尝试 `a9becfb9-703d-4eb0-94b3-f91fbc50cf29` 为 unknown。输出和检查点均为 1 轮、1 个事件、100 token，命中 max_turns。运行进入 needs_reconciliation，显式恢复退出 5，再次查询的快照与恢复前相同 |

定义校验、执行前预检共用 Core 的合并条件构造和原有 1–32 项、ID 唯一规则。基线与完成检查消费同一组条件。调用返回后先读取用量，后处理抛错时通过原有缺证据判定产生逐项 unknown，再由同一个 `record_goal_turn` 和待核对事务保存本轮。保留来源字段长度限制，长路径场景仍需核对。未改变普通非零退出、合法重试或累计值去重策略。

`r4-post-focused.txt` 的 8 个用例覆盖定义与旧快照校验、混合条件边界、ID 冲突和三种调用后异常。异常注入层为集成测试，保留真实执行编排及 SQLite 独立回读。剩余额度充足时同样不会再次调用。回复提取或完成检查失败时保留 100 token，用量提取失败时保留轮次、空的调用用量和待核对状态，不伪造计量事件。

## R1–R4 复现与修复

复现版本的产品摘要为 `67e4c506850c3a3d1f996d8630c3f6f097df75044c5d96ec331ff921e4dc25ba`。先在未修改产品代码时运行增强后的 rv-3、rv-4 以及下列定向测试。两份 CLI 记录均在业务断言处退出 1。pytest 为 8 failed、1 passed，另一实例仍持有认领的原有对照通过。

```bash
UV_NO_SYNC=1 uv run pytest --no-testmon -q tests/test_workflow_goal_recovery.py tests/test_workflow_cli_recovery.py -k 'released_writer or committed_receipt or failed_goal_turn'
```

| 拒绝项 | 修复前的直接观察 | 修复后如何核对 |
| --- | --- | --- |
| R1 · 查询期间取消 | `pre-r1-r4/r1-before.txt` 的 `during_query` 中，第二次查询阻塞时取消退出 0，运行已经 cancelled。放行后写入进程数从 1 变 2，账本从 0 变 1 | `rv-4-unknown-and-takeover.txt` 中操作 `68d0cf3b-ee97-4235-ba71-8a5fbe4969d5:write` 的两次回执均为 missing。放行后写入程序仍仅为首次启动的 1 次，落账、后继均为 0，最终快照与取消成功后的回读完全一致 |
| R2 · 无主时旧执行者提交 | `pre-r1-r4/r234-before.txt` 中 released、released_again 都未抛出认领错误 | `r1-r4-focused.txt` 的三组所有权用例均拒绝旧提交。独立连接逐项核对运行、执行记录和真实 attempt 保持原样，未创建后继。另验证同一实例重新认领后旧版本也不能授权写入 |
| R3 · 已提交操作的基线 | `pre-r1-r4/r3-before.txt` 中 report.md 的原基线为不存在，恢复后却为已存在，摘要与现文件相同。检查得到 incomplete，验收未触发 | `rv-3-concurrent-recovery.txt` 的 `after_write` 中，操作 `bb0b7b61-76b5-40b0-8ef4-e1fd7780d9ad:write` 持久意图、输出、确认检查点的完整基线相等，保留 `2026-12-23T06:08:37.833958+00:00` 及文件不存在的原始记录。下游判定 complete，accept 只运行一次 |
| R4 · 非零退出与 retry_budget | `pre-r1-r4/r234-before.txt` 中节点和运行各限一轮、运行限 100 token 及缺测四例均实际调用两次。允许重试时调用两次却仅计一轮 | `r1-r4-focused.txt` 逐例覆盖退出 17 后的轮次限制、token 限制、缺测待核对及合法重试。合法重试在新进程恢复后累计 2 轮、200 token，第一条失败尝试与截止时间不变。按轮计量的续传被拒也不会在同一轮隐式再起进程 |

启动保护与取消使用同一 SQLite 写事务边界。查询结束后复核令牌、版本、运行与激活状态及接管标记，持锁至子进程创建。取消已在查询期间提交时，旧执行者不会撤销原身份或启动补写。已经启动的外部命令不承诺可撤销。释放后的空令牌不再等价于从未认领。重排失败父子节点时，为未持有的运行另取认领并在事务结束时归还。

真实进程默认会把非零退出转成异常。Goal 单次调用要求保留解析后的完整返回值，由原有预算逻辑统一判定。等待、终止和待核对事务都保存本轮检查点与尝试身份。缺少可信计量且声明了 token 限制时停止待核对。非 Goal 的默认调用与会话回退策略不变。

## 正例与负控

下表文件均在当前证据目录，负控为同编号的 `rv-<n>-negative-control.txt`。采集器要求正例退出 0 且出现对应成功标记，负控退出 1 且最后一行包含指定断言的全部原因。超时、启动异常、错误断言均不计入预期失败。

| 正例文件 | 真实入口观察 | 负控观察 |
| --- | --- | --- |
| `rv-1-review.txt` | 交付和用量见上方人审导航 | 两轮无产出，no_progress 停止，文件不存在。另撤掉查询权限并断开回执，确认零重放、零后继 |
| `rv-2-budget-limits.txt` | no_progress、max_turns、tokens、seconds 分别为 2/1/1/1 次调用，均保留缺口。串联 Goal 各 100 token、各一轮，两份文件均存在。`nonzero` 两例分别限制节点、运行各 1 轮，均记录退出 17、一次实际调用、1 轮、100 token 和 max_turns | 空转阈值 3 允许第三轮。运行总额 100 时第二项因 tokens 停止，0 轮、0 token、无第二份文件 |
| `rv-3-concurrent-recovery.txt` | 写后中断，两次重叠恢复退出 0/5，写入、确认和后继各一次。再次恢复无新尝试。写前中断时两次 missing 后只补写一次。旧进程存活时零落账、零后继。查询期间落账的轨迹为 missing → missing → committed，最终仅原 PID 写入一次 | 无查询能力和旧进程组仍存活两例均待核对，两项失败原因同次出现 |
| `rv-4-unknown-and-takeover.txt` | 查询被拒保留 needs_reconciliation，取消后 manual_takeover 为真，再恢复没有新增查询、写入和后继。并发取消见 R1 | 省略取消，明确 missing 且静止后实际补写成功，不能满足 cancelled |
| `rv-5-usage-restart.txt` | 两次累计 100 只计 100，等待边界退出后恢复至 140。原期限与前两条尝试不变，新增一轮 | 去掉会话标识后两份增量累计 200 |
| `rv-6-plan-contract.txt` | Issue 附件链接被解析为第 6 个槽位，校验当前工作树的计划、契约、归档目标与 CLI schema | 临时副本分别篡改“重启不刷新额度”和归档路径，两处均被拒绝 |

## 自动验证记录

本次修复的日志在本地 `identity-failure/`，固定参数修复日志在 `literal-fix/`，合入主线时的记录在 `merged-cca0c32f/`。测试范围有重叠，数量不累加。

| 检查 | 结果 | 记录 |
| --- | --- | --- |
| 真实入口与附件契约 | 每项先跑负控再跑正例，12 份输出与命令、断言和源码摘要一致。按原 Issue 正文核对六项，`kc evidence check` 复跑 6/6 通过 | `identity-rv.log`、`identity-audit.json`、`identity-evidence.json` |
| 工作流、CLI、进程、并发、Agent 调用与随包技能 | 8 个测试文件，禁用 testmon，268 通过 | `identity-targeted.log` |
| 身份异常修复后的 `just test` | 291 个关联测试文件，5,845 通过，2 跳过 | `identity-just.log` |
| 固定参数修复时的 `just test` | 291 个关联测试文件，5,844 通过，2 跳过 | `literal-just-test.log` |
| 文档与代码检查 | 严格 MkDocs 构建、Ruff 和格式检查通过 | `identity-docs.log`、提交钩子 |
| 合入主线时的验证 | 守卫测试 417 通过，1 跳过，2 未选中。`just ci-local`、全文件预提交检查通过。全文件检查单独跳过测试标记，提交时按实际暂存树核验 | `merged-guards.log`、`ci-local.log`、`full-hooks.log`、`merge-commit.log` |

合入主线前，晚写进程用例 `test_late_writer_alive_blocks_replay_until_group_settles[True]` 曾在恢复时返回 1，账本只有一条记录。未改代码重跑两种参数都通过，合入主线后的专项测试也通过。详见 `merged-cca0c32f/` 下的 `first-test.log`、`late.log`、`retry.log`。

修复固定命令后的一次 `kc evidence check` 在相似场景停在待核对。两次查询都返回 missing，旧进程写入一次，未启动后继。补录查询等待时间及最终检查点后，独立重复三次均成功补记，随后重新采集第 3、4 组并全量复跑六项通过。未改变断言、等待时限或产品处理方式。两次间歇性失败的原因未能确定，不能推断它们有相同根因。详见 `literal-fix/late-evidence-failure.json` 和 `literal-fix/timing-probe.jsonl`。

## Checks 与验证边界

RECOVERY-001、003、WORKFLOW-001 · 执行侧复验通过 | #702 R4，Codex，按风险选条 | 复现已返回调用重复派发。修复后超限定义零调用，检查异常只落账一次且停止待核对 | `r4-post-before.txt`、`r4-post-after.txt`、`r4-post-focused.txt` | 未做无检查对照，未单计成本。沿用已有检查，未跨仓操作。

| 检查 | 执行侧观察与证据 |
| --- | --- |
| RECOVERY-001、WORKFLOW-001 | rv-1、rv-2、rv-5 及 R4。用量和轮次取自实际进程，错误重试受同一组预算限制 |
| RECOVERY-002、003、004 | rv-3、rv-4 及 R1–R3。对照操作 ID、账本、授权、原始基线和后继，区分确认补记、静止后补写和未知待核对 |
| HANDOFF-002 | 取消期间与取消后均无新增写入。首次释放、换人、再次释放三例均拒绝旧完成事务 |
| RECOVERY-009 | 仅核对本地协议的同会话高水位和等待后恢复，以及续传失败时的真实调用边界 |

效果记录（#702，Codex，按风险选条）沿用上述检查。外部复核提出的四项均先复现再复测，未做无检查对照，未另计成本。复用现有检查，未新增常驻门禁。本轮补充 RECOVERY-003 的晚写对照，核对原执行者停止后重新查询回执的行为。

验证限本机 macOS、SQLite、POSIX 进程组和本地可查询端点。未验证跨主机互斥、实际供应商计费或 Windows 进程组。无前端变化。工作流指南、导航和随包参考已覆盖相应行为。独立复核与人工验收分别记录。
