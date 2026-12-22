# 验证计划

- rv-1 在临时 Git 仓库运行 `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/live.py`，先单次对照，再启用 Goal。通过新进程和本地文件核对是否首轮零工具后完成交付。须本机 Codex 登录并消耗真实额度。
- rv-2 无需登录。运行 `.venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/controlled.py`，逐项检查旧件、补齐、限额、超时与中断。运行 `uv run pytest --no-testmon -q tests/test_workflow_goal.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py tests/test_kedacode_operator_skill.py` 检查配置、权限和兼容性。
- 仓库检查运行 `just test`、`just lint --reuse`、`just lint --full`、`uv run mkdocs build --site-dir "$(mktemp -d)"`。
