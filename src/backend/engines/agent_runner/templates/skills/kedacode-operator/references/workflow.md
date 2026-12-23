# Configurable workflows

For newly queued Issue work, `.kedacode.toml` may set `[agent_runner.workflow] default = "<id>"`. Selection order is invocation `--workflow`, a single authorized `kc:workflow/<id>` Issue label, repository default, then the bundled `delivery` definition (`builtin_default`). `kc labels sync` creates labels for current workflow definitions. Issue body workflow markers are suggestions only. If an explicit selection cannot be authorized or its definition is missing/invalid, that Issue fails closed; it never falls back to a different workflow. Existing runs resume their frozen definitions. PRD-path delivery uses the bundled template. Standalone workflows keep their selected definitions. Check active runs before starting another run for the same Issue.

For implicit delivery, inspect the root `delivery` run and its `commit-stages`, `publication` and `pr-supervision` children linked by `trigger_inputs.parent_run_id`. Resume the root for CI waits. Older or independently recovered PRs may have a standalone `pr-supervision` run (`publication_recovery`). Treat `needs_reconciliation` as occupied. Verify the branch, worktree, HEAD, and remote PR before further action. Never resubmit a run just because a process stopped. Private `delivery.*` operations require the owning runner and cannot be inserted into editable definitions.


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

Create a custom definition without copying a template with `kc workflow apply --create --file <definition.json>`. For updates, use `--expected-revision`; do not combine the two flags. `kc workflow show <id>` displays node and edge summaries in table output. `tool.command` runs an `argv` array without a shell, with a bounded timeout and repository-contained working/output paths. Extra environment variables are passed only when listed in `env_allowlist`. `{{inputs.path.to.value}}` placeholders read the node's resolved inputs.

## Completion evidence checks

Use `tool.completion_check` when a graph must verify delivery evidence rather than trust a producer's exit code. Bind its required `baseline_ref` input to an upstream `tool.command` node's `baseline_ref` output and connect the producer to the check. The producer records HEAD and SHA-256 for every declared `expected_outputs` entry before running. Only `changed` / `changed_nonempty` requires that digest baseline; `exists` / `nonempty` does not. Paths are normalized, so `./report.md` and `report.md` share one baseline key. Checks cannot compare an undeclared file or substitute the current state for that baseline.

`parameters.checks` accepts 1–32 uniquely named conditions: `file` (`path` plus `rule`: `exists`, `nonempty`, `changed`, or `changed_nonempty`), `git` (a new reachable commit), `issue` (exact `repository`, `number`, and `state`), and `command` (an approved `check_id`). File reads reject path escapes, symlinks, and non-regular files. Issue-only standalone runs create the bound read-only client but do not require a new commit. Named commands live in `.kedacode/completion-checks.json` and use fixed non-shell argv, repository-contained `cwd`, a 1–300 second timeout, optional `env_allowlist`, and mandatory `read_only: true`. They always run in a temporary copy without Git metadata (including worktree pointer files), `.kc-worktrees`, `.agent-runner`, dependency/build outputs, `.env*`, or symlinks; writes in that copy are discarded and never alter the upstream worktree. Only approve trusted commands. The copy does not sandbox absolute paths. Unapproved IDs remain rejected. A command that cannot start produces an itemized `unknown`, not a generic failure without completion output.

Read `outputs.completion` with `kc workflow run-show <run-id> --repo <repository> --json`. It contains `verdict`, per-check evidence, `gaps`, and `baseline_ref`. `complete` maps to `success`; `incomplete` maps to `failed` and never self-schedules rework; `blocked` maps to `needs_human`; `unknown` persists the same output and stops at `needs_reconciliation` without successors. Priority is `unknown > blocked > incomplete > complete`. As with other workflow runs, `needs_reconciliation` may return CLI exit 0, so inspect the persisted state and completion verdict rather than treating that exit code as delivery success.

## Goal budgets and safe recovery

