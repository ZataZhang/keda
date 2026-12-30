# rv-3 · 求助、拒绝和回执丢失

所有内置现场用隔离的 `kc run --repo-id demo --issue 1 --progress` 启动。下表“写入”仅计初始实现后的修复进程。对照新进程回读 SQLite、外部进程记录、工作树和演示远端。

| 情况 | 主判断或实际现场 | 写入 | 停止依据 |
|---|---|---:|---|
| block | 已定位拒绝点，需确认是否允许跨仓编辑。下一步为确认仓库范围 | 0 | run_records.outcome 为 blocked，交付图 failed，等待人工决定 |
| unauthorized / unlisted | 前者请求未开放的 delegate，后者已开放 peer 却请求 codex | 0 | 分别拒绝动作及目标，无默认转派 |
| interrupt | 最后一次额度 1 → 0，judge PID 58240 已修改文件，回执前终止隔离执行进程 | 1 | 同一入口重启后父子图均 needs_reconciliation，原激活输入仍为 0，无第二次写入，远端只有 main |
| takeover | 审核后模拟认领撤回与人工接管 | 0 | 有授权意向，执行权复核阻止启动 |
| log / missing / exit | 标准错误放旧动作，或当前缺理由，或非零退出却打印有效文件名 | 0 | 分别按当前 blocked、协议拒绝、调用事故停止 |
| delegated | 同一授权配置请求 peer | 1 | 只有 peer 修复，另启 judge 只读复核后成功 |

中断工作树保留已写入 editor.py，SHA-256 为 `27af9685279a67df250eea799d0bb3420701f6b99cdf50045efe36be7ff9013d`。停止时须先核对本地改动、任务归属及远端，不能再次直接派发。这个现场没有验证人工对账后的最终发布。求助回复能回答的问题为是否允许跨仓编辑。授权基于显式预设与有效 run profile，撤权反例由专项测试补充。

候选基线 `0928afe75d58f3afa511d5088314325d5c503656`，候选改动清单 SHA-256 `23fec9c1c1143d9d98ed14a83df8c4d1b542b6a7328e3d4ccbeb746f210744b3`。完整定义摘要、进程号、文件摘要及逐轮输入见本地 `rv-3-ledger.json`。每组从独立 HOME 和空白现场启动，表中预算为判断时可用次数。内置流程列出 commit-stages 子运行，自定义流程列出 run-show 主运行。

| 现场 | 运行 ID | 冻结摘要前 12 位 | 调用顺序 | 结果与剩余次数 |
|---|---|---|---|---|
| block | `2a4c679f-f3c7-48a0-a44b-2f93740eb998` | `08919f47c490` | codex/run → judge/generate | **failed** · blocked · [2] |
| unauthorized | `ad8a91b0-cae8-450a-8706-bcef2b226405` | `08919f47c490` | codex/run → judge/generate | **failed** · rejected · [2] |
| unlisted | `a98cea97-6489-4b01-b173-64f2ac214329` | `02c2d64a1129` | codex/run → judge/generate | **failed** · rejected · [2] |
| delegated | `ba9957d0-922f-4bee-9d4b-f3c5761f99c9` | `02c2d64a1129` | codex/run → judge/generate → peer/run → judge/generate | **succeeded** · authorized → pass · [2, 1] |
| missing | `e690dfc9-d430-47ce-8899-a542ec95bd4f` | `08919f47c490` | codex/run → judge/generate | **failed** · rejected · [2] |
| exit | `7cf13afe-c602-4561-9441-f72fad5b574a` | `08919f47c490` | codex/run → judge/generate | **failed** · incident · [2] |
| log | `ef87e28b-5954-4145-83d5-b321c12c9a2d` | `08919f47c490` | codex/run → judge/generate | **failed** · blocked · [2] |
| takeover | `07339ff1-00bf-4773-9801-090d8dd3dd0d` | `08919f47c490` | codex/run → judge/generate | **failed** · authorized · [2] |
| interrupt | `9334537c-f25c-4b03-9ef9-6564ff602382` | `08919f47c490` | codex/run → judge/generate → judge/run | **needs_reconciliation** · authorized · [1] |

本地重新核对可运行 `python3 tasks/evidence/P1-FEAT-20261230-112630-agent-repair-decisions/scripts/probe.py 3`。此命令读已保存的场景，不触发新的任务。
