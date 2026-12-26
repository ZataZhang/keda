## 人审导航 / Human Review Navigation

| 展示 | 入口与自检 |
|---|---|
| 失败摘要列表 | 本地真实入口截图：![rv-4 列表缺口摘要](rv-4-list.png)。验证层级：local real entry，2048×1200 隔离 Console 从 Dashboard 列表展示 handoff 回放。自检：摘要前部能直接读到在线投递缺账号授权、已完成本地导出和服务状态未知；点击同一行可继续查看责任人动作与最近错误。图片仅在本地证据目录；运行 `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-708/tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-list.png"`。 |
| 失败详情 | 本地真实入口截图：![rv-4 展开详情](rv-4-detail.png)。验证层级：local real entry，点击同一任务并将「需要关注」真实内容滚入视口。自检：可读到负责人动作、未知状态、证据来源、已脱敏标记及最近错误；其 raw content 与同次 handoff 回放一致。图片仅在本地证据目录；运行 `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-708/tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-detail.png"`。 |

对应 PR：[PR #714](https://github.com/ZataZhang/keda/pull/714)。当前分支检查状态按 GitHub PR 页面实时显示；本地证据不能替代远端检查。执行侧已从当前树重跑四组 19 个受控场景，并重新打开真实 Console 核对两张截图；本地替身不证明真实模型成功率或在线账号投递。

# Issue #708 真实入口证据报告

在相同的六次恢复预算下，旧版执行七次仍缺交付物。修复版第二次执行完成导出，真实子进程读回两行，在线投递仍未验证。四组共 19 个受控场景通过断言。执行器及 GitHub 为本地替身，结果不能用于估计真实模型的成功率。

| 入口 | 核对重点 |
|---|---|
| [rv-1](rv-1.md) | 首次纠偏、导出结果和外部契约 |
| [rv-2](rv-2.md) | 删除、后置、授权版本、仅说明、全勾选、缺日志、真实实现与验证阻塞 |
| [rv-3](rv-3.md) | 预算、第三轮成功、停滞、人工接管和恢复 |
| [rv-4](rv-4.md) | 历史、摘要、脱敏与未知基线 |

## Console 真实入口

2026-12-26 在修复树启动隔离 Console。真实浏览器从 Dashboard 打开本轮 handoff 运行的详情，隐藏执行机器列后复核缺口、授权动作、错误和脱敏结果。验证层级为本地真实入口，远端服务与 Agent 为夹具。浏览器页面报告 0 errors；Console 启动和关闭均完成。

真实 kc Console 使用隔离运行的 SQLite 历史。通过 Dashboard 点击 demo#1 打开详情并定位「需要关注」，对应 `rv-4-handoff.txt` 的同一次回放。列表通过「显示内容」隐藏执行机器列，使用 2048×1200 视口。未注入页面状态。截图展示的是本轮本地回放结果。

![任务列表在截断前显示账号缺口](rv-4-list.png)

![详情显示授权缺口、证据、责任人、最近提交错误和脱敏标记](rv-4-detail.png)

Issue 替身记录了交接与历史。模拟 Draft PR 反向链接的写入未确认，Runner 未重发。该观察不证明外部发布成功。

## 复验

环境为 kc 0.13.0、Python 3.13.13、Git 2.54.0。命令与负控见同目录 verification-plan，原始证据和散列见本地 evidence.json 与 tree-binding.json。逐轮导出已去除私有路径、主机和模拟凭据。最终归档提交后记录 Git tree ID；tree-binding.json 的候选树、跟踪文件散列与本地原始证据散列在提交后重新计算。独立 verifier 第 2 轮为 PASS；该轮列出的旧绑定元数据问题已按最终归档位置重算。

- 当前树运行 `just test`，120 项通过；输出见本地 checks-bound-tests.txt。另运行 `kc evidence check --evidence tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery --timeout 300 --output table`，四组均通过，分别用时 34.6、88.9、59.9、20.3 秒。
- 仓库检查使用 `just lint --repo`，复用与架构检查通过，严格文档构建通过；MkDocs 仅列出既有 prototype 页面未纳入导航的提示。输出见本地 checks-lintfinal.txt。

## 本轮对账

第一轮独立复核发现列表前缀遮住缺口、详情截图没有展示「需要关注」。本轮缩短摘要前缀后，四组 19 个受控场景均通过；rv-4 handoff 原始记录与列表、详情截图来自同一回放。较早的一次聚合运行在第二组超时，后续分组运行通过；保留该历史结果，不将其计为通过。

- RECOVERY-001 / RETRY-001 · 受控入口核对恢复次数、停滞与第三轮成功，详见 rv-3。
- RECOVERY-005 · 追加轮的最近错误与上次判断分别展示，详见 rv-4。
- 交付门禁 · checked 有完整日志，closeout 缺日志。二者均保留十条已勾选文字和人工空框，但只有 README，核实未通过，回到实现轮并保留 WIP。doc 从未完成的文档责任开始，交付 README 后成功归档。详见 rv-2、rv-3。
- 效果记录 · #708 | Codex | 手动选条 | 已知的正常归档与收尾绕过可复现 | 无对照 | kc 隔离回放 | 未计量。
- 2026-12-26 在当前 HEAD 单独复跑 rv-1 至 rv-4 全部命令：19 个场景均通过。复验保留之前一次聚合执行在第 2 组 300 秒处超时的事实；该组和本轮四组均已独立完整跑完，不把超时算作产品通过或隐去失败证据。
- 实现修复与本地截图本轮一并绑定；raw outputs、截图、manifest 与 tree-binding 在提交后复核其最终树散列。独立 verifier 第二轮复核此报告和当前 PRD。

## 人工验收材料

本地图片不进入 GitHub diff。执行 `open` 命令可查看截图；列表首句应保留离线导出已完成与在线授权缺口，详情应展示管理员下一步、未知服务状态、最近错误和 `[REDACTED]`。人工是否认可上述体验仍由 PR 合并验收决定。

## rv-3 补验范围

原独立验收结论仅适用于当时的证据。此次补验以 787f7ecb 为基础，新增新进程自动读回。五个场景和两项反例的结果见 [rv-3 自动读回复验](rv-3.md#自动读回复验)。仅重跑 rv-3，未更新其他场景的结论。新证据尚未发布或取得新的独立签核，旧 tree-binding.json 不能证明本次改动。

## 本轮本地证据指纹

以下散列在 manifest 刷新后读取；提交树和文件列表绑定由 final evidence refresh 核对。
| 证据 | SHA-256 |
|---|---|
| `evidence.json` | `de5eac0e55fdf450873a6a4e33b9e9355edf37c04bca9097325fcc15f2457c98` |
| `checks-bound-tests.txt` | `c5c8544929caf967f70918f627dfea71612c53ec959969d32fb99627284c8237` |
| `checks-lintfinal.txt` | `0d857af3c188edb02c61dbc558f0d7a0aba1bbda8214b0660f4ec7a9c02da11b` |
| `checks-docsfinal.txt` | `666e33afc3a10e6746eabbb87883cd3c74dc22605b65552c5260350b86734ca1` |
| `rv-1-old.txt` | `d08716e586405c85948b5049ab90d453d9e8746a192a4ed9aefbc285aac2aa61` |
| `rv-1-export.txt` | `9880434349224de68d89175c8e620b651bb2a79e4a36392db440acc791a5f90b` |
| `rv-1-contract.txt` | `f8eeaae03f9bc97012b94a19ceee42d53b4f07241a66dc7b6175dd5342f8dcab` |
| `rv-2-delete.txt` | `b9a2e275ef50d959d0144785fcc8b45a12723aa063d15ed4a297f82abb93ccf1` |
| `rv-2-defer.txt` | `981a12a97bf3efe4116f801b89d297a5dac3957ee42dd7bf0984062b8a1a07e7` |
| `rv-2-legal.txt` | `200e7748a635d124a31ecfb096b03687faaec5457d4f4f534cf9bd4cb602cf16` |
| `rv-2-approved.txt` | `4da113ec7b992b322f958aeca6bd21c8842b982a6e4204ebe099316a111c4410` |
| `rv-2-empty.txt` | `a87971f6c837ab6434aeeb1d998dae42a1a8d1e1a09a4d35d824392f85a041da` |
| `rv-2-notes.txt` | `6e5dcabcf18fbdf20ef02a810c96cf5d2d4330614e45a4274bb1f9ebcd060d5c` |
| `rv-2-checked.txt` | `159e1cbe1aef033089eb76e4ea7d29f0da4d68786a565a8f99d6c1c280f5ff90` |
| `rv-2-closeout.txt` | `96197abafdd62f7f20bc08fa5e3c42f2e4b76a96b6d8d9fad8b6a70957ee0d29` |
| `rv-2-blocked.txt` | `c0018f265034079d7109acb9568c5e7f941c784840d8f4c7e525a6bd6fffa617` |
| `rv-3-doc.txt` | `86a9f6eba51173a7b2eaebb692f27a01b24cbbff37c54395bc475869ef481691` |
| `rv-3-investigate.txt` | `563844a2dec32299ea4c6e72bed46902bc685fe1ae5b82fa1f8927122ec85cbc` |
| `rv-3-stall.txt` | `c09a919b773324a22907d34563ccfb89295a0307f1a17574348eb1e21a7fbd62` |
| `rv-3-takeover.txt` | `ff9eef453b4b52624ab093e1f31e6b49ac25da9111ebf0d0fb07bb82c2a49b5e` |
| `rv-3-resume.txt` | `b7c75d123c9ae0ec1403d10c609c638309ff62744ff2516b8ec9d2bc3d4620fe` |
| `rv-4-handoff.txt` | `1525d01374045ed4d50fe6674c6fc03c0de0605c2b43b7a9db0f0a23da41ddc1` |
| `rv-4-unknown.txt` | `91f50171de5c94bdc4abe63669a59c0abad2cd35620f3392042932208b2e5219` |
| `rv-4-list.png` | `9e5e439240de725c073b8b2f1a2e2bcdefb3b58d75d1400cbb99108560261d8e` |
| `rv-4-detail.png` | `e455e65a58085a2dc0d393dbba00ac9d4821671b767e0cf65cfca4f13b0ac5ac` |
