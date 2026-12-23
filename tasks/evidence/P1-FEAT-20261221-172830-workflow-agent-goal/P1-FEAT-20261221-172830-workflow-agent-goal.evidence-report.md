# #703 · Goal 限轮与驱动选择

## 2026-12-23 · 集成复验

实现提交 `64f57e19`，合入主线 `24683c2f` 后重新执行。使用工作树内 kc、临时 Git 仓库和独立数据库，按验证计划从新进程读取状态。本机原始记录在 `checks/merge-64f57e19/`。下列九组断言均通过，预期拒绝和预算停止按实际调用次数、原因及后继执行情况判定。

| 样本 | 运行 ID | 独立观察 |
| --- | --- | --- |
| `rv1_managed_live` | `42f6c678-1c78-47e7-96ba-bbfe159f8947` | dsh 同会话两轮交付，后继一次 |
| `rv1_managed_cancel` | `4e3b486b-fd25-4e78-b784-98306eb68dfb` | 取消后回读 cancelled，仅调用一次，无交付和后继 |
| `auto` | `17541ef5-187b-4841-9244-0a9c3d68853c` | 自动 · succeeded，调用 2，后继 1，managed 同会话续传，随机码匹配，计量 154541 tokens |
| `default` | `122973f4-9d2e-4ef2-b427-e7b4851dcc55` | 省略策略 · succeeded，调用 2，后继 1，managed 同会话续传，随机码匹配，计量 154278 tokens |
| `rv3_unknown_capability` | `084bce1e-283e-4c6a-8c75-91e42c2df174` | Kimi 托管能力未验证，调用零次 |
| `rv4_single_call_default` | `58fd826b-05e5-482a-ac17-36d06be0921f` | 未配置 Goal，调用一次，无续传，无 Goal 输出 |
| `one` | `40168a1f-33f5-44e7-afc4-221464611ec9` | 一轮上限 · failed，调用 1，后继 0，停止原因 ['max_turns']，计量 50731 tokens |
| `tokens` | `bf044f22-a710-4ec3-9f3d-fc23f61af797` | 100 tokens · failed，调用 1，后继 0，停止原因 ['tokens']，计量 50246 tokens |
| `native` | `62653038-1658-4d35-bafb-206660d1933a` | 显式原生 · failed，调用 0，后继 0，原生无法保证限轮 |

- rv-5 补验 `one-completion.log`（运行 `c59e8136-3d82-45ac-955e-cd75418c5599`）。新进程回读 `outputs.completion.verdict=incomplete`，检查项 `expected-output-1` 指向 `file:reports/weekly.md`，检查和 gaps 均为 `current=缺失，size=0`。磁盘确认文件不存在，调用一次，因 max_turns 停止，后继零次。
- FR-1 由 default、rv4 与 `test_goal_strategy_defaults_and_rejects_unknown_values` 覆盖。
- FR-2 由 auto、native、rv3 及配置档、模板和权限变更回归覆盖。Codex 0.179.0 的选择记录保留了原生无法强制 max_turns 的原因。
- FR-3 由 one、tokens 与 `test_managed_continuation_sends_only_gaps_and_rechecks_identity` 覆盖。首轮逐项断言目标、验收文件、允许动作、剩余轮数及令牌，续轮核对同一会话与缺件。令牌在调用结束后计量，单次调用可能超过预算。
- FR-4 由 dsh 0.2.2-rc.5 实际交付和取消对照覆盖，结合会话身份、累计用量与拒绝续传回归。
- `just test` 通过 719 项，恢复专项 8 项通过，`just lint --reuse` 和 `uv run mkdocs build --strict` 通过。各组有重叠。

## 2026-12-23 · 按预算选择，执行侧复验

