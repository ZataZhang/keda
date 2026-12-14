# 验证计划：执行器明确报出额度耗尽时停止原地重试

## 范围与状态

PRD 定义三个必选 R2 真实入口 oracle。当前提供基线 red / 修复 green 的 use-case 层证据，但尚未执行隔离 Git + SQLite + 受控 gh 的 `kc run` / `kc daemon run` 场景，因此三个真实入口验收项均保持未完成。

## Oracle 计划

| 条目 | 必须经过的生产入口 | 本轮已执行 | 未满足项 |
|---|---|---|---|
| rv-1 | `kc run` → 子进程捕获 → 分类 → 候选链 → 尝试账本；新进程读回 | 基线分类负控与隔离真实 `kc run`：mcode 1 次、codex 1 次，新进程读回一条 `provider_capacity` 记录并核对工作保留 | 需 verifier 独立复核；真实 GitHub / 模型未调用（受控 gh 与外部执行器） |
| rv-2 | `kc daemon run` → PR 监督轮询 → 候选崩溃循环 → 诊断；独立读回 | `rv2_supervisor_probe.py`：生产监督 use case 基线与当前调用序列对照 | 真实 daemon、零切换预算、普通崩溃成功对照、PR 状态与 SQLite 读回 |
| rv-3 | `kc run --issue 2056` → 工具输出渲染 → 普通重试 → 发布 → 有效监督决定 | `rv3_noise_probe.py`：真实错误、工具引用与裸编号的生产分类函数对照 | 真实 CLI / 发布 / 监督路径及新进程读回 |

## 可复现命令

每条 oracle 的 `command`、逐项负控、预期失败形状、stdout 断言和单独输出文件见同目录 `evidence.json`。rv-1 执行 `kc run`，rv-2/rv-3 仍是 use-case 与分类边界探针；所有脚本位于 `scripts/`，不属于代码交付。

## 通用验证

- `uv run pytest -o addopts= -q tests/test_agent_runner_failure.py tests/test_agent_runner_orchestrate.py tests/test_pr_supervisor.py tests/test_run_verifier_agent.py tests/test_runtime_failure_diagnosis.py`
- `just test`
- `just ci-local`
- `uv run mkdocs build --strict`
