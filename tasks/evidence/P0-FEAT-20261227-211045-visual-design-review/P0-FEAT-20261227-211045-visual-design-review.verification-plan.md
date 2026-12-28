# Verification Plan — Issue #794

## Scope and authority

Canonical PRD: `tasks/pending/P0-FEAT-20261227-211045-visual-design-review.md`, source snapshot `8d6e9bb926d41ab0f7bd9dbbe338ebc3b5feae7d`. Recovery snapshot HEAD is `e87611f108fe8daa23d5c4c0439757b96e7ffb1a`. This turn did not fetch or re-resolve remote refs; historical main relationship claims are not fresh evidence.

PRD §1 Interpretation and §2 decision confirmations remain unchecked and belong to the demand owner. §8 declares no delivery dependency. The current worktree has no product implementation. `KEDACODE_CONFIG` is a supported registry override, so isolated registry configuration can be held inside the worktree; this turn did not create a complete isolated Issue source, browser app, or controlled Agent CLI. A distinct unresolved capability question is whether an authorized verifier can provide trusted evidence that image bytes were delivered/read. Current verifier prompts pass artifact paths and ask the Agent to self-report modality.

## Repository boundary inspection

`ensure_frontend_visual_evidence` checks that changed frontend paths have at least one image/video file. It does not read paired design/implementation images, emit per-state findings, separate fidelity from quality, track rounds, or invalidate conclusions by candidate tree. `run_verifier_agent.py` loads structured evidence and allows the Agent to inspect artifacts natively, but there is no trusted image-read receipt. `verifier_led_repair.py` and publication flow provide generic repair and SHA freshness boundaries; no visual verdict integration is present. See `rv-1-boundary-inspection.txt`; it is source evidence only, not product acceptance evidence.

## Required realistic checks

- In a temporary directory, a minimal registry config selected with `KEDACODE_CONFIG` made `kc registry list --json` exit 0 and return only `visual-fixture`; the temporary config was removed automatically.
- With that isolated config, `kc run --repo-id visual-fixture --issue 1` exited 3 after attempting GitHub retrieval: Issue #1 is deleted (HTTP 410). This is later than the prior registry lookup failure, but still before any product visual scenario.
- `rv-1-review.txt` and `rv-6-fixture-registration.txt` record this probe. rv-2 through rv-4 remain unexecuted; none has a product negative-control/green pair.
- The manifest command creates the minimal registry config inside this worktree evidence directory, points `KEDACODE_CONFIG` to it, then removes it after the real entry returns. It has no `stdout_assertions`.
- The fresh `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json` run reports `manifest_errors: []`, 0/4 passed and 4/4 failed. Every command gets past registry loading and exits 3 because GitHub Issue #1 returns HTTP 410. This is an external-entry failure before visual product behavior, not a negative-control/green pair.

No product behavior item is passed. `rv-1-review.txt` through `rv-4-review.txt` are failure-boundary evidence, not green product evidence. Latest `kc evidence check` result is 0/4 passed, 4 failed; all replayed commands stop with exit 3 at GitHub Issue #1 HTTP 410, after isolated registry loading. The current verifier can ask an Agent CLI to inspect local artifacts, but repository source has no trusted image-read receipt. Whether an authorized visual executor can provide one is unknown. This external capability contract remains unresolved and is material to required-mode behavior.

## Follow-up gates

1. Replace the remote Issue dependency in the required RVs with an in-worktree isolated Issue source/transport and browser fixture, then prove the real entry reaches only the isolated issue. Local registry configuration is now self-contained in the manifest command; the current remote Issue retrieval boundary is HTTP 410.
2. Establish an authorized verifier route with a trusted image-input/read receipt. This contract remains unknown; if unavailable, required mode must remain fail-closed.
3. Implement using existing verifier, bounded repair and publication boundaries. For each rv-id, run its PRD negative control before its positive scenario on the final tree.
4. Run `just test`, `uv run mkdocs build --strict`, and `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review`; collect independent final-tree verification.

Repository checks: the PRD skill's structure checker exited 0 when invoked from its authoritative skill path; an initial repository-relative attempt exited 2 because that script is not present in this repository. `git diff --check` exited 0. These checks do not establish product RV behavior. Until the follow-up gates are met, keep executor checklist items open and the PRD status at `⏸️ 验证阻塞`.


## Latest recovery checks

- `uv run python /Users/zata/.codex/skills/prd/scripts/check_prd_structure.py tasks/pending/P0-FEAT-20261227-211045-visual-design-review.md`: exit 0, structure OK (not acceptance).
- `uv run pytest -o addopts='' tests/test_visual_review.py -q`: exit 0, 7 passed; pure decision kernel only.
- `just test`: exit 0, lint passed and 95 passed in project local quick tier.
- `uv run mkdocs build --strict`: exit 0; existing unlisted prototype and stale-link INFO messages remain.
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json`: exit 1, manifest_errors empty, 0/4 passed, 4/4 failed. Every replay command stops at deleted GitHub Issue #1 with HTTP 410. Product negative controls and repaired green runs were not executed.
- `git diff --check`: exit 0.
