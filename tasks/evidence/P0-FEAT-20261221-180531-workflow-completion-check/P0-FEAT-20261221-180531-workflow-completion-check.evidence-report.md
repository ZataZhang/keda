# 工作流完成检查节点 · 证据报告

## 人审导航 / Human Review Navigation

| 场景 | 呈递与打开方式 | 执行方已交叉核对的预期值 |
| --- | --- | --- |
| rv-1 · 周报缺章节后补齐 | 本地文本：`tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/rv-1-review.txt`；在仓库根目录运行 `cat tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/rv-1-review.txt`，或 `open "tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/rv-1-review.txt"` | 第一段 `verdict=incomplete`、`gaps=[sections]`、`publish_execution_count=0`；第二段 `verdict=complete`、`gaps=[]`、`publish_execution_count=1`。基线 digest 与当前 digest 分开保存，运行 ID 来自真实 CLI。 |

第一段的关键原文为 `NEGATIVE_CONTROL · 保留生产命令退出码 0，但删去规定章节`，末尾的成功对照为 `FIXED_GREEN · 补齐规定章节后重跑真实入口`。最终断言为：`PASS rv-1：第一次指出 sections 缺口且无成功后继；第二次 complete，成功后继恰好一次。`

其余 rv-2 至 rv-5 是机器判定的权限、路径、提交和状态边界，已由执行方与 `kc evidence check` 复核，不要求人逐项查看原始 JSON。

## 证据身份

- 修复基线 HEAD：`c59aed9307053fca33933afce2dfe363a366de38`。
- 产品代码、测试与产品文档差异 SHA-256（`git diff --binary -- src docs tests`）：`4858ea9508aae28444c894d47e92b5a128e90de52461834eaf2781d56817dcc1`。
- rv-1 至 rv-5 记录完整工作树差异 `08be1c437e9587c2d637add6ca7750adca3c2e570dfdacb5051d1ad00d97e0ab`；rv-6 记录 `9d5e2a787b43e5ac3a1366067b881336bebc9041a640d38dda7d1075b113c9c5`。两者间只有验证计划等交付记录变化，上述产品差异未变。
- 真实入口为当前工作树 `.venv/bin/kc` 的 `workflow apply --create`、`validate`、`run --json` 和另一进程 `run-show --json`。每个场景有独立临时 Git 仓库、HOME 和 SQLite，运行 ID 取自真实响应。

## 逐项结果

### rv-1 · 周报章节与成功分支

证据：`rv-1-review.txt`。

- 负对照：文件确实变化且生产命令成功，但缺规定章节。运行 `failed`，`report=complete`、`sections=incomplete`，唯一缺口为 `sections`，成功后继和成功文件均为 0。
- 修复后：文件相对新基线发生真实非空变化，命名命令确认两个章节，`verdict=complete`，成功后继恰好一次。
- 证明链：生产前 digest/HEAD → 文件与批准命令 → 共享完成判断 → 持久化分支 → fresh run-show。

### rv-2 · 文件边界

证据：`rv-2-files.txt`。

- 旧文件：baseline/current digest 相同，`incomplete`，accept 0。
- 空文件：digest 改变但 size=0，`incomplete`，accept 0。
- 仓库外符号链接：明确 `拒绝读取：路径包含符号链接`，`incomplete`，accept 0。
- 真实非空变化：`complete`，accept 1。

### rv-3 · 零提交 Issue 巡检

证据：`rv-3-issue.txt`。

- CLOSED 对照：`incomplete`，accept 0。
- OPEN：精确 `repos/sandbox/weekly/issues/17` 只读 GET 经真实客户端完成，`new_commit_count=0` 仍 `complete`，accept 1。
- `gh` 探针另有真实客户端的 `api rate_limit` 预算读取；没有其他写入或未知参数。

### rv-4 · 权限与未知回执

证据：`rv-4-recovery.txt`。

