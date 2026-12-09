# Verification Plan

- PRD: `tasks/pending/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md`
- Worktree head during validation: `07d80721630a2694e57eb9c0a1842a4b7da220eb` (implementation working tree present; runner will commit).
- Evidence directory: `tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/`.
- Raw CLI/API outputs and screenshots are local-only under ignored evidence/fixture paths. Markdown evidence reports are tracked.

## Oracle commands and observations

- `rv-1`: isolated `KEDACODE_CONFIG=.agent-runner/rv-fixture/config.toml`; run `kc workflow apply --create`, `validate`, `show`, and `list`; inspect production Console route `/app/repositories/lifecycle/`. Screenshot records the agent → command → human wait graph and bounded rework edge.
- `rv-2`: run `video-pipeline` through the CLI using a local executable fixture for the `agent.lifecycle` boundary and real local FFmpeg for `tool.command`; submit CLI rework with feedback; inspect persisted output and artifact path; approve through HTTP API; start a fresh CLI process and confirm `succeeded` plus `issue_number: null`. Verify output with ffprobe and inspect Console read-only outputs. No external model call is enabled.
- `rv-3`: execute `pytest tests/test_workflow_execution.py -q -k tool_command` and inspect failure/timeout outputs and old SQLite row migration assertions; confirm existing delivery workflow remains inspectable.
- `rv-4`: run duplicate `apply --create` and empty argv `apply` through the real CLI; both must exit nonzero with clear validation errors.
- Regression gates: `just test`, `just lint --reuse`, `just lint --full`, `SKIP=check-test-flag uv run --active pre-commit run --all-files --show-diff-on-failure`, `uv run --active mkdocs build --strict`, frontend typecheck/targeted ESLint, and `git diff --check`.

## Frontend presentation

Console captures are from the production page route `/app/repositories/lifecycle/` on macOS using an isolated fixture configuration. They are not component previews. The page is read-only for human review responses; no response form is claimed.
