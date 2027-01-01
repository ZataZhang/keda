# Verification Plan

## Scope and baseline

- PRD: `tasks/pending/P2-FEAT-20261228-032712-coordinated-merge.md`
- Worktree baseline: `f6a2e37aa9032969b2ada170ec7cfa408aded79d`
- Dependency gate: PR #877 and PR #869 both merged to `main`; the worktree baseline includes merge commit `87d6dce349bdc6bbc106bb810efdc2fb42a6e005` and dependency commit `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`.

## Required realistic validations

- rv-1: real coordinated-merge CLI across three isolated GitHub-protocol fixtures; negative control changes the third member's head and authorization after approval; expected failure is zero merges and an exact drift/authorization blocker.
- rv-2: real CLI sequential execution with second-step failure and remote-success/response-loss; a fresh process must reconcile the first two steps and never invoke step three until explicit resume.
- rv-3: race the real daemon CLI and a second coordinator against a reserved member, then cancel; confirm one writer, preserved merged history, and continued processing of an unrelated ordinary task.

## 2026-12-31 continuation（历史记录）

`53e71672` has `87d6dce349bdc6bbc106bb810efdc2fb42a6e005` as its first parent; the published PRD was brought onto that post-dependency baseline. GitHub read-only queries confirmed both dependency PRs are merged into `main`. The interpretation and decision checkboxes remain user-owned.

The current implementation exposes a read-only plan and local unexecuted draft save/status/cancel, with an optional read-only refresh. A development smoke test invokes the actual worktree CLI against three local bare Git remotes and a state-driven `gh` protocol fixture; it checks missing/restored repository role, changed candidate head, remote refs, trusted comments, host pinning and request methods. It also reads and cancels a saved draft from new CLI processes and compares the preserved snapshot against a changed candidate and revoked role. Authorized cross-repository merge/acceptance observations use a fixed, version-pinned read-only query; release/deployment probes and final Stack source remain unknown without invoking the final-source fetch path. A real reference hook serves as a negative control. A separate bare-ref update is displayed as a remotely observed merge with unverified attribution. This is not the rv-1 acceptance: it does not approve or execute a plan. Scripts and raw output remain local under the worktree. The rv-1/rv-2/rv-3 scenarios above and independent verification remain required.

The executing environment initially imported a different maintenance checkout through `PYTHONPATH`; use `PYTHONPATH=src` from the worktree for CLI and test commands, and confirm the imported module path before relying on results.

## Recovery check（历史记录）

