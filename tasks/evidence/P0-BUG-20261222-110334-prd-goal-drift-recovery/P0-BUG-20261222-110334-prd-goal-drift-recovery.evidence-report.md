## 人审导航 / Human Review Navigation

| 展示 | 入口与自检 |
|---|---|
| 失败摘要列表 | 本地真实入口截图：![rv-4 列表缺口摘要](rv-4-list.png)。验证层级：local real entry，隔离 Console 从 Dashboard 列表展示 handoff 回放。自检：首句指出账号授权缺口，同时显示已完成本地导出和最近提交错误。图片仅在本地证据目录；运行 `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-708/tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-list.png"`。 |
| 失败详情 | 本地真实入口截图：![rv-4 展开详情](rv-4-detail.png)。验证层级：local real entry，点击同一任务后展开「需要关注」。自检：可读到负责人动作、未知状态、证据来源、已脱敏标记及最近错误。图片仅在本地证据目录；运行 `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-708/tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery/rv-4-detail.png"`。 |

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

2026-12-26 在当前提交树启动隔离 Console。真实浏览器从 Dashboard 打开本轮 handoff 运行的详情，隐藏执行机器列后复核缺口、授权动作、错误和脱敏结果。验证层级为本地真实入口，远端服务与 Agent 为夹具。浏览器页面报告 0 errors；Console 启动和关闭均完成。

真实 kc Console 使用隔离运行的 SQLite 历史。通过 Dashboard 点击 demo#1 打开详情，滚至「需要关注」。列表通过「显示内容」隐藏执行机器列，使用 2048 像素宽视口。未注入页面状态。截图展示的是本轮本地回放结果。

![任务列表在截断前显示账号缺口](rv-4-list.png)

![详情显示授权缺口、证据、责任人、最近提交错误和脱敏标记](rv-4-detail.png)

Issue 替身记录了交接与历史。模拟 Draft PR 反向链接的写入未确认，Runner 未重发。该观察不证明外部发布成功。

## 复验

环境为 kc 0.13.0、Python 3.13.13、Git 2.54.0。命令与负控见同目录 verification-plan，原始证据和散列见本地 evidence.json 与 tree-binding.json。逐轮导出已去除私有路径、主机和模拟凭据。候选树由 HEAD 树和此次全部变更按 Git 对象格式只读计算，提交后由 Runner 对照实际树。

- 在仓库根执行 `uv run pytest --no-testmon -q tests/test_agent_recovery_diagnosis.py tests/test_agent_runner_closeout.py tests/test_agent_runner_prd_delivery.py tests/test_agent_runner_check_progress.py tests/test_agent_runner_recovery.py tests/test_agent_runner_resume_flow.py tests/test_agent_runner_stall_recovery.py tests/test_agent_runner_run_once.py`，当前树 165 项通过。
- 仓库检查使用 `just lint --repo`，含全文件检查、复用检查、`just test` 与严格文档构建。原始输出见本地 checks-lintfinal.txt。

## 本轮对账

独立行为复核覆盖 19 个场景。自动重放中第 1、3、4 组通过，第 2 组超过 300 秒，随后在 57290d1d 单独执行全部 9 个场景并通过。本轮另复跑 handoff 并重新采集 Console 列表和详情。此前报告的树绑定和旧截图已更新，仍待最终签核。

- RECOVERY-001 / RETRY-001 · 受控入口核对恢复次数、停滞与第三轮成功，详见 rv-3。
- RECOVERY-005 · 追加轮的最近错误与上次判断分别展示，详见 rv-4。
- 交付门禁 · checked 有完整日志，closeout 缺日志。二者均保留十条已勾选文字和人工空框，但只有 README，核实未通过，回到实现轮并保留 WIP。doc 从未完成的文档责任开始，交付 README 后成功归档。详见 rv-2、rv-3。
- 效果记录 · #708 | Codex | 手动选条 | 已知的正常归档与收尾绕过可复现 | 无对照 | kc 隔离回放 | 未计量。
- 2026-12-26 在当前 HEAD 单独复跑 rv-1 至 rv-4 全部命令：19 个场景均通过。复验保留之前一次聚合执行在第 2 组 300 秒处超时的事实；该组和本轮四组均已独立完整跑完，不把超时算作产品通过或隐去失败证据。
- 实现代码在 5ad5160d 的提交树；本次复验后更新的本地 raw outputs、截图及 manifest 由 Runner 发布。独立 verifier 将在报告及清单更新后复核。仓库 `just lint --repo` 的结果单独记录在提交前检查记录中。

