# Nightly docs record — 2026-12-09

- **Status:** Partially checked. Two documentation gaps were corrected. The historical range remains unconfirmed.
- **Fixed base `head_sha`:** `cbcc03b77117b57cd089b54ec23e9e4ab75efc62` (the original worktree record's `zata/main` upper bound). This Issue comment is a retrospective publication during review repair. The round had no contemporaneous start comment.
- **Starting checkpoint:** [#534](https://github.com/ZataZhang/keda/issues/534#issuecomment-7504916155) and [#529](https://github.com/ZataZhang/keda/issues/529#issuecomment-7477945488) report that no valid checkpoint was available after #478 closed without a doc-check record. The seven-day first-run window was not applied.
- **`checked_through_sha`:** Unavailable and not advanced.
- **Remaining range:** Unconfirmed from the unknown prior checkpoint through the fixed upper bound. The sample starts at `2736794f`, whose first parent is `abbea2b0a9ad4a804e7ca10fa77c285c5cb58fdf`. That parent and any earlier history after the missing checkpoint remain outside this sample. Within the sample, entries with only diff triage or partial checks remain open for further review. The next round should carry forward the missing checkpoint and remaining work.

## Actual coverage

The original round sampled the latest 20 first-parent commits ending at the fixed upper bound, shown oldest first. The repair verified the list and changed paths with first-parent diffs, including merge results. The table identifies the documented checks and the diff paths available for entries where no behavioral check was recorded. No commit is certified fully checked.

| Commit | Change and related documentation or evidence |
| --- | --- |
| `2736794f` | Release version bump in `pyproject.toml` and `uv.lock`. Diff triage only. |
| `e00dcf78` | Runtime stage fallback mapped to comments in `frontend-public/lib/api/types.ts`. |
| `d4c87893` | Legacy loop memory table rebuild. Diff triage only. |
| `e8f5fb7d` | Serializer and retry changes mapped to `docs/architecture/system-design.md`, `docs/guides/agent-runner.md`, and `docs/guides/loop.md`. |
| `06994d6a` | Handoff CLI and prompt support checked against `docs/guides/agent-runner.md`. See finding below. |
| `37573caf` | Handoff Issue comment writer switched to `IGitHubClient.comment_issue`. Diff triage only. |
| `611dcd31` | Worktree cleanup hint mapped to `docs/guides/agent-runner.md`. |
| `00dd8d8e` | Handoff execution-loop wiring checked against `docs/guides/agent-runner.md`. See finding below. |
| `f43d5242` | Pre-commit handoff wording in supervisor prompts. Diff triage only. |
| `2ad2c5f7` | Execution-loop refactor and CI Issue labels. Execution entry point followed for the handoff finding. CI labels triaged by diff only. |
| `26f94e6a` | Evaluation token and cost reporting mapped to `docs/dev/evaluation-ablation.md`. No behavioral check recorded for the default pre-PR review change. |
| `84b3a7e0` | Baseline table in `docs/dev/evaluation-ablation.md` identified in the evaluation review. |
| `f8b6d434` | Dashboard claim lease recognition mapped to `docs/guides/agent-runner.md`. |
| `bbf581ee` | Claim lease preservation and refresh mapped to `docs/guides/agent-runner.md`. |
| `6e9abc7b` | Roadmap and inbox changes. `ROADMAP.md` identified by diff only. |
| `fab9ecd0` | Unknown-operation recovery consolidation. Diff triage only. |
| `bded4487` | Handoff PRD archived and stale nightly PRD removed. Task file changes identified by diff only. |
| `d67525c8` | Product positioning and capability summary in `README.md`. Diff triage only. |
| `17512491` | Inbox notes in `tasks/inbox/ideas.md` and `tasks/inbox/summary.md`. Diff triage only. |
| `cbcc03b7` | Supervisor rework logs and request association checked against `docs/guides/agent-runner.md`. Nightly loop instructions also changed in `tasks/loops/nightly-cleanup-keda.md`. See finding below. |

## Findings and verification

- **Handoff timing (`06994d6a`, `00dd8d8e`, `2ad2c5f7`).** In “中途补充要求与改派” the guide now describes when the pending instructions become visible to the implementation agent. `run_agent_execution_loop.py` calls `resolve_execution_handoff_context` immediately before the first ordinary implementation invocation without a prompt override, and `agent_runner_feedback.py` appends the resulting section to the prompt. Production call sites do not invoke `build_handoff_rework_prompt` or `mark_handoffs_consumed`. An instruction without a consumption marker can appear again on a later eligible invocation.
- **Supervisor rework (`cbcc03b7`).** “Issue 日志” documents the dedicated log and recorded outcome in `review_once._execute_supervisor_rework`. The completion comment in `pr_supervisor_messages.py` carries a stable `rework_request_key` to associate it with the request even when the head is unchanged. `agent_runner_events.parse_latest_pending_rework_marker` uses subsequent lifecycle markers to decide whether a request is still pending. The guide limits the key's described effect to association.
- **Time spent:** The original record reports approximately 20 minutes for triage and documentation review, excluding this review repair.
- **Review-repair verification:** `git diff --check` and `uv run mkdocs build --strict` passed. Compared the table against Git's first-parent list, verified the prior Issue records, and traced both corrected descriptions through the production call sites and pending-request parser. This review covers documentation accuracy and buildability.
