# rv-3 · 求助、拒绝和回执丢失

所有内置现场用隔离的 `kc run --repo-id demo --issue 1 --progress` 启动。下表“写入”仅计初始实现后的修复进程。对照新进程回读 SQLite、外部进程记录、工作树和演示远端。

| 情况 | 主判断或实际现场 | 写入 | 停止依据 |
|---|---|---:|---|
| block | 已定位拒绝点，需确认是否允许跨仓编辑。下一步为确认仓库范围 | 0 | run_records.outcome 为 blocked，交付图 failed，等待人工决定 |
| unauthorized / unlisted | 前者请求未开放的 delegate，后者已开放 peer 却请求 codex | 0 | 分别拒绝动作及目标，无默认转派 |
| interrupt | 最后一次额度 1 → 0，judge PID 36065 已修改文件，回执前终止隔离执行进程 | 1 | 同一入口重启后父子图均 needs_reconciliation，原激活输入仍为 0，无第二次写入，远端只有 main |
| takeover | 审核后模拟认领撤回与人工接管 | 0 | 有授权意向，执行权复核阻止启动 |
| log / missing / exit | 标准错误放旧动作，或当前缺理由，或非零退出却打印有效文件名 | 0 | 分别按当前 blocked、协议拒绝、调用事故停止 |
| delegated | 同一授权配置请求 peer | 1 | 只有 peer 修复，另启 judge 只读复核后成功 |

中断工作树保留已写入 editor.py，SHA-256 为 `27af9685279a67df250eea799d0bb3420701f6b99cdf50045efe36be7ff9013d`。停止时须先核对本地改动、任务归属及远端，不能再次直接派发。这个现场没有验证人工对账后的最终发布。求助回复能回答的问题为是否允许跨仓编辑。授权基于显式预设与有效 run profile，撤权反例由专项测试补充。

候选基线 `0928afe75d58f3afa511d5088314325d5c503656`，未提交改动清单 SHA-256 `cafd9d549474c6a3cbd4dc1061da40d5144e9d9213cda97b2ac77d9051642125`。完整定义摘要、进程号、文件摘要及逐轮输入见本地 `rv-3-ledger.json`。每组从独立 HOME 和空白现场启动，表中预算为判断时可用次数。内置流程列出 commit-stages 子运行，自定义流程列出 run-show 主运行。

| 现场 | 运行 ID | 冻结摘要前 12 位 | 调用顺序 | 结果与剩余次数 |
|---|---|---|---|---|
| block | `0cf8385e-f651-435a-9194-d9a90ed0bce1` | `08919f47c490` | codex/run → judge/generate | **failed** · blocked · [2] |
| unauthorized | `b14a2d5b-dea6-4b23-90fd-7742d4d04512` | `08919f47c490` | codex/run → judge/generate | **failed** · rejected · [2] |
| unlisted | `6c9cf48c-d462-4815-8108-f91235576f13` | `02c2d64a1129` | codex/run → judge/generate | **failed** · rejected · [2] |
| delegated | `eaef5ffa-f296-4c61-be49-2b5d58a81692` | `02c2d64a1129` | codex/run → judge/generate → peer/run → judge/generate | **succeeded** · authorized → pass · [2, 1] |
| missing | `21781206-e190-4ecc-8258-99dfb89235f8` | `08919f47c490` | codex/run → judge/generate | **failed** · rejected · [2] |
| exit | `dd345b81-8d4f-4489-a63d-5bdc94064545` | `08919f47c490` | codex/run → judge/generate | **failed** · incident · [2] |
| log | `271014f3-7373-4f35-8672-abbb7770ef12` | `08919f47c490` | codex/run → judge/generate | **failed** · blocked · [2] |
| takeover | `f111134f-171a-4e49-aa43-5be58e7e02d8` | `08919f47c490` | codex/run → judge/generate | **failed** · authorized · [2] |
| interrupt | `0c8245dc-94ca-4bb6-8630-42d585f8b569` | `08919f47c490` | codex/run → judge/generate → judge/run | **needs_reconciliation** · authorized · [1] |

本地重新核对可运行 `python3 tasks/evidence/P1-FEAT-20261230-112630-agent-repair-decisions/scripts/probe.py 3`。此命令读已保存的场景，不触发新的任务。