## 人工验收材料

本地图片不进入 GitHub diff。执行 `open` 命令可查看截图；列表首句应保留离线导出已完成与在线授权缺口，详情应展示管理员下一步、未知服务状态、最近错误和 `[REDACTED]`。人工是否认可上述体验仍由 PR 合并验收决定。

## 本轮本地证据指纹

以下散列在 manifest 刷新后读取；提交树和文件列表绑定由 final evidence refresh 核对。

| 证据 | SHA-256 |
|---|---|
| `evidence.json` | `b5efd4009fc46e571281d8ac28364a5e207499ef354bb8ff7671ef6c658b0d09` |
| `checks-bound-tests.txt` | `d8ea0b65749489a810030a15305d2e54b3c1f1b12ad3114d0d4463c571f3db72` |
| `checks-lintfinal.txt` | `edf6996d7dddc4cad166a2d544fb3c3cdf3fa8f3aa89ac0b97be93af9446609b` |
| `checks-docsfinal.txt` | `666e33afc3a10e6746eabbb87883cd3c74dc22605b65552c5260350b86734ca1` |
| `rv-1-old.txt` | `e974c0d652bf31fc9b1cf244c943eee6bfafabb6fe74a78d10819aad1089d6c2` |
| `rv-1-export.txt` | `9980e606e4ea3ab308bcc68e6f5ce89ead10fe5ce08f09e39778032c7863bb6e` |
| `rv-1-contract.txt` | `021060c40bba830092fc65468f1a5af09cd4cb81eed9a5b4d76972b1ffcf8b12` |
| `rv-2-delete.txt` | `89734f322650781aa59b764afa8738c63dbca7be7decfff65f717c7c3f0524de` |
| `rv-2-defer.txt` | `f397ef78acc19d7164158632bfa7278ed0513b7b7dcad60cf8f6e101af0a54d5` |
| `rv-2-legal.txt` | `04f155482a2fda9cd10f366495d6e5337f9d9d06fcb7d226a5b143e652a9d8dc` |
| `rv-2-approved.txt` | `d5b3258638c800f642c95cf54941efacd29ce09c59d7ab26018e67847437f35b` |
| `rv-2-empty.txt` | `a4efab1c20c83080ed543a920a84fb5139f499c7cdc176d08658318c4523b5c8` |
| `rv-2-notes.txt` | `46139f354f13ec65d56fb4a9e528e3e2bb884ecfa0a98f5b9316660a4f67675b` |
| `rv-2-checked.txt` | `286d8afdad4cbe36546982cc1a8c5cc66c2209cdcaa46a3536f24baa87a04c70` |
| `rv-2-closeout.txt` | `5eeb7d91ae18cab15a1b7897732127d56f0ab85e47be9e41241fead42ede4d47` |
| `rv-2-blocked.txt` | `d7a88b8d51800a57297b072cabd282143144f5248fbfc938009f3f315b01f232` |
| `rv-3-doc.txt` | `51eb834e60005689a89f7d5565c82ba0a71c90ce4dccdf292538ebd877fa58f6` |
| `rv-3-investigate.txt` | `424365108e2498212328f614d42b64efc089a4e712c6a63db2503ccf019c8874` |
| `rv-3-stall.txt` | `4f86cf5082aad179b339774f2bcc87bcde7e9af38188b3868fb2ab71af4f710a` |
| `rv-3-takeover.txt` | `e5faecf547e9172a2a451231952b9ced1693712a6a6e1235a84c26d8df08db56` |
| `rv-3-resume.txt` | `fc59d27ad0609b6d298d02804ac95b9a925010cde143ce2cb349bf6c0e0c7972` |
| `rv-4-handoff.txt` | `01c06cd5f0fdf5bf7e2e3c9d70880ac3dd6fa10576aeb47fead6d3bb30ed5c33` |
| `rv-4-unknown.txt` | `6a79495158761e0d9f2fea83d3023df1b299d836f766d6b2f94a654613164416` |
| `rv-4-list.png` | `9e5fedf0a4fdb664f5b7769588531ece6880f6635e68ebe12c14e5bfc223167a` |
| `rv-4-detail.png` | `780288fdde5aa0232485d767b3348311f4128b4b3c979568e3db0aa92bed73f5` |
