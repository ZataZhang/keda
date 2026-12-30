# 卡住了 — triage a running, stuck, or failed Issue

## When to use

The user says 「怎么不动了」「卡住了」「失败了怎么办」「为什么没跑」, asks about a label like `agent/blocked`, or wants to retry a failed Issue. Reading live output alone is 看进度; starting work is 跑一次. If they only want the current owner and next handoff, use `references/duty.md` instead.

## Confirm before acting

The viewing paths tell you what an Agent is doing; the Issue's labels tell you what the runner will do next. Read the label before acting, and read the live `Attempt History` comment before retrying anything.

| Label | Meaning | Next step |
|---|---|---|
| `agent/ready` | Queued and eligible for the daemon's next autonomous pick. Priority order is defined under Safety and compatibility. **It is not a precondition for execution**: a human-named `kc run --issue <N>` target needs no label at all. | Nothing, or `kc run --all-ready --dry-run` to preview the selection. |
| `agent/waiting` | A declared dependency is unmet. | Resolve the upstream Issue; do not re-queue. |
| `agent/running` | Claimed. The claim comment records host, PID, and the selected agent; the first claim is settled by a claim-marker election, so exactly one process wins and the loser withdraws its own comment. | Use the viewing paths on the 看进度 route. An explicit `kc run --issue <N>` against a live claim fails with a conflict naming the holder instead of double-running. |
| `agent/supervising` | A PR exists and the post-PR supervisor is working or waiting on checks. | Read the supervisor's latest Issue or PR comment. |
| `agent/automated-review-passed` | The automated post-PR review passed. | Check `human/awaiting-review`; if absent, inspect whether the configured autopilot merge queue is enabled. |
| `human/awaiting-review` | A human review or PRD acceptance sign-off is still pending. | Review the PR and complete the requested sign-off; this label is separate from the agent workflow state. |
| `agent/failed` | The pass ended without a publishable result. | Read the `Attempt History` comment, fix the cause, then re-queue. |
| `agent/blocked` | Needs a human decision (for example forbidden paths). | Resolve the cause, then `kc blocked-continue --issue <N>`. |
| `validation/verifier-passed` | The independent verifier signed off; a new head commit clears it again. | Nothing until the PR is reviewed. |

The legacy `agent/review` label has no automatic migration: the review daemon was sunset with the workflow refactor, and state transitions now only strip `agent/review` as a mutually-exclusive old state. An open Issue still carrying a lone `agent/review` is picked up by neither the merge queue nor a workflow — relabel it to `agent/automated-review-passed` (or the label matching its real state) by hand before it can advance.

### When a run makes no visible progress

An Agent that prints nothing for the configured inactivity timeout is killed and retried up to `max_recovery_attempts`. Exhausting those retries is **not** automatically a failed Issue: the runner may switch to the next Agent in `agent_fallback_order` and restart the same Issue. A `transient` attempt reporting no output before the kill usually points at the Agent or its environment, not at the task.

1. Read the `Attempt History` comment: per-attempt Agent, failure type, and duration.
2. Check the latest claim comment for the Agent actually in use; a different name means fallback already happened.
3. Read the `[kc-invocation-start]` / `[kc-invocation-end]` markers in `kc logs --issue <N>`: how many real subprocess calls happened, which `executor=` ran each, what `outcome=` / `failure_category=` each ended with, and how they chain via `retry_of=`. Field-by-field reading is on the 看进度 route (`${CODEBUDDY_SKILL_DIR}/references/watch.md`).
4. Only after retries *and* fallback are exhausted does the Issue become `agent/failed`.

What the markers do **not** tell you, so do not over-read them:

- **Log activity is not delivery.** Calls can start, end `ok`, and still never reach a PR — that is exactly the failure mode this tracing was added for. Confirm delivery against the PR / label state, not against how busy the log looks.
- **A start with no end is a gap, not a verdict.** Read it as *unclosed* by default; call it *interrupted* only after separately confirming the process exited (the `pid=` in the claim comment is gone). Never invent a terminal state for it.
- **`model_source=unknown` is honest, not broken.** It means the executor did not self-report a model, a binding was dropped on fallback, or the record predates this feature. It is never back-filled from the current config.
- `model_config_snapshot` 是独立的调用时配置线索，不会把 `model_source=unknown` 改成自报。
  配置含具体版本时可作标明来源的估价回退；`sonnet`、`qfmodel` 等别名仍待确认。
- **Coverage is one process layer on one machine.** Sub-Agents spawned inside an Agent are `unobserved`, and the ledger is the local `~/.kedacode/console.db` — no cross-machine aggregation.
- **`[kc-invocation-coverage-incomplete]` means the list may be incomplete**, not that the run failed. Business results are unaffected by observation faults.

These markers alone stay diagnosable: they carry no threshold and take no action. The stall supervisor is a separate component, **on by default for eligible Issue runs** and explicitly disableable — see the next subsection.