工作树基线为 `53a34ed7`，未提交。源代码和测试差异的 SHA-256 为 `664c10805590c5e3dbee42d06af306522552571afd68d6eb2d1bd9aa2e383d6e`（`git diff --binary HEAD -- src tests`）。实际运行使用该工作树的 kc，隔离 Git 仓库与 SQLite，真实 Codex 0.179.0 和 dsh 0.2.2-rc.5。下表来自 CLI 运行后新进程回读及调用账本。凡预期停止的样本，工作流本身返回 failed，验证脚本核对停止原因与次数后通过。

| 本地日志名 | 运行 ID | 工作流 | 调用 | 后继 | 记录的 tokens |
| --- | --- | --- | ---: | ---: | ---: |
| `auto-recheck` | `b47980cc-09f0-43ea-b0a1-8d86151a4376` | succeeded | 2 | 1 | 153993 |
| `default-recheck` | `3798b3d5-a79d-4560-8748-273c2911df0a` | succeeded | 2 | 1 | 154157 |
| `one` | `701210a5-a2a1-45e7-bb0b-673959006adf` | failed | 1 | 0 | 50885 |
| `tokens` | `fe5080fe-ef30-4692-85a8-7992fc4ea3cd` | failed | 1 | 0 | 67244 |
| `native` | `6a912ca3-c78f-4b7c-8989-ca63cb0cb720` | failed | 0 | 0 | — |

- rv-2：auto 与省略策略均选择 managed，原会话续传一次，周报含随机码，后继计数文件为 1。首测发现第二轮丢失首次选择说明。加入检查点保存后两种配置都保留了原生不能强制限轮的原因。早期失败见 auto.log 与 default.log。
- rv-5：one 在运行上限一轮、节点上限四轮时因 max_turns 停止。tokens 在运行预算 100 时因 tokens 停止，不启动第二轮。令牌为事后计量，单次可超额。显式 native 返回无法强制限轮，启动零次。历史原生反例仍成立，本次修复改变准入条件，未宣称上游协议已改变。
- rv-1：dsh 运行 `0bec4cb1-19b3-4644-b86a-e1611407a7f1` 同会话两轮交付，后继一次。取消运行 `08762cd2-0cfc-4b3a-9452-b45456b32354` 只调用一次，回读 cancelled，无周报、无后继。
- rv-3：Kimi 运行 `fd639312-b92f-484b-8fbb-caf697c9f457` 缺已验证的托管能力，实际调用零次。
- rv-4：dsh 运行 `0f489f81-a1fd-4876-83ec-acf7ce9b9c83` 未配置 Goal，单次调用，无续传或 Goal 输出。
- 证据目录为本工作树的 `checks/hard-limits/`。本轮未取得独立 verifier PASS。原报告保留，旧版原生优先、rv-2 和 rv-5 的判据仅供追溯。

### 本轮自动检查

- `just test` 的本地增量档通过 1,290 项，未选中 1,743 项。另以 `pytest --no-testmon` 运行 Goal、恢复、完成条件、CLI 接续和 Agent 调用五个测试文件，144 项通过。两组有重叠，不合计。
- `just lint --reuse` 在证据编辑结束后复跑，五项全部通过。`uv run mkdocs build --strict` 通过。PRD Machine Contract v6 检查显示六条完整变更记录。
- WORKFLOW-001 · PASS。真实 CLI 从一轮调整到两轮，调用从一次变为同会话两次，后继从零变为一次。停止原因、配置选择说明和新进程回读一致。对照用例中每次重新生成随机内容，不比较模型耗时或用量增益。

## 历史记录 · 调整策略之前


> **2026-12-23 · F-01 仍阻塞，Codex 0.179.0 缺少原生续轮前的硬限制。** 历史组合限制下已记录第二个 `turn/started`。本次只复验 F-01，两次真实样本各一轮，20 项定向回归通过。没有改动生产代码、原生优先策略、验收断言或独立 REJECT。前轮的 87 项仅作历史记录。

## 人审导航 / Human Review Navigation

