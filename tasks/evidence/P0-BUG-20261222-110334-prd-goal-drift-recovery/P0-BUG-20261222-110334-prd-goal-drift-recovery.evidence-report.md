# Issue #708 真实入口证据报告

在相同的六次恢复预算下，旧版执行七次仍缺交付物。修复版第二次执行完成导出，真实子进程读回两行，在线投递仍未验证。四组共 17 个受控场景通过断言。执行器及 GitHub 为本地替身，结果不能用于估计真实模型的成功率。

| 入口 | 核对重点 |
|---|---|
| [rv-1](rv-1.md) | 首次纠偏、导出结果和外部契约 |
| [rv-2](rv-2.md) | 删除、后置、授权版本、仅说明、真实实现与验证阻塞 |
| [rv-3](rv-3.md) | 预算、第三轮成功、停滞、人工接管和恢复 |
| [rv-4](rv-4.md) | 历史、摘要、脱敏与未知基线 |

## Console 真实入口

真实 kc Console 使用隔离运行的 SQLite 历史。通过 Dashboard 点击 demo#1 打开详情，滚至「需要关注」。未注入页面状态。重开 Console 截图时模拟远端已停止，在线刷新不可用，展示的是持久化结果。

![任务列表在截断前显示账号缺口](rv-4-list.png)

![详情显示授权缺口、证据、责任人、最近提交错误和脱敏标记](rv-4-detail.png)

Issue 替身记录了交接与历史。模拟 Draft PR 反向链接的写入未确认，Runner 未重发。该观察不证明外部发布成功。

## 复验

环境为 kc 0.13.0、Python 3.13.13、Git 2.54.0。命令与负控见同目录 verification-plan，原始证据和散列见本地 evidence.json 与 tree-binding.json。逐轮导出已去除私有路径、主机和模拟凭据。候选树由 HEAD 树和此次全部变更按 Git 对象格式只读计算，提交后由 Runner 对照实际树。

- 在仓库根执行 `uv run pytest --no-testmon -q tests/test_agent_recovery_diagnosis.py tests/test_agent_runner_closeout.py tests/test_agent_runner_prd_delivery.py tests/test_agent_runner_check_progress.py tests/test_agent_runner_recovery.py tests/test_agent_runner_resume_flow.py tests/test_agent_runner_stall_recovery.py tests/test_agent_runner_run_once.py`，161 项通过。
- `just test` 217 项通过，302 项未选中。`just lint --repo` 通过，包括复用检查及 467 项测试。两次选择范围不同，不累加。
- `uv run mkdocs build --strict` 通过。原始输出在本地 checks-*.txt。正式 Git 签核与远端发布待 Runner 执行。
