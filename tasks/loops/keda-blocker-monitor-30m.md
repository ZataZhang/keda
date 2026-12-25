---
id: keda-blocker-monitor-30m
schedule: "30m"
repo_id: keda
managed_by: agent-daemon
issue_type: bug
agent: auto
labels:
  - direct-pr
  - agent/codex-nosandbox
queue_ready: true
output: issue
timezone: Asia/Shanghai
priority: P1
slug: keda-blocker-monitor
skip_when: needs_attention=0
pre_command: 'blocked="$(gh issue list --repo ZataZhang/keda --state open --label agent/blocked --limit 1000 --json number,labels --jq ''map(select(all(.labels[]; (.name | ascii_downcase) != "human/taken-over"))) | length'' 2>/dev/null)" || blocked=unknown; failed="$(gh issue list --repo ZataZhang/keda --state open --label agent/failed --limit 1000 --json number,labels --jq ''map(select(all(.labels[]; (.name | ascii_downcase) != "human/taken-over"))) | length'' 2>/dev/null)" || failed=unknown; case "$blocked:$failed" in *[!0-9:]*|:*|*:) printf "blocked_count=unknown\nfailed_count=unknown\nneeds_attention=unknown\n";; *) total=$((blocked + failed)); if [ "$total" -gt 0 ]; then fp_b=$(gh issue list --repo ZataZhang/keda --state open --label agent/blocked --limit 1000 --json number,updatedAt,labels --jq ''map(select(all(.labels[]; (.name | ascii_downcase) != "human/taken-over"))) | sort_by(.number) | map("\(.number):\(.updatedAt)") | join(",")'' 2>/dev/null || true); fp_f=$(gh issue list --repo ZataZhang/keda --state open --label agent/failed --limit 1000 --json number,updatedAt,labels --jq ''map(select(all(.labels[]; (.name | ascii_downcase) != "human/taken-over"))) | sort_by(.number) | map("\(.number):\(.updatedAt)") | join(",")'' 2>/dev/null || true); case "$fp_b$fp_f" in *:*) fp="b=$fp_b|f=$fp_f"; fp_file="${XDG_CACHE_HOME:-$HOME/.cache}/kedacode/loop-fp/keda-blocker-monitor-30m.fp"; if [ -f "$fp_file" ] && [ "$(cat "$fp_file" 2>/dev/null)" = "$fp" ]; then total=0; else mkdir -p "$(dirname "$fp_file")" && printf "%s" "$fp" > "$fp_file"; fi;; esac; fi; printf "blocked_count=%s\nfailed_count=%s\nneeds_attention=%s\n" "$blocked" "$failed" "$total";; esac'
---

# Keda blocker and failure patrol — {{date}}

This is the Keda task-recovery patrol that fires every 30 minutes. The counts read before the trigger:

- `agent/blocked`: {{blocked_count}}
- `agent/failed`: {{failed_count}}
- Total: {{needs_attention}}

If reading the GitHub state fails, the counts show `unknown`; diagnose the access failure first and do not treat it as an empty queue.

## Steps

On retry, read back prior results and resume the first unfinished step. Continue while an authorized action is available. Queries and a list of next steps alone do not complete this patrol.
Decide the patrol outcome separately from each target. If both queues are readable and a target needs funding, permission, or a product decision, record or reuse its handoff on that target. Continue through the list, then run Mandatory patrol closeout even when that was the only target. Do not emit `KC_PROGRESS` status `human_required` for a target. Reserve it for a blocker on the patrol itself, such as an unreadable queue.
Missing logs for one target do not mean a queue read failed. If current evidence confirms an unchanged pending human decision, note the gap in the summary, reuse the prior handoff and proceed to closeout without retrying or commenting again.

1. Exclude Issues labeled `human/taken-over` from all follow-up. Read each open `agent/blocked` and `agent/failed` Issue fresh; `gh issue list` queries must pass `--limit 1000` explicitly (the default returns only 30). Exclude this patrol Issue with `loop/{{loop_id}}`.
   - Check the Issue timeline and explicitly linked PRs. If the latest human decision confirms an explicit human takeover, stop without recovery, reopening or a duplicate handoff.
   - Compare each PR’s current head SHA with the SHA for each check. Ignore stale results and wait for pending checks on the current head instead of retrying.
   - Start with the newest claim and its terminal event. A later preflight failure can occur before any agent invocation and supersedes an older Attempt History entry. For example, if a materials mismatch follows a provider balance error, investigate the mismatch first. Compare the latest Attempt History with the matching `kc logs --repo-id keda --issue <N>`. If evidence is missing, record the source and how to recheck it. Do not retry on incomplete evidence.
