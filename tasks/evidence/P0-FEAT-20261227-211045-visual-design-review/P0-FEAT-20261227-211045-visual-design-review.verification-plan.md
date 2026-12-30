# Verification Plan — Issue #794

## Scope and authority

Canonical PRD: `tasks/pending/P0-FEAT-20261227-211045-visual-design-review.md`. Section 8 has no dependencies. Section 1/2 interpretation and human decision boxes remain owned by the demand owner and unchecked.

## Implemented boundary

The production verifier and final verification paths call `check_visual_review_scope`. It checks committed frontend changes against `frontend_paths`. With no trusted image-read receipt path, the scope check now writes task-local `visual-review.json` (`schema_version: 1`, candidate SHA, `INCONCLUSIVE`, empty receipts and reason). `report` continues; `required` raises `VerifierUnavailableError`; `off` returns without writing a report. Evidence: `rv-3-scope-required.txt` and `rv-4-scope-off.txt`. The pure decision kernel tests are recorded in `rv-1-kernel-contract.txt` and `rv-2-kernel-contract.txt` and do not prove production visual review behavior.

## Current validation

- `just test`: exit 0, lint passed, 140 local quick tests passed.
- `uv run mkdocs build --strict`: exit 0; existing unlisted prototype INFO messages remain.
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json`: exit 0, manifest_errors empty, 4/4 commands passed. This is command replay only; item 1/2 are kernel contracts, item 3/4 prove only required fail-closed and off behavior.
- `uv run pytest -o addopts='' tests/test_run_verifier_agent.py -q -k visual_scope_persists_inconclusive_report_without_read_receipt`: exit 0, all three mode cases passed.

## Remaining acceptance work

No trusted baseline manifest producer, real browser capture, authorized visual adapter/read receipt, production assessment consumption, controlled repair/re-capture loop, or PR evidence presentation is connected. Therefore the PRD's four realistic product negative-control/positive pairs, final-tree provenance probe, and independent verifier review remain open. The deleted hosted GitHub Issue #1 from older evidence is not used as a substitute or current product result.

Next: establish an isolated, cross-machine reproducible Issue transport and connect the existing sidebar browser fixture to that transport; define an authorized image receipt adapter or an explicit fail-closed contract; connect visual assessment to bounded repair and publication consumption; run each §7.6 negative control before its positive case on the final tree. Keep all executor checklist items open until that work is evidenced.
