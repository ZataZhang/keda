# 验证计划

## 范围

通过 `kc recover` 真实 CLI 入口诊断、预览并确认恢复计划；验证事实变化会冲突拒绝，原恢复入口继续负责锁与副作用。RV-1/2/3 需各自在隔离 demo 仓库、真实 Git 工作树和独立 SQLite 中执行；外部 GitHub/模型传输边界须有状态、可回读替身。

## 已执行

- `uv run pytest tests/test_cli_schema.py tests/test_kedacode_operator_skill.py tests/test_recovery_plan.py tests/test_recover_publish.py --no-testmon -q`：74 passed。
- `uv run kc recover --issue 42 --diagnose --json`：真实 CLI 返回无记录诊断。
- `uv run kc recover --issue 42 --apply-plan stale-plan --json`：真实 CLI 返回 conflict / exit 5。
- `uv run kc recover --issue 42 --dry-run --json`：真实 CLI 返回 dry-run / exit 10。
- `uv run mkdocs build`：成功；存在既有未纳入 nav 页面提示。

## 未完成

PRD §7.6 的三项端到端场景均未完成绿态。rv-2/rv-3 所需的 demo registry 与隔离外部状态不存在；rv-1 缺少真实取证失败父子工作流样本。见同目录三份 `rv-*.md`。所有验收框保持未勾选，PRD 横幅为验证阻塞。
