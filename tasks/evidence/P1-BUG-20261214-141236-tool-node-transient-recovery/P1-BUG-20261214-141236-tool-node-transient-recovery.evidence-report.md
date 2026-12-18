## 人审导航 / Human Review Navigation

本次交付仍处于验证阻塞：主演示录屏和独立 verifier 尚未完成。以下隔离记录可供审阅，外部 GitHub 与 Agent 边界由有状态替身提供，未修改真实 Issue 或 PR。

| 项目 | 展示 | 核对 |
|---|---|---|
| rv-1 | [rv-1 隔离入口记录](rv-1-handoff.txt)；打开：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-1-handoff.txt` | A：实际评论读取进程超时，等待状态跨 daemon 重启完成；B：标签删除已生效、响应阻塞时终止 daemon，重启后完成同一轮。两场景均核对同一 PR/head、实现一次、创建一次、轮次留言一次。文件开头含旧分类红色负控。 |
| rv-2 | [rv-2 工作流预算记录](rv-2-workflow.txt)；打开：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-2-workflow.txt` | 预算 1 在到期前仍等待，daemon 重启后续跑同一 `execution_id`，发布尝试为失败后成功且仅有一个 PR；预算 0 只尝试一次且无 PR。新进程 `run-show` 读回成功。 |
| rv-3 | [rv-3 写入对账记录](rv-3-reconcile.txt)；打开：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-3-reconcile.txt` | 创建响应丢失后只创建一次；匹配 marker 复用原 PR，冲突 marker、持续不可读、403 和认领失权均停止。独立进程读取 SQLite 和外部请求历史。 |

主演示脚本要求的 mp4 本轮未录制；文本 RV 不是该视频的替代品。没有提交 PR，因此没有 PR/CI 链接。

## 验证结果

- 定向回归：`uv run pytest -o addopts= -q tests/test_github_client.py tests/test_agent_runner_direct_pr_round.py tests/test_agent_runner_direct_pr_discovery.py tests/test_runner_recovery_store.py tests/test_workflow_owned_delivery.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py` — 210 passed。
- `just test` — 命令识别当前 HEAD/tree 的有效测试标记并跳过；本项不计作新运行的测试结果。
- `just ci-local` — PASS（uv lock、Alembic 单 head、最大文件行数；前端未改）。
- `SKIP=check-test-flag uv run pre-commit run --all-files --show-diff-on-failure` — PASS。
- `uv run mkdocs build --strict` — PASS；输出包含仓库已有但未加入导航的 prototype 文件提示。
- RV 捕获命令：`rv1_capture.py`、`rv2_blocked.py`、`rv3_capture.py` 均独立通过。门禁 `kc evidence check --evidence tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery` 再执行三个命令并检查 manifest 断言，3/3 PASS；单项耗时均低于 300 秒。

## 覆盖边界与阻塞

已证明的范围为 §7.6 的三项隔离真实入口场景及各自负控；第三方 GitHub/Agent 响应由状态化替身模拟。尚未证明完整时间边界矩阵、声明未覆盖工具、错误 head 与重复请求的独立反例、并发认领和截止时间断言。未运行独立 verifier，状态保持 `INCONCLUSIVE`；当前执行环境没有可调用的 verifier 入口。PRD 所有验收项仍未勾选，不能据此声称已验收。

RV 输出记录 `HEAD` 与工作树差异摘要。证据文件由门禁最后重采；在最终报告/PRD内容稳定后需再次复采，以使摘要对应最终树。历史 runner 错误曾使用当前仓库造成 daemon 冲突和 closed Issue；当前脚本锁定本工作树 `.venv/bin/kc`，在临时 HOME、Git 仓库、bare remote 与 SQLite 中执行，未复用主仓库状态。

## 2026-12-18 接管后复验

合入主线 f96bd8e7 后使用隔离仓库、真实 kc CLI、daemon、SQLite 和 Git bare remote 复测。GitHub 与 Agent 由有状态替身提供。旧版独立验证的 RED 针对 8b0f2351，以下为修复后的本地复验，未补录视频或声明独立验证通过。

- rv-1 评论读取超时后本地登记等待，重启后重新取得认领并完成同一次交接。提交 9269da68457422dc999d82b1c88ceb44d3122c25，前后均为 1 个 PR，1 次创建请求、1 次 Agent 调用。旧分类器负控得到 semantic_rejected 且没有续跑时间。交接窗口中断重启也通过。
- rv-2 重试预算 1 时同一执行先失败后成功，仅创建 1 个 PR。预算 0 时仅失败一次，未创建 PR。
- rv-3 六个独立场景均仅发送 1 次创建。匹配时成功并确认。冲突、不可读及外部推送改变 PR 提交时均进入 needs_reconciliation，创建记录保持 unknown。权限拒绝与失去认领时停止，均未确认。错误提交反例执行 ID 为 2f3a77ff-b34b-4ed8-8ff7-a8362ac2e1a1。
- 持久回归用例见 tests/test_draft_pr_reconciliation.py、tests/test_github_client.py 和 tests/test_runner_recovery_regressions.py。覆盖本地和远端一起前进、缺失提交、旧操作身份、确认远端不存在后才补发及真实失权。
