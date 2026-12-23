# 工作流完成检查节点 · 验证计划

## 范围与最终树约束

验证对象为 `tool.completion_check`、生产者 `baseline_ref`、四类证据、四种完成结论以及既有定义兼容性。所有 RV 使用当前工作树 `.venv/bin/kc` 的真实 CLI、临时 Git 仓库、独立 HOME 和真实 SQLite；不使用 TestClient、内部判断函数直调或预填运行表。运行 ID 均取自实际 CLI JSON 响应，终态由另一进程的 `kc workflow run-show` 回读。

每次证据记录实现 HEAD 与未提交差异 SHA-256。任何影响入口、证据读取、状态分流、持久化或断言的后续改动都会使对应证据失效并触发复采。原始 `.txt`、`evidence.json` 与 `scripts/` 不进入代码差异；三份 Markdown 报告按仓库约定交付。

## 真实入口与失败判别

| 项目 | 真实入口与样本 | 必须先观察的红色对照 | 绿色条件与 fresh-state 回读 | 证据 |
| --- | --- | --- | --- | --- |
| rv-1 | `rv1_weekly.py` 创建完整 goal-demo，执行 apply → validate → run → run-show；生产命令先写缺章节周报，再写完整周报 | 生产命令退出 0，但缺 `## 本周进展` / `## 来源`：必须 `incomplete`，缺口仅为 `sections`，成功后继 0 | 补齐后 `complete`，成功后继恰好 1；回读两次基线摘要和分支计数 | `rv-1-review.txt` |
| rv-2 | `rv2_files.py` 分别保留旧文件、置空、建立仓库外符号链接，最后写入真实非空变化 | 三种失败样本均不得出现成功后继；链接摘要必须明确拒绝 | 真实变化 `complete`，成功后继 1；逐项回读 digest、size、gap | `rv-2-files.txt` |
| rv-3 | `issue_scenarios.py rv3` 经真实 `GitHubCliClient` 和受控 `gh` 进程读取 sandbox/weekly#17 | 同一 Issue 为 CLOSED 时必须 `incomplete`，不能进入成功分支 | OPEN 时零新增提交仍 `complete`；核对只读 GET、`rev-list` 和 fresh run-show | `rv-3-issue.txt` |
| rv-4 | `issue_scenarios.py rv4` 分别注入 HTTP 403 和 unexpected EOF，定义普通 failed 返工边作探针 | 403 不得误判 unknown；EOF 不得误判 incomplete 或 complete | 403 为 `blocked / needs_human`；EOF 为 `unknown / needs_reconciliation`；accept/rework 都为 0，未知输出完整 | `rv-4-recovery.txt` |
| rv-5 | `rv5_commit_command.py` 构造旧 HEAD + 通过命令、新提交 + 失败命令、新提交 + 通过命令 | 第一组只能缺 `commit`，第二组只能缺 `tests`，两组成功后继均为 0 | 第三组 `complete`，检查尝试、成功写入和新提交都恰好 1 | `rv-5-commit-command.txt` |
| rv-6 | `rv6_regression.py` 执行重复条件 ID、verifier_regressions 的隔离写入、点斜线路径、存在性规则和缺失可执行文件场景、相关核心测试与严格 MkDocs | 重复 ID 必须退出 2；缺失可执行文件必须是逐项 unknown 且无成功后继，不能退化为无 completion 的普通失败 | 隔离副本实际写入但上游无该文件；`./report.md` 与 `report.md` 共用基线；exists/nonempty 无摘要也通过；相关测试与文档构建全绿 | `rv-6-regression.txt` |

## 外部边界

仅 `gh` 进程由 RV 夹具替代。夹具源码位于 `scripts/bin/gh`，只接受生产客户端实际发出的 `api rate_limit` 与 `api -X GET repos/sandbox/weekly/issues/17`，其他 argv 立即非零失败。每次调用写入临时 JSONL 探针，响应只含受控仓库、编号、状态和 URL，不直接产生工作流 verdict。故障仅限权限拒绝和回执传输丢失，不访问真实业务 Issue 或生产系统。

## 复跑与门禁

结构化命令见 `evidence.json`。每项命令自终止，正常预算低于 300 秒；脚本先执行负对照，再执行正向场景，只有所有行为断言通过才退出 0。不得用 `|| true` 或退出码代替输出断言。

交付前执行：

```bash
kc evidence check --evidence tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check
uv run pytest -o addopts= -q tests/test_workflow_completion.py tests/test_workflow_execution.py tests/test_github_client.py tests/test_kedacode_operator_skill.py
just lint --repo
```

`just lint --repo` 包含 full lint、复用与架构检查、本地核心测试和严格 MkDocs 构建。另核对既有 `mkdocs.yml` 已包含 `guides/configurable-workflows.md`，本项不新增导航页、数据库表或迁移。
