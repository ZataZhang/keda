# Human review: Issue #563

- **Decision:** Review and approve the default dependency strategy behavior.
- **Issue:** https://github.com/ZataZhang/keda/issues/563
- **Changed:** One upstream dependency defaults to `stack`; multiple upstream dependencies default to `via-main`; explicit `--sequence` continues to take precedence. Updated CLI option help, the packaged operator skill, and the agent-runner guide.
- **Key files:** `src/backend/core/use_cases/agent_runner_dependencies.py`, `src/backend/core/use_cases/create_issue_from_prd.py`, `src/backend/core/use_cases/create_issue_from_prompt.py`, `src/backend/api/cli_typer_issue.py`, `src/backend/api/cli_parser_setup_commands.py`, `src/backend/api/cli_parsed_commands/issue_dependencies.py`, `tests/test_agent_runner_dependencies.py`, `tests/test_issue_create_from_prompt.py`, `docs/guides/agent-runner.md`, `src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/create-issue.md`.
- **Evidence:** `uv run pytest tests/test_agent_runner_dependencies.py tests/test_issue_create_from_prompt.py tests/test_issue_dependency_update.py -q --no-testmon` — 116 passed. `uv run mkdocs build --strict` — passed. `just test all` — 6191 passed, 3 skipped. `SKIP=check-test-flag uv run pre-commit run --all-files --show-diff-on-failure` — passed. `git diff --check` — passed. Worktree Typer help confirms `--sequence` is optional and documents the default.
- **Unverified:**
- **Next human action:** Review the diff and approve the runner commit request.
- **Issue closing condition:** Close #563 when the change is merged.
