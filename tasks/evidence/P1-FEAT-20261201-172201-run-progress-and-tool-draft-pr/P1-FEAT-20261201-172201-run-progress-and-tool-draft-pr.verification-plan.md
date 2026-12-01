# Verification Plan

- Canonical PRD: `tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md` (runner-archived; not moved by executor)
- Worktree: `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-474`
- Starting HEAD: `d94e0fd0171741411bfa9a27467e306e193eb2f8`
- Delivery identity: the worktree has not been committed; the runner must bind verifier results and raw artifact hashes to the final committed tree.

## Realistic Validation

Each item was executed through its PRD real entry point. The command includes the negative control first and the repaired behavior second. The standalone output file contains only that item.

| Item | Reproducible command | Evidence | Result |
|---|---|---|---|
| rv-1 | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 PYTHONPATH=src uv run --no-sync python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv1_progress_cli.py` | `rv-1-progress-cli.txt` | Real `kc run --progress`; lifecycle suppression makes the event oracle red, then normal CLI run passes with phases, heartbeat and terminal action. |
| rv-2 | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 PYTHONPATH=src uv run --no-sync python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv2_summary.py` | `rv-2-summary-publication.txt` | Real Git worktree and `create_draft_pr`; suppressing summary consumption calls the generator, then the summary path publishes with zero calls and clean Git status. |
| rv-3 | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 PYTHONPATH=src uv run --no-sync python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv3_anchor.py` | `rv-3-anchor-completion.txt` | Injected strict anchor gate falls back and drops the AI body; missing-anchor and lowercase `fixes` bodies pass after repair. |
| rv-4 | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 PYTHONPATH=src uv run --no-sync python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv4_summary_fallback.py` | `rv-4-missing-summary-fallback.txt` | Injected summary-read failure blocks publication; a genuinely absent summary with generation disabled publishes a deterministic body and closing anchor. |
| rv-5 | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 PYTHONPATH=src uv run --no-sync python tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/scripts/rv5_workflow_publish.py` | `rv-5-workflow-publish.txt` | A legacy generator injection is detected; real workflow service, SQLite store and Git publish with zero generator calls and reuse the created PR after an unknown result. |

The structured manifest is `evidence.json`. It uses integer item numbers and filename-only `evidence_files`. No `stdout_assertions` are declared. All five capture and fault-injection scripts are under `scripts/` and are ignored from the code diff.

## Repository Gates

| Gate | Command | Result |
|---|---|---|
| Focused regression | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 PYTHONPATH=src uv run --no-sync pytest tests/backend/test_cli_run_progress.py tests/backend/test_draft_pr_summary_and_anchor.py tests/backend/test_workflow_publish_pr_tool.py tests/test_agent_runner_feedback.py tests/test_agent_runner_prompt.py tests/test_generated_content.py -q --no-testmon` | Final focused run: 112 passed. |
| Core regression | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just test` | Full run: 708 passed, 1213 deselected. After the final line-count refactor, testmon reran 85 affected tests and all passed (305 deselected); full lint passed and repository markers refreshed. |
| Full regression | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just test all` | First attempt: 5858 passed, 3 skipped; one intermittent untouched viewer guard failed (`highlighted=False`). Reproduced on an isolated `git archive HEAD` baseline snapshot, then passed in isolated and full-suite retries. Final full run: 5859 passed, 3 skipped in 619 seconds. No viewer source or guard test was changed. |
| Full lint | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just lint --full` | Passed after the core test marker was refreshed. |
| Reuse diagnostics | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just lint --reuse` | Final rerun after the line-count fix passed: jscpd, Pylint duplicate-code, architecture, guideline consistency and file-size checks. |
| Architecture | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 uv run python hooks/shared/check_architecture.py` | Passed; 574 files scanned. |
| Documentation | `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 uv run mkdocs build --strict` | Passed. MkDocs reported existing unlisted documentation pages as informational warnings. |
| Evidence manifest | `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr` | Passed; all five manifest commands reexecuted against the final source tree within the 300-second per-command limit. |
| Patch hygiene | `git diff --check` | Passed. |

## Runner-Owned Verification

The independent verifier has not run. It must inspect the final committed tree, rerun the required evidence commands, check hashes and boundaries, and write its own verdict before the runner archives the PRD. Human-Confirmed items remain with the human. No PR or CI run exists yet because publication is runner-owned.
