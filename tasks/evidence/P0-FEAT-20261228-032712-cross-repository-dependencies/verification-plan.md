# Verification Plan · Issue #798

## Current tree

- Current HEAD at recovery: `ff85ebc37b5233f108686968e082a2ea48a8bd3a`, a WIP checkpoint whose parent `18936a28f88c` published the Issue #798 PRD.
- Product-source change: unsupported/malformed GitHub Issue URL markers remain blockers without URL disclosure. Valid public Issue URLs now parse and format into repository-qualified references with per-edge `merged`/`accepted` conditions, but evaluation still blocks them because no repository-qualified read port exists. This is declaration support, not end-to-end cross-repository execution.
- `rv-1-url-parser.txt` records the new regression red on the old behavior and green on the guard. `rv-1-parser-baseline.txt` records legacy local `#17` parsing. Full rv-1 remains open.
- `rv-2-privacy-surface.txt` and `rv-2-source-scan.txt` record inspected source boundaries and the narrow comment-redaction test, not a full privacy pass.
- `rv-3-cycle-unknown.txt` records 98 dependency tests from the earlier guard checkpoint; this recovery reran the suite at 99 passed, saved in the evidence replay output; cross-repository cycle/rate-limit/slot behavior remains unimplemented and untested.
- `rv-1-marker-compat-negative.txt` and `rv-1-marker-compat.txt` record a fresh red/green pair for the legacy `#N` marker parse-result baseline after the parser model gained a fail-closed flag.

## Delivery dependency reconciliation

PRD §8 declares `Depends on tasks/issues: none`, `Gate type: none`, `Sequence: via-main`. `rv-2-delivery-dependencies.txt` records the current HEAD, recent history, worktree state and this PRD section. No repository evidence establishes an external upstream task dependency. GitHub sandbox credentials/service availability remain unknown validation conditions, not a known delivery dependency. The corresponding executor checklist item is checked; this is not product acceptance.

## Acceptance evidence status

| Item | Scope | Current evidence | Result |
|---|---|---|---|
| 1 / rv-1 | Same-number cross-repository merged and accepted edges | `rv-1-url-parser.txt` proves the ignore-to-block safety regression; `rv-1-parser-baseline.txt` confirms legacy local parsing | INCOMPLETE; safety guard green, cross-repository identity and merged/accepted flow absent |
| 2 / rv-2 | Restricted source privacy, missing binding and recovery | `rv-2-privacy-surface.txt` plus source inventory, local registry read and strict docs build; live isolation control unavailable | INCONCLUSIVE; no privacy behavior claim |
| 3 / rv-3 | Cross-repository cycle rejection, unknown/rate-limit wait and legacy concurrency | `rv-3-cycle-unknown.txt`: earlier checkpoint recorded 98 local dependency tests; this recovery reran 99 with `--no-testmon`; cross-repository controls unavailable | INCONCLUSIVE; compatibility only |

