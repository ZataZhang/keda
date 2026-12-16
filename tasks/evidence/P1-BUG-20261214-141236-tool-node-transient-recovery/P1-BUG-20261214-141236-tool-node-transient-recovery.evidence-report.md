## 人审导航 / Human Review Navigation

| 项目 | 展示 | 核对 |
|---|---|---|
| rv-1 | [rv-1 阻塞记录](rv-1-handoff.txt)；本地查看：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-1-handoff.txt` | 当前不是通过证据。预期的 URL/head 一致、handoff false→true、builder/create 各一次均未观测。 |

尚无可供主演示的成功结果；本轮未录制主演示视频。

## 验证结果

- 定向测试：`uv run pytest -o addopts= -q tests/test_github_client.py tests/test_agent_runner_direct_pr_round.py tests/test_agent_runner_direct_pr_discovery.py tests/test_runner_recovery_store.py tests/test_workflow_owned_delivery.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py` — PASS，189 passed。
- 核心档：`just test` — PASS，149 passed，298 deselected。第一次运行由 Ruff formatter 修改文件并被 lint 拦截；格式化后重跑通过。
- 文档：`uv run mkdocs build --strict` — PASS；构建输出提示有既有 prototypes 页面未加入导航。
- RV：rv-1、rv-2、rv-3 均 BLOCKED，见同名 `rv-*.txt`。这些文件是阻塞记录，不是行为通过证据。

## 实现树

实现树尚未提交；本报告不声明 PRD 验收完成，也不声明独立 verifier PASS。

## Manifest 自检

`kc evidence check --evidence tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery` 已实际执行，结果 0/3 PASS、3 FAILED。rv-1 命令连接到当前仓库并因已有 daemon PID 冲突退出 5；rv-2/rv-3 因当前仓库 Issue #27 已关闭退出 3。此结果证明 manifest 当前命令没有满足隔离仓库要求，故不能申请验证通过。需要改为证据目录 `scripts/` 下可自包含的隔离场景命令，再执行负控和绿态验证。

## Runner 复跑原始失败

`kc evidence check` 的实际复跑摘要：item 1 的 `kc daemon run --repo . --interval 2 --concurrency 1` 因当前仓库已有 daemon PID 61811 拒绝启动，exit 5；item 2 和 item 3 的 `kc run --repo . --issue 27 --workflow recovery-probe --json` 因 Issue #27 已关闭而退出 3。manifest 命令没有自建临时 HOME、仓库、bare remote 和文件 SQLite，也没有启动隔离 gh/Agent 边界，因此本轮结果是验证基础设施/命令配置不符合 oracle 的 INCONCLUSIVE，不是产品 PASS。修复 follow-up 必须将每项自包含命令及其脚本放入本证据目录后再请求验收。