从仓库根目录查看。依次查看 PRD §9.1、取消、运行预算反例和本机协议摘录。

```bash
E=tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal
F="$E/checks/refresh-d1ae5842"
cat "$E/rv-1-review.txt"
cat "$E/rv-1-cancellation.txt"
cat "$F/budget.txt"
cat "$F/f01-protocol-01790/protocol.json"
```

本报告中 `$F` 指本轮目录。复现命令见同名 verification-plan 和 `evidence.json`。所有真实运行均显式开启 `KC_GOAL_LIVE=1`。使用本工作树的 kc、临时无远端 Git 仓库、独立 TOML 与 SQLite，按样本执行 `kc workflow apply --create`、`validate`、`run --json`。从响应提取 run_id 交给新进程 `run-show --json`，另查只读调用账本和磁盘。未预写运行状态或替换工具回执。

## 第二次复核的三项发现

### F-01 · FR-3 的原生轮次限制仍有反例

- **组合限制**。见 `$F/budget.txt`，运行 `fe5f8d26-59ff-411f-9a41-ed324a9d93c3`。节点允许 4 轮、90,000 tokens、90 秒。运行限 1 轮、30,000 tokens、60 秒。原生子进程请求和提示词都收到 1 轮、30,000 tokens，绝对期限为创建时间加 60 秒，超时参数 59 秒。
- **新进程回读**。写节点一次尝试，线程 `01a2a122-cc23-72e0-89a8-85d65bacb5e9`。首轮 completed，第二轮 `01a2a122-fb1f-7f01-89d1-b74fde0da478` 为 started，`turn_count=2`。线程累计 35,616，原生 Goal 计量 17,954。停止原因 budgetLimited，另记 tokens、max_turns。节点 needs_human，运行 failed，未纠正，无周报、无托管调用、无后继。**失败依据是额外的轮次开始记录**。单轮允许超额。不能从 started 推断第二轮完成、写入或额外计费。
- **只限制轮数**。见 `$F/turn_only.txt`，运行 `c5dc934f-c153-4582-a44d-74756545f4b9`。运行只设 max_turns=1，节点仍为 90,000 tokens。观察到 1 个 completed，线程累计 35,584，turn_limit，零后继。
- **原组合限制复跑**。见 `$F/budget-repeat.txt`，新样本 `316a5428-ca33-401b-8a2b-aa709dade11b`。同一配置和首轮要求，只观察到 1 个 completed，线程累计 35,579，budgetLimited，零后继。两次组合实测结果不一致，保留首次失败。当前无法保证不出现额外开始事件。

#### F-01 专项核验 · Codex CLI 0.179.0

本节的 `$P` 指 `$F/f01-protocol-01790`。以下结论限定于当前版本、同一线程、由原生 Goal 自行排入下一轮的模式。