The Issue-required `evidence.json` replays all three listed commands successfully (`kc evidence check ...`: 3/3 passed). This result validates only manifest replay and evidence references; it does not change any incomplete / inconclusive RV outcome above. Fresh per-item command output is in `rv-1-manifest-replay.txt`, `rv-2-manifest-replay.txt`, and `rv-3-manifest-replay.txt`.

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
- `CI=1 just test` after the parser model change — first full AST increment reported 6,010 passed, 2 skipped, and one failure in `test_marker_parsers_replay_baseline_semantics[depends-on]`: the baseline did not include the new `has_unsupported_references: false` field. The test was reproduced alone (exit 1), the baseline parse result was updated, and the same test passed. After that fix, `CI=1 just test` ran the repository's documented guard fallback because only `tests/support/marker_compat_baseline.json` changed: **437 passed, 1 skipped, 2 deselected in 120.54s**. This rerun verifies the fallback suite and does not claim the full AST increment was rerun.
- `just lint --reuse` — jscpd, Pylint duplicate-code, architecture, guideline consistency and max-file-lines checks passed.
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` — **3/3 manifest commands passed** after adding the compatibility replay command. This confirms the listed commands and file references run; it does not change the documented INCOMPLETE / INCONCLUSIVE RV target outcomes.
- `uv run mkdocs build --strict` — exit 0. MkDocs emitted its existing informational notices for unnavlisted prototype source files and one unresolved guide anchor; build completed.
- `kc registry list --json` — exit 0; local registry is readable and lists multiple repositories. This does not establish cross-repository GitHub credentials or sandbox access.
- `uv run python /Users/zata/.codex/skills/prd/scripts/check_prd_structure.py tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` — PRD structure OK (not acceptance).
- `uv run python hooks/shared/check_prd_acceptance_checklist.py tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` — exit 0; blocked banner agrees with open executor-owned items. This is checklist consistency only, not product verification.
- `uv run python -m json.tool tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/evidence.json` — exit 0; manifest is valid JSON.
- A manifest integrity check verified three positive integer item numbers, required evidence fields, basename-only evidence references, naming convention and file existence.

No Acceptance Checklist item is marked complete by this plan.


## Recovery attempt 5 update

- Added a failing regression for a malformed GitHub Issue URL path; before the parser fix it returned `None` (exit 1). After retaining any GitHub `/issues/...` marker as unsupported, the focused regression passed. The red and green outputs are item-scoped in `rv-1-malformed-url-negative.txt` and `rv-1-malformed-url.txt`.
- Fresh checks: focused URL tests 2 passed; dependency suite 99 passed; `just test` 162 passed; `just lint --reuse` passed; strict MkDocs build exit 0; evidence manifest replay 3/3 passed; PRD structure, checklist consistency, JSON parse and `git diff --check` passed.
- This remains a safety-guard increment only. Cross-repository identity, merged/accepted proof, private binding/recovery, cycle detection, queue rechecks and Console topology/detail remain unimplemented or unverified.

## Recovery attempt 2 update

- Ran the §7.3 call-site search and saved its command output plus the changed declaration/parser diff in `rv-1-architecture-callgraph.txt`. It confirms the parser is shared by create/publish, runner, daemon, direct-label, resume, and dependency-edit paths, while the domain model and evaluator still use local Issue numbers and current-repository GitHub queries. The Console graph remains single-repository. Architecture Acceptance was checked against the actual call chain and remains open because the required cross-repository behavior is absent.
- `just lint --full` passed on a fresh rerun. The first `CI=1 just test` stopped at a lint precheck exit 1; the standalone lint rerun passed, and the repeated `CI=1 just test` completed the repository guard fallback: 437 passed, 1 skipped, 2 deselected. It is not a full business test run.
- `uv run mkdocs build --strict` exited 0, with the existing unnavlisted prototype and unresolved guide anchor notices. `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` replayed 3/3 commands successfully. That check validates replayability and files, not the stated rv-2/rv-3 behavior; those manifest entries explicitly say their complete negative controls are unavailable and remain invalid for acceptance.
- No cross-repository product path, isolated GitHub scenario, or real Console evidence was added in this recovery. The PRD remains validation-blocked and no Acceptance Checklist item was newly checked.

## Recovery follow-up update

- Added `DependencyReference` and URL marker parse/format support. `rv-1-reference-url-roundtrip.txt` records 11 parser/formatter tests passing, including `accepted`; a cross-repository reference remains a generic blocker in the evaluator.
- The combined dependency and marker replay suite passed 179 tests. `rv-3-current-dependency-suite.txt` records the manifest's current command: 100 existing local dependency tests passed; cross-repository cycle/rate-limit/slot behavior is absent.
- `CI=1 just test` ran the repository guard fallback (437 passed, 1 skipped, 2 deselected); `just lint --full` passed; `uv run mkdocs build --strict` exited 0; evidence manifest replay passed 3/3 commands. These checks do not satisfy the RV oracles.
- Local GitHub CLI authentication status was inspected without using the credentials. A self-contained isolated GitHub sandbox and accepted-review evidence source remain unknown. No external repository was accessed.
- Architecture remains incomplete: owner/repository has not resolved to registry stable identity and authorization; runtime reads, cycle checks, queue/start rechecks, and Console projection are not connected. No checklist item was newly checked.

## Recovery attempt 2 current evidence reconciliation

- Current source check confirms `DependencyReference` exists; it stores GitHub host, owner, repository, Issue number, and `merged` / `accepted` condition. The evaluator still creates an `unsupported` blocker for each cross-repository reference, so this declaration support does not enable delivery.
- Fresh item-scoped commands and outputs: rv-1 declaration parse/format 11 passed (`rv-1-current-declaration-check.txt`); rv-2 generic blocker comment redaction 1 passed (`rv-2-current-redaction-check.txt`); rv-3 current local dependency/backlog/edit tests 100 passed (`rv-3-current-legacy-check.txt`).
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` replayed 3/3 commands successfully. It establishes manifest replayability, not acceptance. rv-2 and rv-3 still lack a complete executable negative control and remain INCONCLUSIVE; rv-1 remains incomplete because no upstream evaluation or one-time scheduling flow exists.
- No complete RV was marked green and no Acceptance Checklist item was newly checked. The PRD remains validation-blocked.

