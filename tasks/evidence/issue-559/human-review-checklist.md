# 人工审阅清单

- **人工决定**：确认 Issue #559 的单条同步与看板布局持久化行为满足需求。
- **Issue**：https://github.com/ZataZhang/keda/issues/559
- **改动**：增加任务详情单条刷新入口和失败保留反馈；修复列顺序持久化，保存显隐/列宽及排序；恢复默认同时清除排序偏好。
- **关键证据**：`rv-1-real-entry.txt`、`rv-1-negative-control.txt`、`rv-1-dashboard-layout.png`、`rv-1-dashboard-default.png`；结构化索引见 `evidence.json`。
- **已运行**：`just console-sync` 通过；负向真实入口命令以预期持久化断言非零退出，正向真实入口命令通过；`kc evidence check --evidence tasks/evidence/issue-559` 通过 1/1；`just test` 通过（6181 passed，3 skipped，1 deselected）；定向 monitor refresh 测试通过 1 项；`cd frontend-public && pnpm exec tsc --noEmit` 通过；`git diff --check` 通过。
- **未验证**：浏览器测试将单条刷新 API 响应模拟为 200/502，未连接真实 GitHub；线上同步效果需依赖已配置的 GitHub 访问。
- **下一步人工动作**：检查截图与改动，确认后由 Runner 完成提交与发布流程。
- **关闭条件**：Issue #559 的要求及真实入口验证满足，并按常规 Runner 流程交付。
