# 验证计划

## 真实入口

| Oracle | 入口与证据 | 负控 |
|---|---|---|
| rv-1 | 先运行 `rv1_unsafe_profile_oracle.py`，输出 `rv-1-unsafe-profile.txt`，再运行 `rv1_real_cli.py`，输出 `rv-1-background.txt`。使用真实 `kc run`、本地 Git/worktree、SQLite、PidfileProcessSupervisor 与独立 worker；GitHub 和 Agent CLI 是受控边界 fixture。 | 故障注入在隔离子进程绕过安全 profile 选择，read_only-only fixture 被调用后拒绝断言以退出码 1 失败；未注入的生产路径拒绝该执行器并退出 0。基线 CLI `kc memory worker status --json` 也以退出码 2 失败。当前实现通过 worker 重启、来源游标、结果状态和干净工作树检查。 |
| rv-2 | `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache uv run --project . python tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning/scripts/rv2_real_entry.py`；脚本自终止地运行两轮真实 CLI 场景、启动生产 Console、操作 Dashboard 与记忆 Sheet。证据在 `rv-2-loop.txt`、`rv-2-console-browser.txt` 和 `rv-2-loop-memory.png`。 | 基线实现的第二个真实 linked worktree prompt 缺少 Loop memory 和上一轮发布事实，`second_prompt_has_loop_memory=false`。最终模块树上的同一负控和绿测已于本次重采。 |
| rv-3 | `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache uv run --project . python tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning/scripts/rv3_storage_oracle.py`：先在基线 `ace6fb91` 运行旧 CLI 负控并将输出写入 `rv-3-baseline.txt`，再运行当前 split tree 的 SQLite/API 测试并写入 `rv-3-storage-regression.txt`。生产 UI 操作截图在 `rv-3-memory-management.txt`、`rv-3-memory-conflict.png` 与 `rv-3-memory-edit.png`，但早于模块拆分，没有在最终 split tree 重跑。 | 红控实际返回退出码 2，输出 `No such command 'memory'.`；历史生产 UI 另将 revision 推进后从旧 Dialog 提交，观察到 HTTP 409 且编辑文本保留。若 CAS 缺失，该 UI 断言会红。worker stop/restart 与独立演示仍未完成。 |

上述脚本均位于本目录的 `scripts/`。rv-3 使用本机临时场景与本机受控 GitHub/Agent 可执行文件；未使用 TestClient、API mock 或预览组件。常驻 Console 是真实产品入口，manifest 中的脚本命令描述了被测操作；需在隔离 fixture 与 Console 已启动后运行。

## 辅助验证

- `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache just test`：通过，18 个测试；它先执行完整 lint 并刷新验证标记。不把增量档退出码单独当作验收。
- `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache uv run pytest tests/test_agent_runner_skill_distillation.py tests/test_agent_runner_memory.py tests/test_loop_fire.py tests/test_console_memory_store.py tests/test_console_loops_api.py tests/test_kedacode_operator_skill.py tests/test_process_runner.py tests/test_console_processes.py -q --no-testmon`：通过，191 个测试。
- `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache uv run pytest tests/test_console_memory_store.py tests/test_console_loops_api.py -q --no-testmon`：通过，13 个当前 split-tree store/API 测试，结果单独保存在 `rv-3-storage-regression.txt`。
- `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache just lint --reuse` 与 `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache just lint --full`：通过；架构依赖检查、指南一致性和文件行数门禁通过。
- `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache just ci-local`：当前最终工作树通过 lock、Alembic head、max-file-lines、frontend-public typecheck 与 build。
- `UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache uv run mkdocs build --strict`：通过；MkDocs 仅列出现有未加入 nav 的页面提示与缺少 formatter 的提示。
- SQLite 旧库打开、重复初始化、lease、retry、并发 revision 与 tombstone 行为由定向 SQLite/API 测试和 rv-3 持久数据检查覆盖。

没有真实 GitHub 仓库或真实模型的 live effect experiment；受控 fixture 仅证明产品行为和隔离边界。RV-1 在最终 split tree 上实际完成 OS worker 停止与重启；RV-3 的 managed worker stop/restart 仍受当前 runner sandbox 的 detached PID 信号权限限制，不能据此宣称该场景通过。RV-3 的生产 UI 管理流证据早于模块拆分，当前树只重跑了 store/API 回归；`just e2e tests/console-loop-memory.spec.ts` 指定文件在当前检出不存在，既有生产 Next.js 静态产物 + FastAPI + Playwright Chromium 操作不等同于最终树上的完整 UI 重跑。