2. For `agent/failed`, classify the root cause first. Publishing or status-finalisation failures use `kc recover --repo-id keda --issue <N>`; for execution failures, fix the confirmed code, configuration or local-environment cause first, then requeue through the recovery flow. Do not retry blindly while the root cause is unknown.
3. For `agent/blocked`, the repository maintainer has authorised automatic handling of well-scoped, verifiable technical blockers. Only after the root cause is fixed, run `kc blocked-continue --repo-id keda --issue <N>` and confirm the Issue returned to the correct state.
4. Do not guess product trade-offs, access permissions, secrets, protected paths or external approvals. When a blocker needs a human decision, keep the original Issue blocked and comment the evidence, the missing decision and the minimal options on it, then continue with the remaining targets (do not put this patrol Issue itself into `agent/blocked` when queues were read successfully; `pre_command` fingerprint deduplication prevents re-firing on unchanged targets).
5. Do not take over Issues that are still `agent/running`, and do not kill a process or start a second execution just because the log went quiet for a while. Running tasks are recovered by the daemon's stall supervisor and the original execution flow.
6. After handling, re-read the target Issue state and logs to confirm the recovery actually took effect. Compare each target with the previous round's summary; when the input is unchanged and there is no new progress, reuse the previous handoff without posting it again. Then follow the closeout rules below.

## Mandatory patrol closeout

- Keep this patrol open if either queue could not be read. Record the diagnostic and mark the patrol `agent/blocked`.
- Keep this patrol open for PR delivery if this round produced a fix PR. Follow the PR instructions below.
- Otherwise, once both queues have been read and every target has been handled or handed off, close **this patrol Issue**. No code changes are required. Never create empty or unrelated commits.

Replace `<PATROL_ISSUE>` with the current patrol number, never a target number. Prepare the round summary in a local file and set `SUMMARY_FILE` to its path. Run the entire block in one shell invocation, including on retry. If an earlier summary lacks the marker, reuse it by skipping only the comment command.

```sh
set -eu
repo=ZataZhang/keda
issue='<PATROL_ISSUE>'
state=$(gh issue view "$issue" --repo "$repo" --json state --jq .state)
if [ "$state" = OPEN ]; then
    posted=$(gh issue view "$issue" --repo "$repo" --json comments --jq 'any(.comments[]; .body | startswith("## Patrol summary #'"$issue"'\n"))')
    if [ "$posted" = false ]; then
        test -s "$SUMMARY_FILE"
        { printf '## Patrol summary #%s\n\n' "$issue"; cat "$SUMMARY_FILE"; } |
            gh issue comment "$issue" --repo "$repo" --body-file -
    else
        test "$posted" = true
    fi
    gh issue close "$issue" --repo "$repo"
    state=$(gh issue view "$issue" --repo "$repo" --json state --jq .state)
fi
printf 'Patrol #%s state=%s\n' "$issue" "$state"
test "$state" = CLOSED
```

A comment alone does not complete the patrol. Report closure only after seeing `Patrol #<PATROL_ISSUE> state=CLOSED` in actual tool output. If a command fails or the result is uncertain, inspect the current state and comments before retrying. Resume the first unfinished operation without duplicating the summary. If closure remains unconfirmed, report the failing operation and its output.

## Patrol result and PR description

- If this round produces a code-fix PR, append `## Round summary (for PR description generation)` to the end of this patrol Issue body, listing for each target Issue: the related PR, the symptom and root cause, this round's fix, the actual verification commands and results, the target Issue's current state, and the remaining human decisions. Do not put this information only in an Issue comment: PR description generation reads the Issue body, the commits and the diff, not the comments.
- Only ever append at the very **end** of the body: read the current body back before writing, and after writing `## Steps`, `## Patrol result and PR description`, `## Constraints` and `## Delivery Notes` must all still be present verbatim. Do not locate a section by heading text and replace everything after it — an earlier round matched a section title quoted in backticks inside the instruction above and swallowed the body after `## Constraints`; this patrol Issue body is the single source of the requirement, and losing a section means nobody knows the constraints.
- The fix commit's title or body should carry the target Issue number and the concrete change, so that if PR description generation falls back, the commit history still explains what changed.
- The draft PR body must state the target Issue, the symptom/root cause, what was fixed, the verification results and what is left. Keep `Closes #<this patrol Issue>` so merging closes this patrol and lets the next round schedule; when the target Issue still has unfinished acceptance or pending human decisions, use only `Addresses #<target Issue>` / `Related to #<target Issue>` and never a keyword that would close the target Issue automatically.
- PR metadata does not fix itself just because the generator was fixed: when `create_draft_pr` finds an existing open PR for the branch it **returns that URL without regenerating** the title or body (see `docs/guides/agent-runner.md`). After every fix cycle, verify and refresh it yourself with `gh pr edit --title` / `--body-file`: the title is a Conventional Commits subject of ≤ 72 characters; `Closes #<this patrol Issue>` must be the bare text of the **first line** of the body — inside a ``` fence GitHub does not honour it (empty `closingIssuesReferences`), so this Issue will not close when the PR merges and the loop's "pause when the previous round is still open" rule blocks the next round; rewrite the body from the **current commit set and current verification results**, leaving no previous round's commit SHAs or "not run" conclusions behind.

## Constraints

- Only handle `agent/blocked` and `agent/failed` Issues in the Keda repository; do not widen to ordinary todos or Issues awaiting human review.
- Code fixes follow `docs/ai-standards/`, use the highest-fidelity real entry point available for verification, and submit a draft PR through the normal runner flow.
- Restore the original Issue only after the root cause is fixed and verified; when verification fails, keep the blocker and record the failure evidence.
