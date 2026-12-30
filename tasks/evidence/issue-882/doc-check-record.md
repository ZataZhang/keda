# #882 nightly docs check · 2026-12-31

**Partially checked, two findings fixed locally.** This supersedes the dependency decision in [the initial triage](https://github.com/ZataZhang/keda/issues/882#issuecomment-8229931015). CI reported success ([run](https://github.com/ZataZhang/keda/actions/runs/52799273290) on the later branch base), and the original all-file pylint duplicate scan passed. Docs takes priority over the 87 outdated packages. The lockfile refresh was removed.

## Continuity

- Fixed main `head_sha` = `46ad1896a5629f6af47811f3b8c8beddb58d6625`. The worktree base `87d6dce349bdc6bbc106bb810efdc2fb42a6e005` is four commits newer. Those four are outside this round.
- [#857](https://github.com/ZataZhang/keda/issues/857) skipped docs for CI. [#827](https://github.com/ZataZhang/keda/issues/827#issuecomment-8160411024), #796 and #789 carried forward [#776's partial review](https://github.com/ZataZhang/keda/issues/776#issuecomment-8074330885). #769 established no checkpoint. [#667 withdrew coverage](https://github.com/ZataZhang/keda/issues/667#issuecomment-8000519223). [#601](../issue-601/doc-check-record.md) inspected a window beginning at `1214a96b` and left earlier history unconfirmed.
- `checked_through_sha` remains **unavailable, unchanged**. No first-run reset. #601's upper bound `7dad2ef30763afbbd6e8a40b855a5cb469ef9b22` is on the fixed head's first-parent chain and serves only for counting. #827's head is not a checkpoint.
- `git rev-list --first-parent --reverse 7dad2ef3..46ad1896` yields 135 commits. Sampled the earliest 20 using first-parent diffs (`git diff <sha>^1 <sha>`), including the merge result at `50b39ec5b7159e5b33574b01668bb0adf00b2c96`. Keep all 135 pending under [#882](https://github.com/ZataZhang/keda/issues/882), including the partial batch and 115 uninspected commits starting at `9e12cbc2`, plus older unconfirmed history. Recheck these fixes and establish continuity before advancing.

## Findings in the first pending change

`1ec20f96` added the ahead-of-base check in `_recover_publish_issue_owned`. Traced the surrounding publication path from `src/backend/api/cli_parsed_commands/runner.py::run_recover_command` into `src/backend/core/use_cases/recover_publish.py`. Both discrepancies affect [the recovery guide](../../../docs/guides/agent-runner.md) under “与 pre-PR review 和 post-PR supervisor 的关系”. The inspected implementation is identical at the fixed bound and branch base.

1. The guide promised a minimal PR body if the Issue could not be read. `recover_publish_issue` raises `PublishRecoveryError` on the initial read and admission rechecks the Issue before push. The optional fallback inside `_create_recovery_draft_pr` cannot bypass either check. Operators would wait for a PR that never appears. Documented the stop and retry action separately from content generation failure.
2. The guide said enabling supervision always leads to `agent/supervising`. After publication, `_recover_publish_issue_owned` handles `PublishStage.DIRECT` before testing the supervisor setting, transitions to the review label and calls `complete_direct_pr_round`. Operators could mistake successful handoff for missing supervision. Documented both routes.

## Other checks within the sample

Checked the following slices with no additional difference. Larger commits remain partial.

| Commit | Implementation compared with guidance |
| --- | --- |
| `1ec20f96`, `e8c5d480` | Agent Runner guide, recovery and WIP sections. A positive base-relative count is required. `unfinished_commit` checks the latest first-parent non-merge subject and PRD publication SHA before push. |
| `6989ade3` | `eval_replay_command` forwards both refs and suite to `run_replay` as in `docs/architecture/runner-behavior-eval.md`. |
| `e8252497`, `21a4b462`, `9b47960c` | Agent Runner guide, repeated pytest failures, evidence refresh and verifier scope. Attempt recording uses `observe_timing`, repair compares before/after digests for new or changed files, and verifier calls `resolve_branch_base` with remote tracking preferred over local. |
| `b8d5c33b`, `689f9dab` | Agent Runner guide, capacity and rate limits. Supervisor breaks out of the current candidate's retries on provider capacity failure. Recovery storage uses `adjusted_budget_deadline` with at most one extra hour. |
| `bde83964`, `afc04b80` | `docs/ai-standards/testing.md` matches nav-only selection in `test_tiers.py`, CI's current `ci-plan` and `--no-testmon`, and opt-in elapsed-time enforcement in `check_test_budget.py`. Historical seed behavior not verified. |
| `a8b57e0d`, `50b39ec5` | Agent Runner Console workbench section. Dashboard `task-workspace.tsx` gates split mode at 1024px. The separate `page.tsx` selection callback uses `revealIssue` to focus and scroll on single-column layouts. Source inspection only. |
| `fa73f648`, `b399fda4`, `ea8c4a3a` | The consistency hook no longer requires Cursor. AGENTS.md routes to both shared and project check indexes. |
| `de34ae19`, `fe8c9f41`, `57c932ad`, `395355a3`, `c10d29d8` | Acceptance, planning, PRD publication and README/cover changes. No executable entry point changed. No product contract inferred from plans. |

## Verification

- Rechecked #601's `inputTokens` alias against `agent_stream_usage.py` and the guide. #827's `ai-pr.md` link targets the generated `worktree-node_modules` ID. Both the runner and replay guides are in `mkdocs.yml`. No navigation change needed.
- Passed `uv lock --check`, `uv run python hooks/shared/check_guidelines_consistency.py`, `uv run mkdocs build --strict`, `git diff --check` and `just test` (lint and 90 tests). Re-read the guide against the admission and handoff branches.
- `uv run pytest -q tests/test_recover_publish.py tests/test_agent_runner_closed_noop.py` passed 52 tests. The unreadable-Issue test checks both no push and no PR. `uv run pytest -q tests/test_agent_runner_direct_pr_round.py tests/test_agent_runner_direct_pr_label.py` passed 87 tests, including handoff with supervision enabled and disabled.
- No live publication, UI run or cross-platform CI claim. About four minutes for repair and verification.
