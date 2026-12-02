# Verification Plan

- Canonical PRD: `tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md` (runner-archived; not moved by executor)
- Worktree: `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-474`
- Starting HEAD: `d94e0fd0171741411bfa9a27467e306e193eb2f8`
- Delivery identity: the worktree has not been committed; the runner must bind verifier results and raw artifact hashes to the final committed tree.

## Realistic Validation

Each item was executed through its PRD real entry point. The command includes the negative control first and the repaired behavior second. The standalone output file contains only that item.

| Item | Reproducible command | Evidence | Result |
|---|---|---|---|
| rv-1 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv1_progress_cli_capture.py` | `rv-1-progress-cli.txt` | Real `kc run --progress`; the no-delay recovery oracle turns red for the missing 30-second fix heartbeat, then the normal run passes with implementation/fix heartbeats, `schema_version: 1`, recovery detail, and a terminal next action. |
| rv-2 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv2_summary_publish_oracle.py` | `rv-2-summary-consume.txt` | Real Git worktree and `create_draft_pr`; summary consumption bypassed makes the generator run, then the summary path publishes with zero calls and clean Git status. |
| rv-3 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv3_anchor_oracle.py` | `rv-3-anchor-relax.txt` | Strict anchor validation makes the oracle red and drops the AI body; missing-anchor and lowercase `fixes` bodies pass after repair. |
| rv-4 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv4_summary_fallback_oracle.py` | `rv-4-summary-missing-fallback.txt` | Injected GitHub create failure makes the oracle red; a genuinely absent summary with generation disabled publishes deterministic content and a closing anchor. |
| rv-5 | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv5_capture.py` | `rv-5-publish-pr-tool.txt` | A legacy generator injection is detected; real workflow service, SQLite store and Git publish with zero generator calls and reuse the created PR after an unknown result. |

The structured manifest is `evidence.json`. It uses integer item numbers and filename-only `evidence_files`. No `stdout_assertions` are declared. All five capture and fault-injection scripts are under `scripts/` and are ignored from the code diff.

## Repository Gates

| Gate | Command | Result |
|---|---|---|
| Focused regression | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run pytest tests/backend/test_cli_run_progress.py tests/backend/test_draft_pr_summary_and_anchor.py tests/backend/test_workflow_publish_pr_tool.py tests/test_kedacode_operator_skill.py -q --no-testmon` | Latest exact PRD command: 35 passed. |
| Core regression | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache just test` | Latest run: full lint passed; 2,356 passed, 1,500 deselected in 195.25 seconds. |
| Full regression | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just test all` | Previous full-suite run on the earlier committed tree: 5,859 passed, 3 skipped in 619 seconds. Not repeated for this recovery-phase routing follow-up; the latest `just test`, focused regression, and real RV-1 CLI all pass. |
| Full lint | Included in latest `just test` run | Passed before the test suite started. |
| Reuse diagnostics | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache just lint --reuse` | Latest rerun passed: jscpd, Pylint duplicate-code, architecture, guideline consistency and file-size checks. |
| Architecture | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python hooks/shared/check_architecture.py` | Passed; 576 files scanned. |
| Documentation | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run mkdocs build --strict` | Passed. MkDocs reported existing unlisted documentation pages as informational warnings. |
| Evidence manifest | `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr` | Latest replay passed 5/5; RV-1 took 84.7 seconds and all other items finished under 2 seconds, within the 300-second per-command limit. |
| Patch hygiene | `git diff --check` | Passed after the final report edits. |

## Runner-Owned Verification

The independent verifier has not run. It must inspect the final committed tree, rerun the required evidence commands, check hashes and boundaries, and write its own verdict before the runner archives the PRD. Human-Confirmed items remain with the human. No PR or CI run exists yet because publication is runner-owned.
