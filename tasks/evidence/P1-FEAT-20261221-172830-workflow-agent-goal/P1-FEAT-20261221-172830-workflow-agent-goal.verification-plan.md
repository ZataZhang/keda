# Goal 驱动验证计划

所有场景都从隔离的临时 Git 仓库执行真实 `kc workflow apply --create`、`validate`、`run --json`，再用新进程 `run-show --json` 和只读 SQLite 查询核对持久状态。正向模型调用使用本机已授权的真实 Codex 0.179.0 与 dsh 0.2.2-rc.5，需显式 `KC_GOAL_LIVE=1` 并消耗额度；不预填运行表、不替换产品判断、不使用 TestClient。原始命令输出按 rv 项分别保存，脚本统一位于 `scripts/`。

| 项目 | 正向命令与判别点 | 负控与预期变红 |
| --- | --- | --- |
| rv-1 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv1_managed_live.py`：真实 dsh 首轮只读、第二轮同会话补周报；另运行 `rv1_managed_cancel.py` 证明真实取消。 | 同脚本先运行无 Goal 对照，只有一次 Agent 调用且缺周报；若续传未发生、会话更换、随机值丢失或下游重复则失败。 |
| rv-2 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv2_native_preference.py`：先以显式 managed 证明 Codex 托管可用，再以 auto 验证只选 native，托管调用数为零。 | 显式 managed 对照可成功；auto 若错选 managed，则 `driver` 与调用轨迹立即不符。 |
| rv-3 | `.venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv3_unknown_capability.py`：Kimi 仅声明续传，启动前报 `managed=unknown`，真实调用数为零。 | `KC_RV3_NEGATIVE=1` 使用已验证 dsh，同一零调用断言应失败，保存 `rv-3-negative-control.txt`。 |
| rv-4 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv4_single_call_default.py`：无 Goal 的 dsh 只报计划，只有一次调用、没有 Goal 输出和自动追加。 | `KC_RV4_NEGATIVE=1` 启用 Goal，同一单次断言应失败，保存 `rv-4-negative-control.txt`。 |
| rv-5 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv5_native_missing_outputs.py`：Codex 写周报，另一声明文件保持旧内容；原线程最多纠正一次，仍缺件则失败且不执行下游。 | `KC_RV5_NEGATIVE=1` 只要求周报且真实补齐，同一失败断言应失败，保存 `rv-5-negative-control.txt`。 |

仓库门禁：定向 `pytest --no-testmon`、`just test`、`just lint --full`、`just lint --reuse`、`uv run mkdocs build --strict`、`git diff --check`。结构化 manifest 写好后运行 `kc evidence check --evidence tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal`，复跑正向命令并核对 stdout 断言。最后由独立 Codex 只读审查 PRD、代码差异和逐项证据，保存 verifier-report；执行侧只对已有证据的清单项打勾。
