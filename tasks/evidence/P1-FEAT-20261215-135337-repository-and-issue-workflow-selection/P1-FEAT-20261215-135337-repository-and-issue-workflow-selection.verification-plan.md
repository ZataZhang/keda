# 验证计划

## 当前边界

本次实现包含仓库默认配置、Issue 标签覆盖、Console 创建/编辑、CLI/daemon 新任务分发和持久来源。真实验收必须使用 §7.6 指定的隔离 GitHub 仓库、GitHub 权限事件、Console API、SQLite 与队列。当前认证环境只有 ZataZhang 一个身份，没有独立外部作者/低权限身份，因此下列 RV 仅完成身份预检，不能判绿。

## RV 清单

| 条目 | 真实入口 | 必须观察 | 当前状态 |
|---|---|---|---|
| rv-1 | Console 创建/编辑 → GitHub 写入/回读 → daemon → 新浏览器详情 | fast-fix 覆盖、清除后跟随 standard、正文建议不授权、冲突标签不启动 | BLOCKED：缺独立权限身份与隔离仓库；未执行负控或绿路径 |
| rv-2 | `kc daemon run --all`、`kc run --all-ready --repo .`、单 Issue 及显式 workflow | 双仓默认来源、临时覆盖不变、缺定义隔离、未配置回归 | BLOCKED：缺双隔离仓库和独立队列状态；未执行负控或绿路径 |
| rv-3 | daemon → 人工等待 → 改默认/定义 → respond → 重启同一 daemon | 原 run ID/digest 不变、新 Issue 用新摘要、无重复认领 | BLOCKED：未配置隔离 daemon/GitHub 场景；未执行负控或绿路径 |

## 本地验证

- `just test`：通过（最后一次运行 41 passed、1 deselected；项目 testmon 增量选择）。
- 定向回归：`uv run pytest tests/test_workflow_execution.py tests/test_console_cli_parity.py tests/test_workflow_selection.py --no-testmon -q`：87 passed。
- `pnpm --filter frontend-public typecheck`：通过。
- `pnpm --filter frontend-public lint`：通过，存在项目现有 warning，无 error。
- `just lint --full`、`just lint --reuse`、`uv run mkdocs build --strict`、`git diff --check`：通过。

本地测试只验证代码和单元/集成边界，不替代任何真实 RV。负控证据、双仓真实运行、浏览器截图/录屏与独立 verifier 尚待补齐。
