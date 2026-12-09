# 人工审阅清单

- **人工决定**：确认 Issue #559 的单条同步与看板布局持久化行为满足需求。
- **Issue**：https://github.com/ZataZhang/keda/issues/559
- **改动**：单条刷新成功后更新任务及详情，失败时保留原值；任务列表记住布局并可恢复默认。默认顺序保留后端状态优先级和新近度，「最近时间」排序与展示使用同一时间来源。
- **可复现入口**：先运行 `just console-sync` 构建当前树的 Console 静态资源，再运行 `node tests/playwright-e2e/tests/workflows/issue-559-real-entry.cjs`；添加 `--negative` 检查清除偏好后实际渲染断言会失败。原 `scripts/rv-1-real-entry.cjs` 仍是该测试的本地兼容入口。环境需要本仓库 `.venv`、Playwright 和 Chromium；此夹具使用 POSIX 可执行脚本，适用于 macOS/Linux。
- **关键证据**：`rv-1-real-entry.txt`、`rv-1-negative-control.txt`、`rv-1-dashboard-layout.png`、`rv-1-dashboard-default.png`、`rv-1-kc-browser-sync.png`、`rv-1-kc-browser-layout.png`、`rv-1-evidence-check.txt`、`rv-1-lint-checks.txt` 和 `rv-1-final-tree-binding.txt`；结构化索引见 `evidence.json`。
- **真实入口边界**：Chromium 浏览器访问真实 Console 页面、真实 HTTP 路由、真实 GitHub CLI 适配器和隔离 SQLite；仅 GitHub 传输使用受控 `gh` 响应，证据分支的 Git 网络也被隔离。点击单条同步时只访问目标 Issue 与已知 PR，成功及 Issue/PR 读取失败都验证行、打开的详情及持久化结果。首屏统计查询独立完成，后台定时同步关闭；GitHub API 额度账本也位于工作树内的临时目录。
- **界面证据**：上述截图为 real user flow。自动化截图使用 Chromium、1440×1000、UTC、浅色主题；`kc browser` 截图使用 Chromium、1280×720、本地时区、浅色主题，分别显示同步后的详情和实际更改后的列顺序。自动化断言还覆盖重载、离开重进、恢复默认及真实列宽、任务顺序。
- **修复后验证**：生产前端构建及 TypeScript 通过；真实入口正向通过、负向按预期失败；`kc evidence check --evidence tasks/evidence/issue-559` 复跑生产构建及浏览器命令，通过 1/1；`tests/test_runtime_dashboard.py` 与 `tests/test_monitor_api.py` 共 66 项通过；ESLint、全仓及新增文件 pre-commit 检查、复用/架构/规范一致性检查和 MkDocs strict 通过。pre-commit 跳过会触发 Git 暂存或计算暂存标记的 `archive-tasks`、`check-test-flag`。直接执行本地增量 pytest 发现 0 项，不能作为测试已运行的证据。仓库的 `just test`/full lint 包装器会调用 `git add` 计算标记，按本次禁令改用直接检查。
- **未验证**：未访问真实 GitHub；线上同步效果依赖已配置的 GitHub 访问。既有独立 verifier 记录针对修复前版本，修复后尚未再次独立验收。
- **下一步人工动作**：检查截图与改动，确认后由 Runner 完成提交与发布流程。
- **关闭条件**：Issue #559 的要求及真实入口验证满足，并按常规 Runner 流程交付。