2026-12-31 再次只读核对：[PR #877](https://github.com/ZataZhang/keda/pull/877) 与 [PR #869](https://github.com/ZataZhang/keda/pull/869) 的公开页面均显示已合入 `main`。本地 `refs/remotes/zata/main` 为 `5c902c7f07225b8dc62eacd85ec23da5497c8ed2`；`git merge-base --is-ancestor` 对两个交付提交 `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`、`87d6dce349bdc6bbc106bb810efdc2fb42a6e005` 分别检查当前 HEAD 和该远端跟踪引用，四次退出码均为 0。`git show -s --format='%H%n%P%n%s' 53e71672` 显示第一父提交为 `87d6dce349bdc6bbc106bb810efdc2fb42a6e005`；`git diff --stat 87d6dce3 53e71672` 仅包含任务 PRD。以上证明开工基线和顺序，不证明本 Issue 的功能或验收。

The reported `just ci-local` failure was reproduced at 1004 non-empty lines in `github_pr_ops.py` and fixed by moving coordinated metadata reading to its own adapter. The same gate now passes. The current CLI additionally reports confirmed intra-plan hard dependencies, ordering conflicts and cycles; the local isolated smoke first injects a cycle and then removes it while checking real Git refs remain unchanged. This remains only preview development evidence, not rv-1.

The evidence manifest intentionally has no passed `items`: rv-1 still requires approval and an attempted execution; rv-2 requires execution and restart reconciliation; rv-3 requires a competing daemon, reservation and cancellation. `kc evidence check` currently fails on the incomplete manifest. After implementing these product behaviors, replace the pending notes with separately captured, reproducible rv-1/2/3 evidence and negative controls; the runner must perform its independent final verification.


## 2026-12-31 协调端客户端接续（上次候选）

真实入口和三项命令以本目录 `evidence.json` 为准。样例在临时主目录运行真实 kc 子进程及真实 bare Git refs，仅以本地 HTTP 协议服务和 `gh` 替身代表托管侧。每项先注入目标 ref 异常证明断言会拒绝，再执行对应阻塞或恢复；批准摘要、各阶段 refs 和请求序号记录于各自日志。上次候选将样例放入忽略的 `scripts/`，该布局已由下述恢复修复取代。

来源 HEAD `b5ec3cb34d327f8488221a9b6f500f12a9db188e`，工作文件摘要 `1935b5f9b219b917375bffbea8307476ac3b46f5555c49949e84eb2f6dd0bd80`；最终提交和 Git tree 尚未产生。服务样例的权限与保护值不构成真实 GitHub 或生产独占写入证明。独立 verifier 由 runner 提交后运行。

## 本次恢复修复的验证计划

可交付回归入口为 `tests/test_coordinated_merge_real_entry.py`，依赖同目录的 `tests/support/coordinated_merge_scenario.py` 和 `coordinated_merge_authority.py`。三项通过真实 CLI、临时 Git refs 和隔离服务复跑；另以失去 owner 回包、写入意图后和首步对账后中断检查续跑与旧版本拒绝。来源检查使用已有授权探针和正式来源门禁；缺字段、失效探针和上游 ref 漂移均阻塞，原批准不得继续使用。

HEAD 导出叠加当前未提交文件后重新运行三项场景，记录在各自 `rv-*-clean-export.txt`；这不是提交后的 Git 检出。必须由 runner 在最终提交后重跑三项、仓库门禁和独立 verifier。生产协调端的凭据、审查保护及旧客户端 fencing 需由服务与仓库策略负责人提供实际实现及审计；模拟布尔值不能作为该证明。Windows 回归尚未完成；主演示已单独录制并标明托管服务为 mock。


## 本轮预览与预留归属复核

最终候选 HEAD `b5ec3cb34d327f8488221a9b6f500f12a9db188e`，工作文件摘要 `2e25566cbb53dbfca1f39edbad90419e0981f2d4f8183cda0a693e5120c68913`（非 Git tree）。真实入口先用独立故障重现旧代码缺少逐仓资格、未绑定端点策略、本仓 Stack 一律未知、重叠取消释放他人预留；修复后分别重跑。`evidence.json` 列出每项单独的命令、输出、预期红灯与适用边界；所有命令自终止。主演示单独操作实际 CLI 和隔离 Git，托管 API 使用 mock，未验证真实 GitHub。用户拥有的人工验收框保持开放。

生产协调端能否约束旧客户端和原生自动合并仍未确认；服务与仓库策略负责人须提供实现、部署授权及独立审计。runner 在提交后从干净检出重采证据并执行独立 verifier；Windows 由对应平台负责人补验。

## 本轮继续验证：rv-3 普通队列完成与批准绑定

rv-3 现通过隔离真实 CLI/daemon 入口运行普通 PR #4 至最终 `gh pr merge`；mock 仅在普通租约有效且 PR head 匹配时用 Git ref CAS 写入临时 bare Git main。测试结束后从 ref 读回 merge SHA，并核对取消协调计划没有撤销 alpha 历史。竞争 ref 负控先使 oracle 不成立，再恢复 ref 运行正例。输出单独保存在 `rv-3-ordinary-queue-merge.txt`。

另补批准摘要字段 `authorization_sources`、`prd_anchor` 和 `prd_fingerprint`。PRD 本机内容必须与候选 head 的 Git blob 完全一致；候选对象缺失或内容漂移会阻塞。测试分别改变授权方式/锚点并要求摘要变化，以 head 内容匹配/漂移对照检查 PRD 绑定。以上客户端检查不证明端点的权限声明真实，也不解决外部生产服务与托管侧 fencing。最后变更后需重采相关 rv-1/rv-2/rv-3；最终提交树和 Windows 仍由后续验证。


## 本轮未知对账与队列身份验证

候选 HEAD `b5ec3cb34d327f8488221a9b6f500f12a9db188e`，工作文件摘要 `d43a2bdd57a241f0eebceebff5bebe86d84a37a2a0d1f47512932550e11ccbe6`（非 Git tree）。旧实现对未知操作错误回退、替换编号和停止后隐式续跑的负控先失败，再验证同一操作明确未生效时可显式续跑。真实 CLI 使用隔离 Git 和协议端丢弃回包，注入只影响响应的对账错误；故障解除后核对真实回执和不重复写入。普通队列分别注入入口 PR 替换、rebase 后 PR 替换或读取失败、Draft/检查后替换及仓库节点变化，稳定身份的正例仍推进。详细命令及文件见 `evidence.json`。

新增源码与测试目前未跟踪，runner 的提交阶段须负责收录并从最终提交重跑；生产服务及托管侧控制权、Windows 和独立 verifier 仍未核实。


## 2026-12-31 执行去重与超时根因修复后的验证记录

本轮核对上一轮 `kc evidence check`（1/3）失败现场后，用 `cProfile` 和进程树采样确认超时根因为 `execute_coordinated_plan` 在意图前后各做一次全组预览刷新（一次执行共 7 次 `request.refresh()`，产生 231 次 `gh` 子进程调用），而非此前猜测的纯机器负载。按 PRD §7.1「每步先持久化带唯一编号的意图，再重新检查授权、计划摘要、基线和当前 PR」的顺序，移除循环内意图持久化之前的重复 `refresh`/`_assess`，保留获取保留前的预检（`test_source_observation_change_invalidates_approval` 等用例继续验证批准前拒绝）及每次意图后的单次完整复查和策略评估。新增 `tests/test_coordinated_merge_execution.py` 测试锁定：意图持久化在合并前，意图后 `head` 漂移时只发起 `intent` 而不发起 `merge`，正常路径刷新次数为 `1 + N`。

测试侧 `tests/support/coordinated_merge_scenario.py` 的 `gh` 替身改为仅对读取 PR/refs/checks 的端点计算 Git 引用与合并状态（原每次调用固定派生 3–4 个 Git 子进程）；`tests/support/coordinated_merge_authority.py` 将两次 `rev-parse` 合并为一次固定只读命令。所有用例的 30s CLI 超时、15s 丢包同步点、PRD 验收条件与负控均未修改。

最后一次相关代码/测试/指南变更后的已执行验证：
- `uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py`：13 passed（446.27s）。
- 三条 `evidence.json` 原命令单独运行并覆盖保存：`rv-1-current-cli.txt`（27.38s）、`rv-2-current-cli.txt`（33.47s）、`rv-3-current-cli.txt`（98.45s），均含先失败的 refs 负控和通过结果。
- `uv run kc evidence check --evidence tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge`：干净无并发复跑 **3/3 passed**（75.3s / 49.5s / 27.7s），见 `rv-evidence-check-current.txt`。
- `just test`（含全量 lint、未跟踪文件 pre-commit 检查）：lint 通过，167 passed。`uv run mkdocs build --strict`：通过。
- `python3 tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/scripts/candidate-fingerprint.py`：`candidate_changed_files=41`，`candidate_files_sha256=6ae75a678287875bc7110b7595bb02cba53086ac34b8359508eaddd4d0cf051c`（非 Git tree，不含 PRD 与证据）。

仍未满足原验收的部分：上述 `evidence.json` 三条命令使用 `tests/support/coordinated_merge_authority.py` 的隔离协议协调端替身，超出 §7.6 允许的「仅托管网络用本地协议替身」边界。产品协调服务端（`CoordinatedAuthorityService` + `GitHubCoordinatedHost`）尚未独立核实有效权限、本地验证、来源/兼容性及写入独占，不能批准和执行完整三仓计划；普通队列写入未绑定服务端 fencing 代次。因此 Behavior Acceptance、Validation Acceptance 及交付完成项不勾选，横幅保持 `⏸️ 验证阻塞`。runner 后续须：1) 将未跟踪产品模块与测试一并提交；2) 从干净提交树复跑 `just test`、`kc evidence check`；3) 在产品协调端正例闭环与托管侧独占审计完成后重采 §7.6；4) 运行独立 verifier；5) 将未确认项留给人审。
补充：`just lint --reuse` 中 `pylint-duplicate-code`、`check-architecture`、`check-guidelines-consistency` 与 `check-max-file-lines` 均 Passed；`jscpd` 钩子未能开始检查代码，pre-commit 的 `nodeenv` 下载 Node 时报 `ValueError: invalid literal for int() with base 10: '0-alpha'`，属于工具/下载环境故障（REVIEW_INCIDENT / INCONCLUSIVE），不是产品或重复代码失败。`just test` 与 `uv run mkdocs build --strict` 均已独立通过。
