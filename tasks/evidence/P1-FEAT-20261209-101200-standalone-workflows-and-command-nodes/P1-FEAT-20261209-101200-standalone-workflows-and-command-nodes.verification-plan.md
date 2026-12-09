# Verification Plan

- PRD: `tasks/archive/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md`
- Repair base HEAD: `6b436127919905081737ed0a7e6c9385547ed833`; base tree: `e2cbc9a45346e6c118505f1e1fe1506b0fecec29`. Repair files are not yet committed; their content manifest is recorded in the evidence report. Runner must bind and verify the eventual commit/tree.
- Evidence directory: `tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/`.
- Raw CLI/API outputs and screenshots are local-only under ignored evidence/fixture paths. Markdown evidence reports are tracked.

## Oracle commands and observations

- `rv-1`: isolated `KEDACODE_CONFIG=.agent-runner/rv-fixture/config.toml`; run `kc workflow apply --create`, `validate`, `show`, and `list`; inspect production Console route `/app/repositories/lifecycle/`. Screenshot records the agent → command → human wait graph and bounded rework edge.
- `rv-2`: run `video-pipeline` through the CLI using a local executable fixture for the `agent.lifecycle` boundary and real local FFmpeg for `tool.command`; submit CLI rework with feedback; inspect persisted output and artifact path; approve through HTTP API; start a fresh CLI process and confirm `succeeded` plus `issue_number: null`. Verify output with ffprobe and inspect Console read-only outputs. No external model call is enabled.
- `rv-3`: run the following self-contained tests. The first calls the installed `kc` executable in isolated Git repositories and SQLite databases, verifies a nonzero command follows its persisted `failed` edge, and checks stderr/exit codes again from a new CLI process. The migration test compares every column of historical `delivery` run, node and attempt rows and checks foreign keys and repeated initialization. The timeout test executes a real local process.

  ```sh
  uv run pytest --no-testmon -v -s \
    tests/test_workflow_cli_recovery.py::test_cli_failure_branch_and_terminal_exit_are_persisted \
    tests/test_workflow_execution.py::test_old_workflow_run_table_migrates_without_losing_issue_history \
    tests/test_workflow_execution.py::test_tool_command_timeout_is_recorded_as_failure
  ```
- `rv-4`: run duplicate `apply --create` and empty argv `apply` through the real CLI; both must exit nonzero with clear validation errors.
- Repair checks: `just lint --reuse`; full and untracked-file pre-commit checks with `archive-tasks,check-test-flag` skipped because those hooks can stage changes or require the Git metadata flag; targeted workflow, environment, operator-skill and delivery tests; `mkdocs build --strict`; and `git diff --check`. The prescribed `just test` and `just lint --full` invoke `git add` through `quality_effective_tree` and write outside this worktree, contrary to this repair's rules; runner must execute them after handoff.
- Final gate: after committing, the runner must rerun the applicable oracles and repository gates, bind the commit and tree to the evidence, and publish an independent verifier verdict. No `prd-auto-merge` authorization is present.

## Frontend presentation

Console captures are from the production page route `/app/repositories/lifecycle/` on macOS using an isolated fixture configuration. They are not component previews. The page is read-only for human review responses; no response form is claimed.
