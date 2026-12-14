## 人审导航 / Human Review Navigation

本需求没有界面或主演示画面。请按以下顺序查看候选调用、干扰证据和真实入口记录。rv-1 已覆盖隔离 `kc run`；rv-2/rv-3 仍是 use-case / 分类层证据，不是 PRD 要求的 daemon 与有效决定真实入口验收。

| 顺序 | 本地证据 | 打开命令 | 观察结果 | 已核对 |
|---|---|---|---|---|
| 真实 CLI 候选切换（rv-1） | `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-1-real-cli.txt` | `cat tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-1-real-cli.txt` | mcode 一次后 codex 一次；新 SQLite 连接读回一条额度失败；备用候选保留并完成已有工作 | 执行输出与断言通过，待独立 verifier |
| 候选切换与末位次数（rv-2） | `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-2-supervisor-quota-exit.txt` | `cat tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-2-supervisor-quota-exit.txt` | 基线调用 6 次；当前调用 kimi 1 次、claude 1 次；摘要给出末位 1 次、全链 2 次 | 已核对 use-case 输出与脚本断言 |
| 干扰文本与真实错误（rv-3） | `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-3-noise-boundary.txt` | `cat tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-3-noise-boundary.txt` | 当前分类识别真实 mcode 额度异常，排除工具引用和裸 2056 | 已核对输出与脚本断言 |
| 分类基线对照（rv-1） | `tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-1-mcode-classification.txt` | `cat tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota/rv-1-mcode-classification.txt` | 基线漏判、当前分类器命中 | 已核对输出与脚本断言 |

### 真实入口验收阻塞

rv-1 的真实 CLI 通过隔离 Git/SQLite 和新进程读取验证，尚待独立 verifier 复核。rv-2 未覆盖 PRD 要求的真实 daemon、零切换预算、普通崩溃对照与 PR 状态读回；rv-3 未覆盖真实 Issue 2056 流程、有效监督决定与发布后监督。故 rv-2/rv-3 及相应行为项仍保持未完成，不把 use-case 探针当作真实入口通过。

### 常规验证

- 定向测试：`266 passed`。
- 本地核心档：此前实际运行 `88 passed, 91 deselected`（lint 通过）；本轮 `just test` 因当前分支与有效 test flag 匹配而按仓库规则跳过。
- `kc evidence check --evidence tasks/evidence/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota --worktree .`：manifest 三项命令均通过（3/3）。
- `just lint --full`：通过。
- `just ci-local`：通过 uv lock、Alembic 单 head 与 1000 非空行门禁。
- `uv run mkdocs build --strict`：构建成功；MkDocs 提示仓库已有原型页未列入 nav。
- `git diff --check`：通过。