- HTTP 403：`blocked` / `needs_human`，run 为 `failed`，accept/rework 均为 0。
- unexpected EOF：客户端完成既有读取重试后仍为 `unknown`，run 为 `needs_reconciliation`，`outputs.completion` 在新进程完整可读，accept/rework 均为 0。
- 本项还证明了 `github_issue_ops.get_issue` 不再把权限异常包装成普通未知错误。

### rv-5 · 新提交与命名命令

证据：`rv-5-commit-command.txt`。

- 旧提交 + 通过命令：只缺 `commit`，accept 0。
- 新提交 + 命令退出 9：只缺 `tests`，accept 0。
- 新提交 + 通过命令：`complete`，新提交 1、检查尝试 1、accept 1、成功文件存在。
- 失败组没有默认成功或重复写入。

### rv-6 · 相关回归与仓库门禁

证据：`rv-6-regression.txt`。

- 真实 `workflow apply` 负对照：重复条件 ID 退出 2，错误明确 `条件 id 必须唯一`，没有写入可执行定义。
- 隔离写入：命令在临时副本实际生成 `written-by-check.txt` 并输出 `isolated_exists=True`，上游同路径不存在；完成检查通过但不会把副本写入带入上游。
- 路径与存在性：`./report.md` 和 `report.md` 共用基线键并进入成功分支；`exists` / `nonempty` 在 `expected_outputs=[]` 时也能通过。
- 缺失可执行文件：逐项 `unknown`、运行 `needs_reconciliation`、成功后继 0，`outputs.completion` 完整可读。
- 相关核心测试 155 passed，严格 MkDocs 构建通过。rv-6 在 54.8 秒完成；早先把整套重复检测塞进同一 RV 命令导致超时，已改为由独立 `just lint --reuse` 门禁另行验证，未用跳过检查换取通过。

## 自动验证记录

- `.venv/bin/kc evidence check --evidence tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check`：此前 6/6 PASS；本轮修复后的 6 项复跑结果待后台门禁返回，本报告不提前记为通过。
- `uv run pytest -o addopts= -q tests/test_workflow_completion.py tests/test_workflow_execution.py tests/test_github_client.py tests/test_kedacode_operator_skill.py`：最终相关树 155 passed。
- `just test`：实际执行 13 passed 并刷新测试标记，未使用 `no tests ran` 作为通过证据。
- 历史总核心档为 6640 passed、3 skipped；本轮新增边界由上述 155 条最终树定向回归覆盖。
- `just lint --reuse`：jscpd、pylint duplicate-code、架构、规范一致性和文件行数检查均通过。
- `git diff --check`：通过。
- `mkdocs.yml` 已包含 `guides/configurable-workflows.md`，无需导航变更；无前端、数据库表或迁移变更。

## Checks 记录

- `WORKFLOW-001 · PASS`：沿真实运行核对冻结定义、节点结果、连线和后继计数；返工只由显式边触发，证据见 rv-1、rv-4、rv-5。
- `RECOVERY-003 · PASS`：模拟权限明确拒绝与回执丢失，403 与未知结果分流且均不自动重写，证据见 rv-4。
- `RECOVERY-005 · PASS`：逐项保留本轮缺口、来源与脱敏摘要，未知输出也由 fresh run-show 读回，证据见 rv-1、rv-4。
- 未新增通用 Check；本次风险由现有 WORKFLOW/RECOVERY 条目覆盖，无可脱离项目的新检查需回传。

## 风险与未覆盖范围

- 文件变化只证明声明的物理条件，不证明周报语义可信；高风险语义审阅仍不在本项范围。
- 批准命令必须是仓库信任的 `read_only=true` 固定 argv，始终在临时副本执行；副本写入会销毁，但绝对路径写入仍属于仓库配置信任边界，本项不开放通用脚本解释器。
- Goal 目标节点的内嵌入口由后续 01 交付，本项只提供独立节点与共享判断函数，未把该下游范围伪装成本次完成。
- `gh` 是 fail-loud 受控边界夹具，未访问真实在线 Issue；请求构造、客户端解析、权限分类、SQLite 和图出口均为真实实现。
- 独立 verifier 报告由 runner 后续生成结论；本报告不提前声明独立 PASS。