A standalone `agent.lifecycle` node without `parameters.goal` keeps its one-shot behavior. With `goal.strategy = "auto"`, every real Agent exit is checked against `expected_outputs` (each becomes `changed_nonempty`) plus explicit `checks`. The first incomplete turn may be followed by another turn in the same activation; two identical evidence gaps stop by default. Response wording and self-declared success do not reset progress. Normal early stops do not consume `retry_budget`. A nonzero Agent exit still consumes a turn and any verified usage. A retry requires an incomplete result, remaining retry allowance and remaining Goal and run budgets.

Declare 1–32 checks in total, including generated output checks. Keep explicit IDs distinct from generated IDs such as `expected-output-1`. If post-processing raises after the Agent returns, the turn and any verified usage are recorded. The run enters `needs_reconciliation` with an `unknown` verdict. Check the session and workspace before deciding how to proceed.

Optional definition-level `run_budget` has `seconds`, `tokens`, and `max_turns`. Node `budget_seconds` and Goal `max_turns`, `token_budget`, and `no_progress_turns` remain effective; the earliest limit wins. Each Goal activation has its own `token_budget`. Only `run_budget.tokens` counts usage across Goals. A Goal defaults to 900 seconds. Deadlines are UTC absolute timestamps and never extend across waits or process restarts. One turn may overrun, but no further turn starts after a limit. Missing/regressed usage with a token budget means `needs_reconciliation`, never zero usage.

Read `outputs.goal` for turns, gaps, stop reasons, session, deadline, and usage high-water lanes. Repeated cumulative events do not consume twice; trusted deltas require unique event IDs. Native Goal and thread-cumulative lanes stay separate.

An interrupted `tool.command` without recovery identity is never replayed. To opt into safe reconciliation, declare `reconcile_argv` and use the same `{{operation_id}}` placeholder in the writer and its read-only query. The query must print JSON with the exact operation ID and `status: "committed"` or `"missing"`. Committed operations retain the original pre-write baseline for downstream checks and are recorded without another write. After a missing receipt, the runner confirms the original writer’s process group has stopped and queries the same operation again. After a second missing receipt, the runner rechecks the active claim and run before starting a writer. Cancellation during the query prevents replay. Released owners cannot commit, even before another owner claims the run. POSIX records the group identity when the child spawns. A surviving writer group, missing identity, or a platform that cannot verify quiescence stops at `needs_reconciliation`, as do unknown, malformed, mismatched, timed-out, or failed receipts.

## Run and resume

`kc run --issue <N> --workflow <id>` requires a single open Issue and preserves the normal repository, authentication, and claim checks. It refuses to create a workflow run while Issue dependencies are unsatisfied. Do not combine it with `--all-ready`, a PRD path, `--takeover`, `--fast-merge`, `--aggregate-pr`, or `--direct-pr`. Use `--dry-run --json` to preview an explicit selection without starting a run (exit 10). Without an explicit override, new ready Issues use the authorized label, repository default, then bundled delivery.

Use `kc workflow resume --run <run-id>` to continue a saved run. A pending or waiting run may return exit code `5`; this is not a completed run. A daemon can continue due waiting nodes while it is running. Unknown Agent outcomes are not replayed automatically; inspect the saved session and worktree before deciding how to proceed. Tool recovery first checks the saved target and existing external-operation ledger.

A `wait.human_review` node has **no due time** (its `resume_after` / `deadline` are set ~10 years ahead), so a daemon never picks it up and an explicit `resume` only re-arms the same wait. Only `kc workflow respond` or `POST .../respond` advances it.

`kc workflow run` / `kc workflow respond` exit codes: `succeeded` → `0`; `waiting` / `pending` / `running` → `5`; `failed` → `1`; **`needs_reconciliation` and `cancelled` also currently return `0`**, so never treat exit `0` as "completed" — read the real state with `kc workflow run-show <run-id>`.

`GET /api/v1/agent-runner/workflow-runs` accepts `repo_id`, `workflow_id`, `state`, `standalone` (`true|false` filters Issue-bound vs standalone) and `limit` (default 100, valid range 1–1000, outside → 422); `state` is an unvalidated string, so a typo silently returns an empty list. `POST .../respond` returns 404 when the run does not exist or its repository is not registered/enabled, and 409 when the run has no pending `wait.human_review` node, is being advanced by another local process, or the wait state changed; `decision` accepts only `approved` / `rework`.