## Recovery attempt 2 · create declaration persistence

- Changed files: `src/backend/core/use_cases/create_issue_from_prd.py`, `src/backend/core/use_cases/delivery_dependency_edit.py`, `tests/test_create_issue_from_prd.py`, `tests/test_issue_dependency_update.py`.
- Behavior checked: sequence override on create keeps a cross-repository reference; marker replacement preserves URL and `accepted`; mixed local and cross-repository declaration keeps both. Negative control removed `references=declaration.references` from marker formatting and failed because the URL disappeared. Green output is the final-tree 4-case targeted run in `rv-1-marker-roundtrip.txt`.
- Current local validation: `just test` 148 passed; strict MkDocs build exit 0; evidence replay 3/3; `git diff --check` and JSON parse passed.
- Scope limit: declaration preservation is not cross-repository release validation. No complete rv-1/2/3 oracle, production Console review, isolated sandbox or independent verifier has passed. Keep all corresponding checklist items open.


## Recovery attempt 3 · claim baseline and fresh final-tree replay

- Read-only GitHub API read at the PRD publication commit returned blob `0796a028a93a05affad57278cccbc9cb12c57fcd`; `git rev-parse 18936a28:tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` returned the same blob. Raw command/output and conclusion are in `rv-1-claim-baseline.txt`. The worktree PRD base blob is different because prior logged Change Log entries are present; the claim baseline is now established.
- Fresh final-tree declaration marker tests: 3 passed (`rv-1-marker-roundtrip.txt`). Fresh existing dependency/backlog/editor suite: 102 passed (`rv-3-current-dependency-suite.txt`). Fresh `just test`: lint passed, 148 passed. `uv run mkdocs build --strict`: exit 0, with unnavlisted prototype and unresolved anchor notices.
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies`: 3/3 passed. This only proves manifest command replay and file references; rv-2/rv-3 complete real-entry negative controls remain unavailable and all three PRD behavior items remain open.
- PRD structure check passed; `git diff --check` passed. The independent verifier is not available in this executor session; `P0-FEAT-20261228-032712-cross-repository-dependencies.verifier-report.md` records INCONCLUSIVE rather than a fabricated verdict.

## Recovery attempt 1 · current claim follow-up

- Claim starts from `f9ea9e0f040313cf748c4b82878534e31dfc0974`; the worktree was clean. The latest commit added malformed condition/query cases to the create-path regression. Existing PRD checklist state was re-read: only §8 Dependency Acceptance is checked; all behavior, architecture, frontend, documentation, validation and delivery items remain open, as does Human-Confirmed.
- The first manifest read used `python` and failed because this environment has no `python` executable. Re-running with `uv run python` succeeded. This was a command selection issue, not a product-test failure.
- `uv run pytest --no-testmon tests/test_create_issue_from_prd.py::test_create_rejects_malformed_structured_issue_url_before_publishing tests/test_create_issue_from_prd.py::test_create_materializes_mixed_prd_dependency_references tests/test_create_issue_from_prd.py::test_create_preserves_repository_marker_when_sequence_is_overridden -q` passed 9 cases after restoration. A temporary condition-parsing mutation made the same command fail: the unknown condition was not rejected before the fake publish call. Outputs: `rv-1-malformed-condition-negative.txt` and `rv-1-malformed-condition.txt`.
- No production source diff remains from the negative-control mutation. This evidence does not satisfy the cross-repository RV oracle: the evaluator still blocks qualified references, and stable identity, authorization, accepted evidence, private bindings, cycles/claim rechecks and Console projection remain absent.
- No executor or human Acceptance Checklist item was newly checked. The PRD banner remains validation-blocked.
