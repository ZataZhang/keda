# Configurable workflows

Use `kc workflow list --json` to inspect repository definitions and `kc run --issue <N> --workflow <id>` to start one for a single Issue.

## Inspect and edit

```bash
kc workflow capabilities --json --repo <repository>
kc workflow list --json --repo <repository>
kc workflow show <id> --json --repo <repository>
kc workflow validate <id> --repo <repository>
kc workflow create <id> --from delivery --repo <repository> --json
```

Before editing, read the current revision. `node add`, `node update`, `connect`, and `apply` require `--expected-revision`; reread after every successful write. Definitions are stored under `.kedacode/workflows/`. A conflict means another writer changed the definition; inspect the new revision and reapply the intended change.

## Run and resume

`kc run --issue <N> --workflow <id>` requires a single open Issue and preserves the normal repository, authentication, and claim checks. It refuses to create a workflow run while Issue dependencies are unsatisfied. Do not combine it with `--all-ready`, a PRD path, dry-run, `--fast-merge`, or `--direct-pr`. Existing `kc run` without `--workflow` continues to use the default lifecycle.

Use `kc workflow resume --run <run-id>` to continue a saved run. A pending or waiting run may return exit code `5`; this is not a completed run. A daemon can continue due waiting nodes while it is running. Unknown Agent outcomes are not replayed automatically; inspect the saved session and worktree before deciding how to proceed. Tool recovery first checks the saved target and existing external-operation ledger.

The read-only Console panels are in **Repositories → Lifecycle**. They show definitions and capability metadata, plus node history, checkpoints, and effective Agent configuration for a run. Existing preset and stage binding controls remain the editing surface for those settings. The sidebar **Nodes** page lists the same Agent / Tool / Wait capability catalog as `kc workflow capabilities` (read-only, filterable by kind).

## Draft PR publication

Use `runner.publish_pr` as the single Draft PR publication tool. Bind an upstream `agent.lifecycle` content-generation node's `pr_content` output to the tool's optional `pr_content` input when custom wording is needed. The tool performs Git push, closing-anchor completion, and idempotent PR create/reuse; it never calls an LLM. Without upstream content it reads `.kedacode/draft-pr-summary.md` when present, then uses the existing deterministic fallback if the summary is missing or empty. `runner.content_output` supports Issue and PRD artifacts only; `target = "draft_pr"` is no longer a valid content-output target.
