# rv-2 · 自定义节点、冻结定义与旧流程

每个自定义场景在新 demo 仓库运行以下命令，未创建 Issue。先核对 run 的 stdout 是可直接解析的 JSON，再按实际 ID 用新进程读取 run-show，用其状态和输出逐次比对进程、尝试、repair_source、激活额度与 brief.md。

```bash
kc workflow apply --create --file repair-demo.json --repo .
kc workflow run repair-demo --repo . --json
kc workflow run-show "$RUN_ID" --repo . --json
```

- 指南原例使用带 max_activations 的普通边。custom 的相同缺口先交回 codex 再交给 peer，repeat 两次交回 codex，selfcustom 两次另启 judge 写进程。检查剩余额度均为 3 → 2 → 1。最后回读“入口 kc，退出 Ctrl+C”。custom 与 selfcustom 的 judge 使用真实 Codex JSONL 中继，前置旧消息和工具事件没有覆盖本次决定。
- disabled 保持两次决定一致，只移除 delegate 选项、名单及对应边。第二次申请被拒，peer 零启动，文件仍为“草稿”。stop 主动求助，持久结果 blocked，run.state 为 failed，问题保留在 repair_choice.reason。
- instructions 只改检查指令，实际提示中出现 probe-712。edge1 和 edge2 使用相同四节点、仅改变成功边，实际前两步从 draft → second 变成 second → draft。
- old 由基线代码启动，候选 kc 新进程读回旧运行。legacy 使用新版内置图接收无动作的旧 UNKNOWN。v5 用基线包的 builtin-v5 执行，候选 kc 读取保存的运行，revision 为 `440a0cca4ed760cc33ea516897ac6f39d18eb328dfea06154562d688adacc7e3`，definition_digest 为 `aba0e15b96c334b44d0f82965a6b0503ed54adb347241934c0ba4e2d6e3a0dfc`，无新动作。另以真实 SQLite 和受控进程端口在 implement、check、prd、verifier 四处模拟断电，专项测试核对原激活和双层历史。真实 CLI 的 v5 现场验证读回，断电接续由专项测试覆盖。

候选基线 `0928afe75d58f3afa511d5088314325d5c503656`，未提交改动清单 SHA-256 `cafd9d549474c6a3cbd4dc1061da40d5144e9d9213cda97b2ac77d9051642125`。完整定义摘要、进程号、文件摘要及逐轮输入见本地 `rv-2-ledger.json`。每组从独立 HOME 和空白现场启动，表中预算为判断时可用次数。内置流程列出 commit-stages 子运行，自定义流程列出 run-show 主运行。

| 现场 | 运行 ID | 冻结摘要前 12 位 | 调用顺序 | 结果与剩余次数 |
|---|---|---|---|---|
| disabled | `74052340-bf97-4f7c-b680-12c7372c5b68` | `8524d04cebb3` | codex/run → judge/generate → codex/run → judge/generate | **failed** · success → retry → success → failed · [3, 2] |
| custom | `5cfe57e1-4d6b-4da6-bf6b-0e2cba4009ad` | `9ea779b157eb` | codex/run → judge/generate → codex/run → judge/generate → peer/run → judge/generate | **succeeded** · success → retry → success → delegate → success → approved · [3, 2, 1] |
| repeat | `3f52bb4e-6365-49a2-8649-1454e772c431` | `9ea779b157eb` | codex/run → judge/generate → codex/run → judge/generate → codex/run → judge/generate | **succeeded** · success → retry → success → retry → success → approved · [3, 2, 1] |
| selfcustom | `83567196-47e3-4154-8778-14fa4229bca9` | `9ea779b157eb` | codex/run → judge/generate → judge/run → judge/generate → judge/run → judge/generate | **succeeded** · success → repair_self → success → repair_self → success → approved · [3, 2, 1] |
| instructions | `4fe23993-8223-4ec3-8447-8ca15289d3d3` | `dfa41b2b12f8` | codex/run → judge/generate → codex/run → judge/generate → peer/run → judge/generate | **succeeded** · success → retry → success → delegate → success → approved · [3, 2, 1] |
| edge1 | `f79db86b-5123-4342-983e-e064fdfb81b3` | `ad7796a5a800` | codex/run → codex/run → judge/generate → peer/run → judge/generate | **succeeded** · success → success → delegate → success → approved · [3, 2] |
| edge2 | `209d7d9f-9d2c-41a7-98ec-2fff402eb5a0` | `78517e4d9db3` | codex/run → codex/run → judge/generate → peer/run → judge/generate | **succeeded** · success → success → delegate → success → approved · [3, 2] |
| stop | `5c430e2e-63cd-4946-9311-d3af5ac524fe` | `9ea779b157eb` | codex/run → judge/generate | **failed** · success → blocked · [3] |
| old | `176614d4-57f5-4c17-b88d-2928d6fc171c` | `0c4399cdc159` | codex/run | **succeeded** · success · — |
| legacy | `ec78d786-00fb-4645-93b9-f67370e9ee11` | `08919f47c490` | codex/run → judge/generate → codex/run → judge/generate | **succeeded** · 旧协议 → pass · [2, 1] |
| v5 | `c5f84b91-6e74-4d9c-940f-964cec1b98b0` | `aba0e15b96c3` | codex/run → judge/generate → codex/run → judge/generate | **succeeded** · 旧协议 → 旧协议 · — |

本地重新核对可运行 `python3 tasks/evidence/P1-FEAT-20261230-112630-agent-repair-decisions/scripts/probe.py 2`。此命令读已保存的场景，不触发新的任务。
