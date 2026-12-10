# CI 交付 — observe CI, request one manual repair

## When to use

The user asks 「CI 怎么样」「checks 为什么红了」「让机器人修一下 CI」, or translates the CLI directly: `kc backlog ci status`. Work execution itself is 跑一次.

## Confirm before acting

1. **Read the current state before changing anything** — `kc backlog ci status --json --repo-id <repo-id>` (or `kc backlog ci status --prd <prd-path> --repo-id <repo-id>`) shows the raw GitHub checks state and repair rounds; record the original state before editing so a later repair can be reported faithfully.
2. **Auto-repair is decided by the workflow topology, not by a switch** — whether the repository's workflow connects the `repair_pr` node determines if a failed PR is repaired automatically. There is no global or per-PRD auto-repair switch and no command to turn it on or off; changing it means editing the workflow definition (see `${CODEBUDDY_SKILL_DIR}/references/workflow.md`).
3. **A repair request runs an Agent** — even though it is idempotent per head SHA and still gated by max attempts, worktree, and forbidden-path checks, it is execution: preview with `--dry-run` first, and carry it out only on the user's explicit request.

## Execute and never do

- Observe (read-only): `kc backlog ci status --json --repo-id <repo-id>`; `--json` prints the same DTO as the Console API on stdout.
- Request one manual repair: `kc backlog ci repair --prd <prd-path> --dry-run --repo-id <repo-id>` to see exactly what would happen with zero side effects, then the same command without `--dry-run` only when the user asked for it.
- A status question never authorizes a repair — that is a separate explicit request.
- Never invent a policy command or edit a `.kedacode.toml` auto-repair key to change repair behavior; the workflow topology is the only lever.

## Recovery

- A manual repair that was run by mistake: report what was changed (branch, commit, checks) and let the user decide the next step; do not re-run it automatically and do not force-push to undo it.

## Related

The PR a check belongs to comes from a run; publication tiers and their bypass flags are on the 跑一次 route (`${CODEBUDDY_SKILL_DIR}/references/run-once.md`).
