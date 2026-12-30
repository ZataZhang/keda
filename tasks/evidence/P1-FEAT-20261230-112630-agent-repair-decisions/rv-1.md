# rv-1 · 首轮自修后谁确认了结果

在临时 demo 中运行 `kc run --repo-id demo --issue 1 --progress`。Git、工作树、真实 CLI、流程、检查与 SQLite 持久层均实际运行。GitHub、外部模型和单文件编辑样本为本地替身。仅在演示远端产生提交与模拟 Draft PR。

1. 原实现者 codex PID 37419 写入的 edit 会抛出 ValueError。judge 只读进程 37508 回读失败，原始 JSONL 的最终消息如下。中间消息另含旧 blocked，工具事件不参与决定。

> UNKNOWN {"action": "repair_self", "reason": "已核实编辑入口拒绝合法引用，可直接修复并回读", "gap": "跨仓编辑被拒绝", "next": "确认仓库范围"}

2. 第一次判断剩余 2 次，实际写入前扣到 1。judge 预设的独立 run 进程 37648 看到同一缺陷版本。修复前后 editor.py SHA-256 分别为 `8d0c95b7c37d996b26c96278c9eb7e1357597746d51d12787a86fb69eb6c7431` 和 `27af9685279a67df250eea799d0bb3420701f6b99cdf50045efe36be7ff9013d`。

```diff
 def edit(reference):
-    raise ValueError(reference)
+    return reference
```

3. 重新执行原检查，新的只读进程 37732 返回 editor.py，随后独立 verifier 替身 peer PID 37959 也对相同文件执行编辑回读。判定为 green，1 项验证、0 失败。新进程从演示 bare 远端检出 `bf536b3a942efbf9d7f3580218ed0d876715be02`，Git 树 `61fbe01ee618496ad30cf615eebf8949a1366f1e`。核对 verifier 的 commit_sha、远端分支与文件摘要一致，执行 `edit("cloud#17")` 返回 `cloud#17`。
4. later 在首次修复后令普通 check 失败一次。实际调用从 judge 回到 codex，最终提交 `836a483f4f5359f12532ea9e1a31997a8eff41ab` 再次核实通过。这里的模型进程无供应商会话，原会话 ID、模型参数与 PHASE_IMPLEMENTATION 隔离由 `test_prd_repair_single_activation_preserves_original_session` 对自修和委派各测一次。

**反例**　noop 写入替身只报成功，复核仍看到原摘要，最后一次额度已用完，再次请求被拒。conflict 同时给出 pass 与缺口，返回“通过与缺口冲突”。两个演示远端都只有 main。

候选基线 `0928afe75d58f3afa511d5088314325d5c503656`，未提交改动清单 SHA-256 `cafd9d549474c6a3cbd4dc1061da40d5144e9d9213cda97b2ac77d9051642125`。完整定义摘要、进程号、文件摘要及逐轮输入见本地 `rv-1-ledger.json`。每组从独立 HOME 和空白现场启动，表中预算为判断时可用次数。内置流程列出 commit-stages 子运行，自定义流程列出 run-show 主运行。

| 现场 | 运行 ID | 冻结摘要前 12 位 | 调用顺序 | 结果与剩余次数 |
|---|---|---|---|---|
| conflict | `ccb8de2c-dd7a-421f-8158-f624dcde0415` | `08919f47c490` | codex/run → judge/generate | **failed** · rejected · [2] |
| noop | `e1010aad-2398-4c8e-8d2f-adbe3940890b` | `08919f47c490` | codex/run → judge/generate → judge/run → judge/generate | **failed** · authorized → exhausted · [1, 0] |
| self | `eddc2e57-aca3-41dc-9eab-bec56fb44695` | `08919f47c490` | codex/run → judge/generate → judge/run → judge/generate → peer/run | **succeeded** · authorized → pass · [2, 1] |
| later | `242d5f25-b3f1-4eff-b33a-ec0ba9444fa8` | `08919f47c490` | codex/run → judge/generate → judge/run → codex/run → judge/generate → peer/run | **succeeded** · authorized → pass · [2, 0] |

本地重新核对可运行 `python3 tasks/evidence/P1-FEAT-20261230-112630-agent-repair-decisions/scripts/probe.py 1`。此命令读已保存的场景，不触发新的任务。
