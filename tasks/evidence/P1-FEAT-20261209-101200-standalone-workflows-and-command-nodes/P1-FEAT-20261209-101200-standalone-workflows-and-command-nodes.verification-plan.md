# Verification Plan

- PRD: `tasks/archive/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md`.
- Executor candidate: base HEAD `5372b04bcfc17a3d6c1834561b9d0e90a88e670d`, base tree `ee0579d0c0aec1d15cd204c4622eff916386d8cc`, plus uncommitted repair. The `git diff --binary HEAD -- src tests docs` SHA-256 recorded by the replay is `f6af417794f3b19d44dc142d9623b6204b1d0c7dc098728135995a3500e9aa08`; this is not a Git tree or final verifier identity.
- Raw logs, browser screenshots, the video and replay scripts are ignored by Git and must be published by the runner to the evidence branch. The tracked Markdown reports alone are not sufficient.

## Reproducible oracles

From the repository root, with project `.venv`, Git, FFmpeg and ffprobe installed:

```sh
.venv/bin/python tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/scripts/rv-repair-replay.py
.venv/bin/python tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/scripts/rv-3-repair-cli.py
uv run pytest --no-testmon -v -s \
  tests/test_workflow_cli_recovery.py::test_cli_failure_branch_and_terminal_exit_are_persisted \
  tests/test_workflow_execution.py::test_old_workflow_run_table_migrates_without_losing_issue_history \
  tests/test_workflow_execution.py::test_tool_command_timeout_is_recorded_as_failure
```

The first script creates a fresh isolated repository and SQLite history, configures a local Agent executable that asserts receipt of the trigger topic, creates and validates the workflow through real CLI processes, executes real FFmpeg, submits rework through the CLI and approval through the production HTTP router via FastAPI `TestClient`, verifies ffprobe, queries from a new CLI process, and checks negative create/argv cases. The second records real CLI JSON and stderr for nonzero and timeout failure edges, as well as terminal CLI exit 1 and fresh-process reads. It consumes the first script's metadata. No external model or GitHub call is needed; FFmpeg/ffprobe are discovered on PATH.

For Console evidence, serve the same fixture using the `config` value in `rv-repair-metadata.json` (`KEDACODE_CONFIG=<config> PYTHONPATH="$PWD/src" .venv/bin/kc console --port 18555 --no-browser`), open `http://127.0.0.1:18555/app/repositories/lifecycle/` with `kc browser open`, then run `scripts/rv-browser-capture.py`. It uses documented `kc browser` actions to select the fixture repository, graph and recorded run, and captures the graph, run header, rework output and regenerated artifact. `rv-repair-console-trace.json` contains the interaction and snapshots. Stop the fixture server afterward.

- `rv-1`: CLI create/validate/show/list and production Console graph.
- `rv-2`: local Agent stub, real FFmpeg and ffprobe, CLI rework, HTTP router approval, fresh CLI persisted state, and production Console run details. The HTTP test uses `TestClient`, not a live network request; the Console is a real local HTTP server.
- `rv-3`: real CLI nonzero/timeout failure branches, terminal exit, fresh process records, and the historical `delivery` SQLite migration test.
- `rv-4`: real CLI duplicate creation exits 5 and empty argv exits 2.

## Final-tree and publication gate

The runner must commit the repair, rerun the oracles and required `just test` / full lint gates on the clean final commit/tree, capture or bind fresh Console evidence, publish all raw files and replay scripts, update the PR's stale repair status, and execute and publish the independent verifier verdict. `prd-auto-merge` is absent; the provisional independent review is not that final verdict. Human confirmation remains open.

This repair worker did not run `just test` or `just lint --full`: their `quality_effective_tree` invokes prohibited `git add` and writes Git metadata outside this worktree. The permitted equivalent checks and their results are listed in the evidence report.