### When a stalled run *should* have been cancelled and was not

`[agent_runner.stall_supervisor]` adds a per-attempt observer that asks one read-only Agent whether a frozen attempt is thinking or stuck, and cancels the process group only when the answer is actionable. It writes `[kc-stall-check]`, `[kc-stall-diagnosis]`, `[kc-stall-handoff]`, and `[kc-stall-cancel]` lines into the same per-Issue log, so `kc logs --issue <N>` shows why it acted — or why it did not:

- **Supervision is explicitly off** (`enabled = false`): no observer thread, no model call, behavior is byte-for-byte what it was before the feature. Absence of `[kc-stall-*]` lines can also mean there is no eligible active Issue run.
- **The call was not supervisable**: only runs with an Issue identity and a run-phase profile get an observer. `kc ask`, deliberation, and read-only diagnosis calls never do.
- **The supervisor has no read-only `generate` profile**: it self-disables and records one audit line rather than diagnosing with a write-capable Agent.
- **The verdict was not `stalled`**: `blocked` and `uncertain` hand off (`[kc-stall-handoff]`) and touch nothing. A `stalled` answer missing its summary or evidence is downgraded to `uncertain` — a mis-spelled word does not earn the right to kill a process.
- **The recheck before cancelling failed**: the attempt had already finished, the scene fingerprint changed while the model was thinking, or `probe_live_attempt` could not confirm that this attempt owns those PIDs. Any of these hands off instead.
- **A frozen fingerprint is not a frozen stdout**: progress is HEAD, branch, status/diff fingerprints, finished-call count, and last event time — deliberately not log volume, because a loop that prints the same error looks busy and is not progressing.

Cancelling is not a new recovery path: the cancelled attempt flows into the existing failure classification, retry ladder, and gates. The default-on observer may terminate a live writing process only after a confirmed `stalled` verdict and ownership recheck; both intervals must be positive or config loading refuses before any spawn.

## Recover

- **Single run versus background recovery** — `kc run --issue <N>` makes one bounded pass and exits; it does not start a daemon. A daemon that is already running, or is restarted later, can resume a persisted wait after its recorded `resume_at`. The same workflow execution and input fingerprint remain in force, and completed upstream Agent steps are not repeated. A tool's `retry_budget` is the maximum number of additional calls for that node; zero means no extra call.
- **What may be retried** — only a capability adapter that explicitly declares safe recovery may defer and retry a failure, and the observed failure must be a transient read. Exit code 124 by itself, permission/authentication errors, ordinary command failures, and uncertain writes do not establish retry safety. A create request with a lost response must be reconciled against the original operation identity. Reuse only a matching remote object; stop on a conflict or an inconclusive read instead of sending another create request.
- **Interrupted delivery child** — Check `history` and `trusted_progress` for the interrupted child. For `publication.review`, automatic recovery requires the original live review session, a matching verified and pushed commit, the same open draft and no unresolved writes. Keep local edits intact. Missing session proof on older runs requires reconciliation. Do not repeat the push or create a second PR.
- **Interrupted execution or supervision** — preview first with `kc recover --repo-id <id> --issue <N> --diagnose --json`, then apply only that returned plan. For a built-in delivery whose uniquely linked `commit-stages` run failed only at `evidence`, the plan may say `resume_evidence` when the checked worktree digest and commit still match; a safe confirmation only checks local evidence, preserves the passed check and leaves independent verification pending. A changed commit or worktree invalidates the plan. A supervision plan shows used / limit / remaining repair budget; if exhausted, it requires a human and refuses application before another supervisor or repair call. Facts are re-read before application; a changed plan returns conflict. Stop on active owners, unknown effects or human takeover. A queue receipt does not guarantee execution. `kc handoff` only records instructions.
- Recovery plan `owner` identifies the next responsible party: `runner` for an existing resumable path, `human` when reconciliation or a decision is needed, and `none` when no action remains. `kc recover --repo-id <id> --all-failed --dry-run --json` is a repository-scoped preview. Save the nonempty `selection` array as UTF-8 JSON. Remove unwanted rows only. Run `kc recover --repo-id <id> --all-failed --safe-only --apply-plan selection.json --json`. Read each receipt. Only batch mode checks local artifacts without queuing review. A single plan with `queue_review: true` requeues the original draft after a successful check. The Runner can then invoke an independent verifier. Never interchange batch and single plan IDs. Batch mode checks local artifacts only, without remote claims, renewals, delivery writes or model calls. Unconfirmed comments require reconciliation. Exit codes are 10 for preview, 0 for success, 2 for usage, 4 for permission and 5 for conflict.
- **Failed publish** — the work is fine but the push, PR, or state update was not: `kc recover --issue <N>` resumes it. Do not re-queue and redo the work.
- **Network interruption or an uncertain write** — the runner records recovery budget and controlled GitHub/Git writes in the local Console SQLite database, including the pushes performed by `kc recover`, post-PR repair/rebase, and validation evidence publication. A daemon retry resumes after the saved delay. If a write result is unknown, it queries GitHub or the remote ref before retrying; a failed or incomplete query does not prove the object is absent. Evidence updates and closed-Issue branch cleanup use an observed-ref lease. Do not re-queue to clear unknown state. Read `kc logs --issue <N>` and the local handoff report named there; resolve the remote state, then use `kc run --issue <N>` or `kc recover --issue <N>` as directed.
- **Permission denied** — rate limiting is handled separately from authorization failure. Do not rotate credentials or broaden permissions automatically. Fix the repository access, then resume through the entry point in the local handoff report; unresolved writes are reconciled first.
- **A local recovery report is pending delivery** — the report remains on disk when GitHub is unavailable. The daemon retries delivery of that same report after connectivity returns. Check its delivery marker before posting a duplicate manually.
- **Back to the queue** — after fixing the cause, `gh issue edit <N> --add-label agent/ready --remove-label agent/failed` lets the next pass pick it up.
- **Where the code is** — new tasks use `kc/<owner>/<repo>/issue-<N>` and `.kc-worktrees/<full-branch>`. Use the actual branch from the run log with `kc worktree path --branch <full-branch>`. The complete Issue URL, not its number, owns the workspace. Old `issue-<N>` worktrees are reused only with matching ownership records or the exact Issue's PRD header link. For a confirmed legacy task, `kc worktree path --branch issue-<N>` remains supported. Preserve unknown or foreign old worktrees and their uncommitted files; never delete them just to retry. Legacy `issue-{issue_number}` command templates resolve to the scoped branch automatically.
- **Ambiguous target** — when the working directory matches more than one registered repository, several commands refuse to guess; pass `--repo-id <id>` (or `--repo`).

