# Verification Plan — Digital Employee ADE MVP

## Current disposition

Implementation validation is blocked by the hard dependency on Issue #555. The current worktree has no digital employee models, persistence, Actor, API/CLI, Console surface, or human-review workflow response contract. Do not interpret this as a product validation pass.

Repository-wide `just test all` and its full lint phase passed after stabilizing the existing stall-supervision test fixture (6187 passed, 3 skipped). Console feature checks and RV oracles remain pending until the dependency lands and implementation exists.

## Oracles

- `rv-1` (R2, human): real backend + Console `/employees` flow: create employee, send a task, observe workflow/artifact report, request rework, approve, restart backend, and confirm persisted history. Evidence target: `rv-1-console-flow.png` and `rv-1-console-flow.txt`.
- `rv-2` (R3, verifier): local HTTP receiver validates Incoming/Outgoing HMAC, event idempotency, retry isolation, and external callback completion. Evidence target: `rv-2-webhook-closure.txt`.
- `rv-3` (R2, verifier): real CLI/API verifies mailbox serialization/sleep, negative 4xx, and nonzero CLI failure. Evidence target: `rv-3-actor-boundaries.txt`.
- Local delivery gates: `just test`, `just lint`, and `pnpm --dir frontend-public typecheck`, `lint`, `build`; evidence will be recorded after implementation.

## Blocker and follow-up

- Validation blocker: Issue #555 is still pending in this worktree; its no-Issue WorkflowRun and `wait.human_review` response contracts are unavailable here.
- Validation follow-up: resume implementation after #555 lands, then run all three oracles and the local delivery gates against the final tree.