1. **客户端能发送什么。** 在临时 HOME 和 CODEX_HOME 下运行 `codex app-server generate-json-schema --experimental --out "$OUT"`。本机生成的 `ThreadGoalSetParams` 只有 `threadId`、`objective`、`origin`、`status`、`tokenBudget`。线程与轮次启动、设置接口未暴露轮数预算，服务端请求中也没有逐轮批准。上游 [GoalsToml](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/config.schema.json) 只提供目标 token 额度。原日志的 `native_request.turns=1` 是 kc 给独立 Python 驱动的请求，轮数写入提示词，App Server 只接收结构化 token 额度。完整方法列表、字段摘录、搜索结果和校验值见 `$P/protocol.json`。
2. **服务端何时续轮。** [任务结束路径](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/core/src/tasks/mod.rs#L1172-L1187) 发出完成事件，清理当前轮后触发空闲回调。[on_thread_idle](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/ext/goal/src/extension.rs#L186-L210) 调用 [continue_if_idle](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/ext/goal/src/runtime.rs#L443-L504)，后者持有目标状态许可，从读取 active 一直覆盖到提交下一轮。[外部暂停](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/ext/goal/src/api.rs#L180-L193) 需要同一许可。服务端先取得许可时，不必等 kc 处理完成通知，就可以开始下一轮。历史反例线程累计 35,616，Goal 用量 17,954，二者对 30,000 的判断可以不同。
3. **客户端的边界。** `CodexGoalSession._execute` 在轮末查询目标，`_stop` 尝试暂停并中断。省略查询仍无法抢在服务端提交之前，且可能覆盖迟到的完成状态。`turn/interrupt` 需要已有的 turnId。提前在最后一轮 started 时暂停也要经过异步 RPC，且 [暂停处理](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/ext/goal/src/runtime.rs#L255-L260) 会[解除当前轮与活跃目标的计量关联](https://github.com/openai/codex/blob/rust-v0.179.0/codex-rs/ext/goal/src/accounting.rs#L389-L401)。`deferGoalContinuation` 仅适用于 fork 新线程的初次续轮，显式回合之后自动续轮恢复。都不能在原契约下提供硬上限。
4. **可复现的事件顺序。** 在 `notify` 中，非停止阶段收到超限的 started 会先抛出 turn_limit。历史结果保留 budgetLimited 且第二轮为 started，与停止过程中才处理该通知一致。新增 `test_native_over_limit_start_is_recorded_and_interrupted` 通过原 Replay 在暂停应答之前送达第二个 started。验证保留两条事实、线程用量和停止原因，并对第二轮请求中断，不补件。回放只证明这种顺序能产生该结果，原日志没有完整 RPC 时序，不能据此推断中断已生效或精确的服务端启动时刻。

按原计划的 `review_boundaries.py` 两条命令各执行一次，使用未改动的隔离脚本。新进程回读均为一次写节点尝试、native、一个 completed、needs_human、运行 failed，无托管调用、纠正、周报或后继。两个脚本退出码均为 0，仅代表这两次观察符合单轮断言。

| 样本与新 run_id | 线程累计 / Goal 用量 | 停止原因 | 原始输出 |
| --- | --- | --- | --- |
| 组合限制 `ba93e30f-cb32-44e8-b7d7-0e44de01b165` | 36,684 / 18,494 | budgetLimited，tokens、max_turns | `$P/budget.txt` |
| 只限制轮次 `dfba6a5f-b424-42b2-afe4-e9a893aca338` | 35,597 / 17,953 | turn_limit，max_turns | `$P/turn_only.txt` |

**解除阻塞的最小条件**。上游在原生 Goal 读取状态并提交续轮的同一临界区扣减剩余轮数，或提供默认等待客户端确认的续轮接口。kc 届时传入实际余量，包含纠正消耗，保留原生优先和完整事件。复验须覆盖一轮边界、允许两轮的正常交付及末轮完成，任何额外 started 仍判失败。当前不降级托管、不另开线程、不改预算或断言。

**专项版本与门禁**。生产差异仍为 `d1ae5842…`。只给测试增加了暂停应答前的回放，最终 src tests 差异摘要为 `b60c1701d71541791759503c4665c8c38f16e00055680304e96692e400ebbeaa`。完整摘要、三个旧日志、脚本及受保护文件校验见 `$P/identity.txt` 和 `$P/original.sha256`。最终命令与逐项结果见 `$P/final-regression.txt`，20 passed、41 deselected，仓库固定 Ruff 0.7.4 检查与格式通过。额外尝试的 Ruff 0.17.8 在接手前已有的 re.I、re.M 与 timezone.utc 上报 3 项，见 `$P/lint.txt`、`$P/lint-baseline.txt`。未做无关改写或全仓扫描。

### F-02 · FR-2 的有效模板核验

在隔离配置中指定 Codex 预设 selected、model=test-model、reasoning_effort=high 和显式 managed。分别只替换一个实际生效的模板。两例的节点尝试均为 1，调用账本为空，无原生请求、文件及后继，运行和节点均失败。错误都包含 managed=unsupported 及对应字段。

| 模板 | 真实 run_id | 直接记录 |
| --- | --- | --- |
| model_args | `2198235b-6188-44d9-82b9-05876f57f79f` | `$F/model_args.txt` |
| reasoning_effort_args | `085932a9-e5fe-49dc-98a8-c860496b9427` | `$F/reasoning_effort_args.txt` |

等待后的模板漂移由 `test_managed_rejects_changed_model_template_after_waiting[False/True]` 在进程端口验证。准备后改模板时首轮仍按已核验模板执行，等待后重新准备会拒绝续传，调用次数不增加。见 `$F/focused.txt`。未将其计作真实服务重载配置的验证。

### F-03 · FR-3 的人工停止

真实 dsh 运行 `141b506e-01e7-437e-aa03-e242e200ea53` 的首轮回复含完整独立行 `KC_RESULT: needs_human`。仅消耗 14,278 / 90,000 tokens，文件仍缺失，completion=incomplete，stop_reasons 为空。节点 needs_human，stop_reason=agent_stopped，运行 failed。一次调用，零续传，无周报、无后继。见 `$F/human.txt`。第二轮遇到 needs_human 或 failed 的两种停止由 `test_managed_stop_signal_prevents_resume_and_successor` 覆盖，进程端口替身配合真实 SQLite，不计入 live 样本。

## PRD 指定入口与负控

### rv-1 · 新采集，FR-1、FR-3、FR-4

- 无 Goal 对照 `59e7a172-66ad-4cba-830d-1da8f767cd20` 与正例使用相同随机输入。一次调用，无续传身份、Goal 输出或周报，普通成功语义保留。见 `rv-1-negative-control.txt`。
- dsh 0.2.2-rc.5 的 `c8eb2d8d-ed26-4590-a93b-355ff93ca3d2` 只激活一次。两次尝试都选择 managed，第二次的 resumed_session_id 与 `session-8591db71-42f6-4acb-8b57-884cb1697156` 相同。周报包含随机值，下游计数 1。首轮描述目标、动作、文件及 4 轮预算。续传仅给缺件信息、剩余 3 轮和同一期限，未重复目标或随机值。见 `rv-1-review.txt`。
- 旁路对 token 字段脱敏。只读观察器 `scripts/observe/sitecustomize.py` 在协议路由读取 dsh 输入的预算整数。91,054 − 62,110 = 28,944，90,000 − 28,944 = 61,056，和续传输入一致。末轮超过节点额度，未出现第三次调用。
- 取消样本 `1e796703-ab68-4e48-8b90-9f011a8997c1` 在调用启动后取消，独立回读 cancelled，旧写回被拒。一调用，零后继，无周报。见 `rv-1-cancellation.txt`。原始输出见 `$F/rv1_managed_live.txt` 和 `$F/rv1_managed_cancel.txt`。

### rv-2 · 新采集，FR-2、FR-3

Codex 0.179.0 显式 managed 对照 `e578792f-e4d8-4390-a731-31d6834885a1` 同会话两次调用并交付，累计 173,486。auto 样本 `5bb860fe-2d28-4f03-8d7c-1db343944608` 两种能力均 verified，节点配置来自 node_parameter，preset 为空，尝试与最终选择理由一致。一次尝试，原生同线程两轮 completed，托管调用为零，随机值匹配，下游计数 1。线程累计 183,214，原生 Goal 计量 22,129，两个口径不相加。见 `rv-2-native-preference.txt` 和 `$F/rv2.txt`。

标准 run 配置快照记录 danger-full-access、never、exec 和 exec resume。原生适配器 thread/start 使用 workspace-write 与 never，由生产代码与协议回放核对。原生只读观察器只记录发往独立 Python 驱动的预算、期限和超时，未捕获 App Server 的全部 RPC。纠正只发缺口和余额由 `test_one_correction_for_stale_outputs_preserves_budget` 及 `test_native_cumulative_usage_limits_correction` 回放核对。

### rv-3、rv-4 · 沿用记录及本轮交叉验证

- 前序执行者在修复树记录的 `rv-3-unknown-capability.txt` 中，Kimi 运行 `f3ee14b5-a69f-4161-a6a5-48072a507293` 因 managed=unknown 在调用前失败。前序 `rv-4-default-strategy.txt` 中，省略 strategy 的 dsh 被拒绝 native，权限漂移被拒绝 managed，均零调用。非法值 automatic 的 apply 退出 2，随后 show 退出 3。对应 `checks/current-rv3_unknown_capability.txt` 和 `checks/current-rv4_default_strategy.txt`。
- rv-4 的单次默认值由本轮 rv-1 无 Goal 对照再次观察。早期 `rv-4-single-call-default.txt`、`rv-4-legacy-first-turn.txt` 和 rv-3、rv-4 的专用负控仅作历史对照。旧 Codex 定义未写 strategy 时首轮 native 交付的运行是 `e2539870-de33-47b4-b441-4844cf992bde`。本轮没有重跑该历史样本。

### rv-5 · 新采集，FR-3

| 输入与故障时机 | 新进程和磁盘观察 | 判定与证据 |
| --- | --- | --- |
| 普通交付对照，仅要求周报 | `bbefe58e-8b9d-4353-90b7-0154a4547c6e` 两轮完成，周报保留随机码，无缺件，后继一次 | 缺件失败断言按预期变红，脚本退出 1。见 `rv-5-negative-control.txt`、`$F/rv5-1.txt` |
| 原 90,000 tokens、90 秒 | `5d5b3e92-03e6-4baa-a45d-57dd3c91e202` 两轮完成，线程累计 176,230，Goal 计量 24,892。旧文件未变，missing_outputs、零后继，corrected=false | 额度已尽，未验证纠正，脚本失败。见 `$F/rv5-0.txt` |
| 300,000 tokens、150 秒，要求改写旧文件，50 毫秒后恢复 | `7b52b2c4-90e0-44a7-ac43-2b4b8f6c38c5` 恢复 5 次，助手检测到恢复，原生状态 active，线程累计 353,589，budgetLimited、零后继 | 未进入完成后纠正，脚本失败。见 `$F/rv5-correction.txt` |
| 保持上一组输入条件，仅将恢复延迟改为 2 秒 | `81c2198a-38ec-49c3-ac15-53c7d41c66ee` 一次激活、一次尝试，同线程 3 个 completed，corrected=true，末次自报 success。外部恢复 2 次，周报保留随机码，只有 reports/preexisting.md 与基线相同 | **实际纠正一次后仍缺件**，missing_outputs，写节点和运行均 failed，托管调用与后继均为零。见 `rv-5-native-missing-outputs.txt`、`$F/rv5-delayed.txt` |

故障线程只在普通样本文件变化后恢复旧内容，不改状态或回执。加大样本额度是为留出纠正余量，延迟恢复是为允许助手先读回写入的内容。仍限制三轮，仍要求 corrected=true 和实际缺件。此结果仅证明给定样本，不能证明默认额度必然允许纠正。前序执行者另有未纠正样本 `13832273-16d0-4172-a04f-f3c03cf701d1`，见 `checks/current-rv5_native_missing_outputs.txt`，未计入本轮。

## 专项核验前的版本、回归与证据留存

- 分支 `kc/zatazhang/keda/issue-703`，WIP HEAD `53a34ed7f3d9320dba838a7a3a6f2114d2bb0d70`，第二父提交 `93a9710c94444c9122296e67d373cc0227316898`，HEAD:src 为 `c8a16981ea33f8ba8e8e2b74a416598ddee34a82`。运行的是含未暂存修复的工作树。下列 SHA-256 以仓库根目录执行 `git diff --binary HEAD -- <路径>` 的输出计算。

| 路径 | SHA-256 |
| --- | --- |
| src | `d1ae58425f2aa54ccf9885de22969920505c6cbc4d8b31f5a3373f70ab156891` |
| src tests | `d24506ad2670bf6615de754ab5702fcac9390aea13656c4151b64dba8e69be0c` |
| src tests docs | `20fdbcc7091e440c6a9d9c755a83120134c51cb0e37b26fe9aa1433533a325a1` |

- `$F/tree.txt` 保存起始读数，`$F/source.sha256` 含完整路径和本次涉及的预算实现。`$F/protected.sha256` 对应 PRD、verifier-report 和人审清单。旧的 `checks/source.sha256` 只对应 52cfa2cd，勿用来验当前修复。
- `$F/targeted.txt` 记录本轮两组 pytest --no-testmon，60 passed 加 27 passed，共 **87 项**，另 39 deselected。`$F/focused.txt` 单列 16 个重叠用例，含上游已有用量、纠正余额、等待前后模板、停止标记与续传拒绝。不与 87 相加。前序 `703-targeted.log` 的红绿变化摘录见 `$F/predecessor-regression-extract.txt`，与外部第二次 REJECT 原件的摘要见 `$F/predecessor-logs.sha256`。
- 本轮检查修改的证据脚本、未开启 live 的拒绝路径和文件差异。共享 make_scene 在创建样本前要求 KC_GOAL_LIVE=1，覆盖 rv-3 的真实负控及 rv-4、rv-5。见 `$F/ruff.txt` 和 `$F/opt-in.txt`。未再运行全仓扫描、全量测试或 lint --reuse。
- **前序记录**。`checks/reuse-confirm.txt` 和 `checks/concurrent-confirm.txt` 首尾摘要与当前 src tests 一致，分别显示复用检查各项通过、256 passed。`checks/current-docs.txt` 有构建完成记录。这些是前序材料，本轮未独立重跑。早期 246、39、6,693 等数字不作为本轮结论。
- **历史分层**。`prior-5300/`、`checks/observed-52cfa2cd/` 保留早期原始观察与脚本。`$F/before/` 保存本次接手时的报告、计划、manifest、各 rv 文件和边界脚本中间版本。前序孤立进程结束后的 rv-2 另存 `$F/before/rv2-inflight.txt`。前序 rv-1、rv-2 成功记录及 rv-5 失败记录仍在 `checks/current-*.txt`。旧结论和未命中场景均未充当本轮通过证据。

## Checks 与后续复核

| 检查 | 本轮结论与证据 | 缺口 |
| --- | --- | --- |
| WORKFLOW-001 | 相同输入开关 Goal、显式 managed 与 auto 的选择和后继均符合实际配置，见 rv-1、rv-2 | 运行上限另见 F-01 |
| RECOVERY-009 | dsh 真实续传同会话，拒绝与等待后漂移在进程端口阻止新调用，见 rv-1、focused.txt | 未实测跨进程热改模板 |
| RECOVERY-001 | **FAIL**，组合限制下出现第二次 started，复跑未重现，见 budget.txt、budget-repeat.txt 和 turn_only.txt | 本次两组均一轮，仍缺服务端续轮前硬限制，见 F-01 专项核验 |

效果记录（检查 ID | 项目 | 模型 | 选条 | 发现 | 无检查对照 | 证据 | 额外成本）

RECOVERY-001 | keda #703 | Codex | 选中 | 真实服务在 1 轮限制下仍出现额外 started | 未测 | 组合限制两次及单独轮数限制一次 | 未测

复用已有检查，本轮没有新增共享条目或跨仓库同步。独立复核与人审均未代签。F-01 专项复验沿用 RECOVERY-001，反例保留。上游支持硬限制后再按原验收口径复验。