Label edits (`gh issue edit`) and `kc blocked-continue` change what the runner may execute next — confirm the decision with the user before applying them, and never use them to talk a read-only question into a re-run.

## Take over one Issue's running verifier by hand

The user says 「停下来，验证我来」」「人工接管这个 Issue 的验证」「别让它自己跑 verifier」, or wants the Draft PR handed to a person without a machine verdict. This is the **single-Issue** takeover: a Console action, not a `kc` flag, and not `kc run --all-ready --takeover` — that one stops the daemon and interrupts *every* Issue it owns.

- **Read the projection before offering anything.** An Issue detail carries `active_verifier` (`run_id`, `head_sha`, `state`, `can_take_over`, `pr_number`, `autopilot_hold`) only while a controlled run exists; it is a fresh read of the shared `issue_run_control` table, never inferred from lifecycle events or labels. No projection, or a `state` that is not `running`, means there is nothing to take over — say so instead of posting a request.
- **Post the action with exactly the bound identity.** `POST /agent-runner/console/repositories/{repo_id}/issues/{issue_number}/actions` with `action: "take_over_verifier"` plus that same `run_id` and `head_sha`, copied verbatim from the projection rather than reconstructed. Missing either value, or an over-long one (`run_id` over 128 chars, `head_sha` over 64) → `400`; stale binding, a run that already finished, or a request whose cancel intent never landed (`409 outcome=state_change_conflict`) → `409`. `202` means *requested* and always carries a durable cancel intent plus hold: keep polling the projection until it reads `taken_over` or `takeover_failed`, because a recorded request is not yet a stopped process. Poll while the row reads `running` **or** `takeover_requested` — a card (or agent) that starts after someone else already requested must still re-read until the state leaves both.
- **What it actually stops.** Only that Issue's verifier process group. The Draft PR is retained, and there is no PASS/RED/YELLOW verdict and no `validation/verifier-passed` label — a cancelled verification must never be reported as a passed one, and the Issue detail keeps showing `autopilot_hold` while the gate is down. The handoff lands the Issue on `agent/automated-review-passed` **and** adds `human/awaiting-review` even when the repository grants auto-merge, because a taken-over round has no machine verdict left to act on it — if you see the review state without the human todo after a takeover, the handoff did not finish.
- **What stays closed afterwards.** `autopilot_hold` blocks post-PR supervision, the workflow repair node and the merge queue fail-closed — including repositories with `require_verifier_pass` turned off, and including runs that cannot resolve a `repo_id` — until a fresh verifier GREEN lands on the current HEAD. The takeover never merges and never clears the hold itself.
- **A request that never lands.** If the process that owned the run disappears, its `takeover_requested` row converges to `takeover_failed` after a short grace window while the hold stays set. Report the failed state as retriable; do not present the vanished request as a completed handoff.

## Related

Conflict codes from a live claim are produced by runs; their invocation details are on the 跑一次 route (`${CODEBUDDY_SKILL_DIR}/references/run-once.md`).
