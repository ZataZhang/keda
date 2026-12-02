# Verification Plan

- Canonical PRD: `tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md` (runner-archived; not moved by executor)
- Worktree: designated Issue #474 worktree for this repository.
- Starting HEAD: `d94e0fd0171741411bfa9a27467e306e193eb2f8`
- Final delivery identity: clean `HEAD 65e09404b1919de7aa899084d2dbaec50cdc890c` (Git tree `15c1a779e887500f0ac56edc0a8b2f12afa2f8cb`). Record-excluded `verified_tree_sha`: `e8bdfef7bd64070b8947821a958826baa97e9ded`.

## Realistic Validation

Each item was executed through its PRD real entry point. The command includes the negative control first and the repaired behavior second. The standalone output file contains only that item.

| Item | Reproducible command | Evidence | Result |
|---|---|---|---|
| rv-1 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv1_progress_cli_capture.py` | `rv-1-progress-cli.txt` | Real `kc run --progress`; the no-delay recovery oracle turns red for the missing 30-second fix heartbeat, then the normal run passes with implementation/fix heartbeats, `schema_version: 1`, recovery detail, and a terminal next action. |
| rv-2 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv2_capture.py` | `rv-2-summary-consume.txt` | Real Git worktree and `create_draft_pr`; without the summary, the generator call and missing-body assertion make the negative oracle red; then the summary path publishes with zero calls and clean Git status. |
| rv-3 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv3_capture.py` | `rv-3-anchor-relax.txt` | Strict anchor validation makes the negative oracle red and drops the AI body; missing-anchor and lowercase `fixes` bodies pass after repair. |
| rv-4 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv4_capture.py` | `rv-4-missing-summary-fallback.txt` | Injected GitHub create failure makes the negative oracle red; a genuinely absent summary with generation disabled publishes deterministic content and a closing anchor. |
| rv-5 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv5_capture.py` | `rv-5-publish-pr-tool.txt` | A legacy generator injection is detected; real workflow service, SQLite store and Git publish with zero generator calls and reuse the created PR after an unknown result. |

The structured manifest is `evidence.json`. It uses integer item numbers and filename-only `evidence_files`. No `stdout_assertions` are declared. All five capture and fault-injection scripts are under `scripts/` and are ignored from the code diff.

## Repository Gates

| Gate | Command | Result |
|---|---|---|
| Focused regression | `uv run pytest tests/backend/test_cli_run_progress.py tests/backend/test_draft_pr_summary_and_anchor.py tests/backend/test_workflow_publish_pr_tool.py tests/test_kedacode_operator_skill.py tests/test_agent_runner_feedback.py tests/test_generated_content.py -q --no-testmon` | Final independent replay on `HEAD 65e09404`: exit 0, 121 passed. |
| Core regression | `CI=1 just test` | Full lint passed; pytest-testmon collected 0 items. This command is not counted as test evidence; the six-file focused suite above provides nonzero coverage. |
| Full regression | `just test all` | Earlier full suite on a pre-repair tree: 5,859 passed, 3 skipped in 619 seconds. Not repeated; this result is historical and does not bind to the final repair tree. |
| Full lint | `SKIP=check-test-flag uv run pre-commit run --all-files --show-diff-on-failure` | All configured hooks passed on the final source and documentation changes. |
| Reuse diagnostics | `just lint --reuse` | Passed: jscpd, Pylint duplicate-code, architecture, guideline consistency, and max-file-lines. |
| Architecture | `uv run python hooks/shared/check_architecture.py` | Independent final check passed; 576 files scanned. |
| Documentation | `uv run mkdocs build --strict --site-dir "$TMPDIR/issue474-final-site"` | Independent final check passed. Existing unlisted pages were informational warnings. |
| Evidence manifest | `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr --output json` | Independent final replay on `HEAD 65e09404` passed 5/5: RV-1 107.3s; RV-2 through RV-5 each under 3s; all under the 300-second limit. |
| Patch hygiene | `git diff --check` | Passed; final tracked worktree was clean. |

## Independent Verification And Runner Handoff

- Independent verifier: `PASS` on commit `65e09404b1919de7aa899084d2dbaec50cdc890c`, Git tree `15c1a779e887500f0ac56edc0a8b2f12afa2f8cb`, and record-excluded tree `e8bdfef7bd64070b8947821a958826baa97e9ded`.
- Evidence manifest SHA-256: `bd54bdb00d7c53c23a7ceb6042ceddf2426fb5179b282df1a2db59de303f5b69`. Raw output SHA-256 values are recorded in the evidence report.
- The verifier confirmed the title-annotation body-preservation regression and the `run.finished.phase=complete` documentation example.
- Runner handoff remains unavailable in this restricted execution environment: `kc blocked-continue --issue 474 --repo "$PWD"` failed before starting with `unable to open database file`. No remote push, PR/CI update, or GitHub label transition was performed. Resume the runner operation in an environment that can open its local state database; keep the three Human-Confirmed items unchecked.
