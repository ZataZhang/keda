# Verification Plan · Issue #798

## Current tree

- Base and HEAD: `18936a28f88c` (`docs(prd): publish P0-FEAT-20261228-032712-cross-repository-dependencies for issue #798`).
- Product files changed: none. Existing worktree material before this recovery contained only local recovery notes.
- Current implementation evidence: `rv-1-url-parser.txt` is a failing cross-repository URL negative control; `rv-2-privacy-surface.txt` and `rv-3-cycle-unknown.txt` record relevant source paths and explicit unrun controls.

## Delivery dependency reconciliation

PRD §8 declares `Depends on tasks/issues: none`, `Gate type: none`, `Sequence: via-main`. No code or repository evidence establishes an external upstream task dependency. GitHub sandbox credentials/service availability are unknown and are validation environment conditions, not a known delivery dependency.

## Acceptance evidence status

| Item | Scope | Current evidence | Result |
|---|---|---|---|
| 1 / rv-1 | Same-number cross-repository merged and accepted edges | Parser negative control fails; model/evaluator still carry local numbers | FAIL; product behavior absent |
| 2 / rv-2 | Restricted source privacy, missing binding and recovery | Relevant marker/evaluation/projection source inventory | INCONCLUSIVE; real isolated publication and permission switch not run |
| 3 / rv-3 | Cross-repository cycle rejection, unknown/rate-limit wait and legacy concurrency | Existing 97 local dependency tests pass; a repo-local PRD graph cycle detector exists, while the Issue evaluator has no cross-repository graph | INCONCLUSIVE; PRD negative control not run |

## Remaining executable sequence

1. Implement the full declaration and evaluation contract across actual create/edit/queue/start paths, with backward compatibility and privacy-safe local binding.
2. Add reusable isolated alpha/beta/gamma fixtures and execute each PRD negative control before its corresponding green real-entry flow.
3. Capture Console list, topology, detail, narrow viewport, and restricted state from the production route. Pair those captures with the target prototype asset and identify the validation tier.
4. Recollect all evidence after the last relevant code change. Run `just test` and `uv run mkdocs build --strict`; then request the independent verifier.

## Checks run in this recovery

- `uv run pytest tests/test_agent_runner_dependencies.py tests/test_backlog_dependencies.py tests/test_issue_dependency_update.py -q` — 97 passed in 14.11s. Existing local dependency coverage only.
- `uv run mkdocs build --strict` — exit 0. MkDocs emitted its existing informational notices for unnavlisted prototype source files and one unresolved guide anchor; build completed.
- `uv run python /Users/zata/.codex/skills/prd/scripts/check_prd_structure.py tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` — PRD structure OK (not acceptance).
- `uv run python hooks/shared/check_prd_acceptance_checklist.py tasks/pending/P0-FEAT-20261228-032712-cross-repository-dependencies.md` — exit 0; blocked banner agrees with open executor-owned items. This is checklist consistency only, not product verification.
- `uv run python -m json.tool tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies/evidence.json` — exit 0; manifest is valid JSON.

No Acceptance Checklist item is marked complete by this plan.
