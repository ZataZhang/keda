# Verification Plan — Issue #794

## Scope and authority

Canonical PRD: `tasks/pending/P0-FEAT-20261227-211045-visual-design-review.md`, source snapshot `8d6e9bb926d41ab0f7bd9dbbe338ebc3b5feae7d`. Current HEAD is `2ee9eed21484a9dd40824621f531922412351f94`; `zata/main` is `fa5ec894c24f22f9c4bdf1cd2f8b5b401c927563` and is an ancestor of HEAD. The fixed acceptance baseline PRD exists on main and locally, but remains in `tasks/pending/` and is not thereby accepted.

PRD §1 Interpretation and §2 decision confirmations remain unchecked and belong to the demand owner; they are not implementation authorization gates in this session. §8 declares no delivery dependency. The worktree has no product implementation. The absent `visual-fixture` and browser app are test assets that the executor is authorized to create. A distinct unresolved capability question is whether the configured verifier CLI can provide trusted evidence that it actually received/read image bytes; the current verifier prompt only names artifact paths and asks the agent to self-report modality.

## Repository boundary inspection

`ensure_frontend_visual_evidence` in `src/backend/core/use_cases/agent_runner_validation.py` checks that changed frontend paths have at least one image/video file. It does not read paired design/implementation images, emit per-state findings, separate fidelity from quality, track rounds, or invalidate conclusions by candidate tree. `run_verifier_agent.py` loads structured evidence and includes artifact paths in the verifier prompt; the prompt requests image inspection but has no trusted image-read receipt. `verifier_led_repair.py` and publication flow provide reusable bounded repair and SHA freshness boundaries. Repository search found no `visual_review` implementation or visual verdict integration. Existing verifier tests do not establish this feature.

This satisfies a source inspection only. It does not prove runtime compatibility or acceptance of the planned extension boundary.

## Required realistic checks

- rv-1 through rv-4 use `kc run --repo-id visual-fixture --issue 1` and the negative controls specified in PRD §7.6.
- Fresh `kc registry list` output has no `visual-fixture` entry. Re-running the real entry exits 3 with `not_found: Repository 'visual-fixture' not found in config.` The command stops before Issue processing. This confirms a missing local test asset, not an external dependency.
- This recovery reran `kc evidence check` after correcting the manifest to four sequential items matching §7.6. It returned 0/4 passed, 4 failed at the same registry boundary (`kc run` exit 3, `not_found`). No negative control reached the product and no positive RV ran.

No visual behavior item is passed. `rv-1-review.txt` through `rv-4-review.txt` record this boundary separately. They are not green product evidence.

## Follow-up gates

1. Executor builds and registers a self-contained isolated `visual-fixture` and its real browser app in this worktree.
2. Establish an authorized verifier route that can prove image input was delivered/read. If the current CLI cannot expose a trustworthy capability/receipt, required mode must remain fail-closed pending an approved reviewer capability.
3. Implement against the existing verifier, bounded repair and publication boundaries; run each rv negative control followed by its positive scenario from the final tree.
4. Run `just test`, `uv run mkdocs build --strict`, and `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review`; obtain independent verifier review after fresh final-tree evidence.

Until these gates are met, keep executor checklist items open and the PRD status at `⏸️ 验证阻塞`.