Start a local run without a GitHub Issue with `kc workflow run <workflow-id> --input '<json>'`. Use `--detach` to create it without immediate execution, then `kc workflow resume --run <run-id>` in a later process; neither step needs GitHub authentication. `--max-nodes <positive-N>` stops a foreground process after N node invocations without increasing the persisted budget, so a later process can resume at a committed waiting boundary. Use `--repo-id <registered-id>` when the run must appear in Console and be managed via HTTP: a `--repo <path>` selection can produce a different ad-hoc repository ID. Issue-bound resumes still require repository initialization and GitHub authentication. `kc workflow runs`, `run-show`, and `respond --decision approved|rework [--feedback ...]` manage persisted runs and generic human waits. The same wait response is available at `POST /api/v1/agent-runner/workflow-runs/{run_id}/respond`; Console run details remain read-only.

`kc workflow cancel <run-id> --repo <repository> --json` records human takeover, cancels automatic continuation, marks an in-flight attempt unknown, and prevents a stale writer from committing. Repeated cancellation is idempotent. A later resume returns nonzero without new queries, writes, or successors; cancellation is not a pause. Always read the persisted `run.state` and `outputs.goal` with `run-show` rather than inferring success from an exit code.

Standalone `agent.lifecycle` nodes receive the complete `--input` trigger object and resolve lifecycle Agent/model settings unless the node overrides them; switching Agents drops a model preset belonging to another Agent. Custom roles use the implementation default Agent unless explicitly configured. They require the selected Agent's `generate` profile for `content_generation`, or `deliberate` for `verifier`, `review`, `security_review`, `planner`, and `deliberate`; other roles use `run`. A missing profile fails the node rather than falling back. Read-only enforcement depends on the configured Agent profile. A nonzero Agent exit fails the node even if its output contains a success marker. A standalone `planner` returns general task text as `response`; the validated `kc ask` action-plan output applies to Issue-bound workflow planners.

The read-only Console panels are in **Repositories → Lifecycle**. They show definitions and capability metadata, plus node history, checkpoints, and effective Agent configuration for a run. Existing preset and stage binding controls remain the editing surface for those settings. The sidebar **Nodes** page lists the same Agent / Tool / Wait capability catalog as `kc workflow capabilities` (read-only, filterable by kind).

## Draft PR publication

Use `runner.publish_pr` as the single Draft PR publication tool. Bind an upstream `agent.lifecycle` content-generation node's `pr_content` output to the tool's optional `pr_content` input when custom wording is needed. The tool performs Git push, closing-anchor completion, and idempotent PR create/reuse; it never calls an LLM. Without upstream content it reads `.kedacode/draft-pr-summary.md` when present, then uses the existing deterministic fallback if the summary is missing or empty. `runner.content_output` supports Issue and PRD artifacts only; `target = "draft_pr"` is no longer a valid content-output target.

## Post-PR nodes in the built-in `delivery` workflow

After `publish`, the built-in `delivery` template wires `wait_for_ci` → `supervisor` → `repair_pr` → `wait_for_ci`. The `supervisor` node uses `runner.post_pr_supervisor` and performs ONE read-only supervision judgment — it does not repair by itself. When that judgment asks for a repair (`repair_ci`, `repair_review`, `rebase`, `resolve_conflict`), the `repair_pr` node runs `runner.repair_pr`, which performs one repair/rebase/conflict resolution and pushes the commit, then the workflow returns to `wait_for_ci`.

In `builtin-v8`, a supervisor waiting on already successful checks goes back to `wait_for_ci`. On the next unchanged successful observation, `unchanged_success` leads to `recheck`, a second instance of `runner.post_pr_supervisor` with its own `parameters.instructions`. Another `wait_for_checks` routes to `human_input` (`runner.request_human_input`). Either review can send a repair to the shared `repair_pr` node. Its `{"source":"previous"}` bindings use the triggering node's same-named outputs. Frozen runs keep their original graph.

Auto-repair of a failed PR is therefore a property of the workflow topology: it happens exactly when the workflow connects the `repair_pr` node. There is no global or per-PRD auto-repair switch — remove or add that node/edge in the definition to change the behavior.
