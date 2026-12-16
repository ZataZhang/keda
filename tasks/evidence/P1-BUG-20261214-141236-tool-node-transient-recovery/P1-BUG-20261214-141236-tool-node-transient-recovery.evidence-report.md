## 人审导航 / Human Review Navigation

本次交付没有完成 PRD §9.1 要求的人审主演示。当前只有 rv-1 的隔离 CLI 分类探针，不足以作为验收演示；请将本包视作验证阻塞记录。

| 项目 | 展示 | 核对 |
|---|---|---|
| rv-1 | [rv-1 隔离入口记录](rv-1-handoff.txt)；打开：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-1-handoff.txt` | 已交叉核对：工作树 `.venv/bin/kc` 执行真实隔离 CLI，负控复原旧分类后断言失败；当前分类记录 `transient_network` 与 `resume_at`。完整 daemon 重启交接未实现。 |
| rv-2 | [rv-2 阻塞记录](rv-2-workflow.txt)；打开：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-2-workflow.txt` | 已交叉核对：真实 CLI 运行于临时仓库；所需 retry_budget 1/0 持久续跑尚未实现。 |
| rv-3 | [rv-3 对账记录](rv-3-reconcile.txt)；打开：`cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-3-reconcile.txt` | 已交叉核对：写超时政策为 `outcome_unknown/reconcile`；真实远端匹配/冲突和新进程对账矩阵尚未执行。 |

没有主演示成功结果，未录制主演示视频。

## 验证结果

- 复用检查：`just lint --reuse` — PASS。
- 完整 lint：`just lint --full` — PASS；先修正回归测试漏导入后，再由 `just test` 刷新测试与 lint 标记。
- 核心测试：`just test` — PASS，96 passed，12 deselected。
- 定向回归：`uv run pytest -o addopts= -q tests/test_github_client.py tests/test_runner_recovery_store.py` — PASS，93 passed。
- 本地 CI 前置：`just ci-local` — PASS（uv lock、Alembic 单 head、最大文件行数；未涉及前端）。
- 文档：`uv run mkdocs build --strict` — PASS；输出列出已有但未加入导航的 prototypes 页面。
- 结构化证据自检：`uv run kc evidence check --evidence tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery` — 1/3 PASS，2 FAILED。rv-1 分类探针通过；rv-2 因缺失自定义工作流定义及 durable wait/resume 失败；rv-3 因完整新进程对账场景缺失失败。此结果符合验证阻塞状态，不是通过门禁。

## 实现树与证据边界

RV-1 文件只包含 rv-1 的负控和当前树隔离 CLI 输出；RV-2、rv-3 文件分别只包含对应阻塞结果。脚本均在 `scripts/`，不进入变更集。rv-1 探针记录 `kc` 可执行文件为本工作树 `.venv/bin/kc`，并记录其新 Python 进程中的后端模块路径。完成最终改动后应再次采集实现树与差异摘要。

独立 verifier 尚未运行，状态 `INCONCLUSIVE`。该分支不声明 PRD 验收完成或人工验收就绪。

## 旧 runner 失败与本轮复跑

此前 manifest 命令复用当前仓库导致 daemon PID 冲突、Issue #27 已关闭；已由隔离临时仓库替换，避免复用主仓库状态。当前 manifest 自检的逐项复跑结果是 1/3 PASS、2 FAILED：失败项指向本次尚未实现的 acceptance 行为，而不是环境复用问题。
