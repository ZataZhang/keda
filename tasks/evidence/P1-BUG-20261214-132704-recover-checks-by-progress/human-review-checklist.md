# 重复检查何时应停止

**需要确认的取舍**　相同故障仅改变 pytest 耗时，且预算允许时，再确认一次。若第三次仍失败，就停止原地重试。少了一次确认可能丢掉第三次才恢复的任务，多做一次确认则会增加持续失败时的成本。

## 接受一次有上限的确认机会吗

对应 PRD §2、§9.1 和 §9.2 Human-Confirmed 第 1 条。

> 核对 rv-1 的呈递，接受原预算内一次确认及完全相同输出的原停止规则。

两个任务都要求把同一文件改成 `done`。两道题前两轮给出的结果逐轮一致。第一轮与第二轮之间仅有汇总耗时变化，运行器事先看不到第三次结果。

```text
第 1 次 · worktree · answer.txt = done
FAILED tests/test_access.py::test_mode - assert 0o700 == 0o755
1 failed in 0.19s
第 2 次 · worktree · answer.txt = done
FAILED tests/test_access.py::test_mode - assert 0o700 == 0o755
1 failed in 0.20s
```

| 核对项 | 应看到的结果 | 已观察到的结果 |
| --- | --- | --- |
| 持续失败 | 最多三次，不再原地反复检查 | 由 5 次降到 3 次，记录阶段和次数 |
| 延迟恢复 | 保住第三次通过的交付 | 第 3 次通过，暂存后再验 1 次，交付 1 次 |
| 真实进展 | 权限值、用例或工作树改变时继续 | 5 个应交付的回放场景均交付。从新克隆核对了提交和文件 |
| 精确重复或低预算 | 第二次完全重复就停，不增加预算 | 完全重复检查 2 次。允许 0 或 1 次恢复时分别检查 1 或 2 次 |
| 人工处理和接管 | 旧执行者不再追加尝试或写入 | 人工指令进入阻塞，认领移交后只有读取。两例各检查 1 次 |

### 如何复核

固定回放给出的结论是 `IMPROVED`。8 个场景共少做 4 次检查，其中 2 次来自持续故障，另外 2 次来自接管后停工。若只消去耗时并在第二次失败时停止，会错过第三次恢复，回放结论是 `REGRESSION`。

在 macOS 或 Linux 上，检出交付 PR 对应的提交，在干净的仓库中运行以下命令。基线取 #607 合入后的版本。外部 Agent、故障响应和 GitHub 由本地夹具提供，运行器、Git 和 SQLite 实际执行。没有测量线上人工介入降幅。

```bash
uv run kc eval replay --suite recovery-behavior --baseline 6989ade3ea3ad7d076375ea66e8d95c12fe2021f --candidate HEAD --output-dir "$(mktemp -d)/replay" --json
uv run pytest -o addopts= -q tests/test_agent_runner_check_progress.py
```

[验证报告](P1-BUG-20261214-132704-recover-checks-by-progress.evidence-report.md)逐项说明场景和反例。[独立复核报告](P1-BUG-20261214-132704-recover-checks-by-progress.verifier-report.md)记录了 12 组补充 CLI 场景的核对结果。原始记录和实验脚本由验证机本地保留。

**接受方式**　按照交付 PR 中的验收声明合并，或回复“同意这条停止规则”。若希望改变取舍，请指出哪种输入应继续、哪种应停止。
