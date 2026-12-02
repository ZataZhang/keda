# Verification Plan

- Canonical PRD: `tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md` (runner-archived; not moved by executor)
- Worktree: `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-474`
- Starting HEAD: `d94e0fd0171741411bfa9a27467e306e193eb2f8`
- Delivery identity: this validation replay ran on clean `HEAD f99bf2f8e8a43241c8045ce8996afe8f1d19aac4` (tree `54f5f2e0cbf545aeeb6d38457948f2973d97a963`). The runner verifier must bind its verdict and artifact hashes to this committed tree.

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
| Focused regression | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run pytest tests/backend/test_cli_run_progress.py tests/backend/test_draft_pr_summary_and_anchor.py tests/backend/test_workflow_publish_pr_tool.py tests/test_kedacode_operator_skill.py -q --no-testmon` | Re-executed on `HEAD f99bf2f8`: exit 0, 35 passed in 0.73 seconds. |
| Core regression | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache just test` | The prior executed run on `HEAD f99bf2f8` passed 68 tests with 73 deselected in 1.19 seconds. This turn's invocation confirmed the full-lint marker for the same HEAD and correctly skipped redundant tests. |
| Full regression | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just test all` | Previous full-suite run on the earlier committed tree: 5,859 passed, 3 skipped in 619 seconds. Not repeated for this recovery-phase routing follow-up; the latest `just test`, focused regression, and real RV-1 CLI all pass. |
| Full lint | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache just lint --full` | The latest `just test` confirmed the full-lint marker is valid for `HEAD f99bf2f8`; its earlier full execution passed. |
| Reuse diagnostics | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache just lint --reuse` | Latest rerun passed: jscpd, Pylint duplicate-code, architecture, guideline consistency and file-size checks. |
| Architecture | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run python hooks/shared/check_architecture.py` | Passed; 576 files scanned. |
| Documentation | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache uv run mkdocs build --strict` | Passed. MkDocs reported existing unlisted documentation pages as informational warnings. |
| Evidence manifest | `UV_CACHE_DIR=/private/tmp/issue474-uv-cache kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr` | Replay on `HEAD f99bf2f8` passed 5/5: RV-1 98.7s, RV-2 2.2s, RV-3 2.3s, RV-4 2.4s, RV-5 5.5s, all under the 300-second limit. |
| Patch hygiene | `git diff --check` | Passed after the final report edits. |

## Runner-Owned Verification

The independent verifier has not run. It must inspect committed tree `54f5f2e0cbf545aeeb6d38457948f2973d97a963`, rerun the required evidence commands, check hashes and boundaries, and write its own verdict before the runner archives the PRD. Human-Confirmed items remain with the human. No PR or CI run exists yet because publication is runner-owned.
