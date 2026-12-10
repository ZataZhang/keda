# Verifier Report — `kc events` NDJSON + Cursor

Status: BLOCKED — no independent verifier entry is available in this execution. Executor-side evidence is recorded below and is not promoted to an independent PASS.

## Executor evidence

- Real CLI multi-page SQLite contract: `rv-events-contract.txt` (10 events from invocation, lifecycle and audit sources; 5-row pages; cursor continuation; unique IDs and UTC ordering asserted).
- Real CLI default-follow contract: `rv-events-follow.txt` (`--follow --max-events 1 --timeout 5`, default interval, follower started before ledger creation, independent writer, under-2s output, idle timeout).
- Real TTY, corrupt ledger, legacy schema, and filtering evidence: `rv-events-filter-and-edge.txt`.
- Focused tests: `uv run pytest --no-testmon tests/unit/test_fact_events.py tests/integration/test_cli_events.py -q` (11 passed before the final follow fixture adjustment; follow-only rerun passed after adjustment).
- `just lint --full` passed with `SKIP=check-test-flag` because the existing local test flag referenced the pre-repair tree. `SKIP=check-test-flag just test` passed (3 testmon-selected tests); focused event tests were run separately.
- `tests/test_agent_runner_run_once.py::test_run_once_git_mv_prd_before_commit` passed.

## Blocker and follow-up

The runner-owned independent verifier gate cannot be performed by the executor in this session. Run an independent verification against the final tree, update this report and the archived PRD acceptance checklist, then change the PRD banner to `🧍 待人工验收` only after a PASS. Do not treat executor evidence as independent verification.
