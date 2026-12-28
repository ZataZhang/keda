# Verification Plan · Issue #798

## Current tree

- Current HEAD at recovery: `ff85ebc37b5233f108686968e082a2ea48a8bd3a`, a WIP checkpoint whose parent `18936a28f88c` published the Issue #798 PRD.
- Product-source change: unsupported GitHub Issue URL markers are retained as unsupported references, evaluate to a generic blocker, and do not expose their URL in the waiting comment. This is a fail-closed compatibility guard, not cross-repository dependency implementation.
- `rv-1-url-parser.txt` records the new regression red on the old behavior and green on the guard. `rv-1-parser-baseline.txt` records legacy local `#17` parsing. Full rv-1 remains open.
- `rv-2-privacy-surface.txt` and `rv-2-source-scan.txt` record inspected source boundaries and the narrow comment-redaction test, not a full privacy pass.
- `rv-3-cycle-unknown.txt` records 98 dependency tests passing after the guard; cross-repository cycle/rate-limit/slot behavior remains unimplemented and untested.

## Delivery dependency reconciliation

PRD §8 declares `Depends on tasks/issues: none`, `Gate type: none`, `Sequence: via-main`. `rv-2-delivery-dependencies.txt` records the current HEAD, recent history, worktree state and this PRD section. No repository evidence establishes an external upstream task dependency. GitHub sandbox credentials/service availability remain unknown validation conditions, not a known delivery dependency. The corresponding executor checklist item is checked; this is not product acceptance.

## Acceptance evidence status

| Item | Scope | Current evidence | Result |
|---|---|---|---|
| 1 / rv-1 | Same-number cross-repository merged and accepted edges | `rv-1-url-parser.txt` proves the ignore-to-block safety regression; `rv-1-parser-baseline.txt` confirms legacy local parsing | INCOMPLETE; safety guard green, cross-repository identity and merged/accepted flow absent |
| 2 / rv-2 | Restricted source privacy, missing binding and recovery | `rv-2-privacy-surface.txt` plus source inventory, local registry read and strict docs build; live isolation control unavailable | INCONCLUSIVE; no privacy behavior claim |
| 3 / rv-3 | Cross-repository cycle rejection, unknown/rate-limit wait and legacy concurrency | `rv-3-cycle-unknown.txt`: 97 existing local dependency tests pass with `--no-testmon`; cross-repository controls unavailable | INCONCLUSIVE; compatibility only |

## Remaining executable sequence

1. Implement the full declaration and evaluation contract across actual create/edit/queue/start paths, with backward compatibility and privacy-safe local binding. The Issue authorization is active; PRD §8 declares no upstream dependency. This recovery only delivered the fail-closed guard.
2. Add reusable isolated alpha/beta/gamma fixtures and execute each PRD negative control before its corresponding green real-entry flow.
3. Capture Console list, topology, detail, narrow viewport, and restricted state from the production route. Pair those captures with the target prototype asset and identify the validation tier.
4. Recollect all evidence after the last relevant code change. Run `just test` and `uv run mkdocs build --strict`; then request the independent verifier.

## Checks run in this recovery

- rv-1 regression on the previous implementation: **exit 1**, URL marker parsed as `None`; after the fail-closed guard the same test passed and confirmed generic waiting without URL disclosure. See `rv-1-url-parser.txt`.
- `uv run pytest tests/test_agent_runner_dependencies.py tests/test_backlog_dependencies.py tests/test_issue_dependency_update.py -q` — **97 deselected** due to the active pytest selection configuration; this was not counted as a test pass.
- `uv run pytest --no-testmon tests/test_agent_runner_dependencies.py tests/test_backlog_dependencies.py tests/test_issue_dependency_update.py -q` — **98 passed in 11.09s**, including the fail-closed guard; not full cross-repository acceptance.
- `just test` — **161 passed** after full lint; the final invocation reused the matching current-tree result.
- `just lint --reuse` — jscpd, Pylint duplicate-code, architecture, guideline consistency and max-file-lines checks passed.
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` — **3/3 manifest commands passed**. This confirms the listed commands and file references run; it does not change the documented INCOMPLETE / INCONCLUSIVE RV target outcomes.
- `uv run mkdocs build --strict` — exit 0. MkDocs emitted its existing informational notices for unnavlisted prototype source files and one unresolved guide anchor; build completed.
- `kc registry list --json` — exit 0; local registry is readable and lists multiple repositories. This does not establish cross-repository GitHub credentials or sandbox access.
- `uv run python /Users/zata/.codex/skills/prd/scripts/check_prd_structure.py tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` — PRD structure OK (not acceptance).
- `uv run python hooks/shared/check_prd_acceptance_checklist.py tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` — exit 0; blocked banner agrees with open executor-owned items. This is checklist consistency only, not product verification.
- `uv run python -m json.tool tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/evidence.json` — exit 0; manifest is valid JSON.
- A manifest integrity check verified three positive integer item numbers, required evidence fields, basename-only evidence references, naming convention and file existence.

No Acceptance Checklist item is marked complete by this plan.
