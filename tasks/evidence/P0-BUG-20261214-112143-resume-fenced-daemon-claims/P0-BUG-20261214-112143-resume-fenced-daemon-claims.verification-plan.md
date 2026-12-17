# 认领失效后的交接验证计划

从仓库根目录执行。每个场景使用独立的 HOME、临时 Git 仓库和本地裸远端。只替换 GitHub CLI 和模型进程，保留实际的 `kc daemon run`、心跳、工作树和调度逻辑。脚本和脱敏日志按任务存放在证据分支。下载后将证据放回同名目录，先执行 `chmod +x <证据目录>/scripts/gh-fake`。

| 场景 | 可复验入口 | 需要读回的结果 |
| --- | --- | --- |
| RV-1 旧执行停写 | `scripts/rv-1-ownership.py` | 两个检查点各有新的认领。旧执行均放弃交付，不得写入失败标签、创建 PR 或启动实现者。 |
| RV-2 在线恢复 | `scripts/rv-2-resume.py` | 同一 daemon 在完整租期届满后只对账一次。两次启动使用同一工作树，原文件仍在。 |
| RV-3 发布后中断 | `scripts/rv-3-handoff.py` | 读失败时不改写现场。恢复后远端只有同一提交的一条 PR、一次创建请求和一次实现调用。 |

在证据目录外执行 `kc evidence check --evidence tasks/evidence/P0-BUG-20261214-112143-resume-fenced-daemon-claims` 可重跑以上三项。可用 `KEDACODE_PRD_SKILL_PATH` 指定 PRD skill 路径。

对照组分别执行 `python3 <证据目录>/scripts/controls.py <场景>`。场景名为 `live`、`disabled`、`budget`、`moved` 和 `closed`，分别检查正常续租、关闭对账、预算用尽、同分支提交变化和工单关闭。所有对照均不得启动第二次实现。另用旧版代码重放 RV-1，并用 `tests/test_agent_runner_direct_pr_round.py` 对照格式错误及仍持有认领的超时。

检查范围涵盖 RECOVERY-003、RECOVERY-004、HANDOFF-002。人工验收保留两项边界判断，机器验证只报告实际写入、时序和次数。
