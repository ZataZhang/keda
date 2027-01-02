# Nightly docs check · 2027-01-03

## Continuity

- Fixed `head_sha`: `fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d` (`main`; recorded at [Issue comment](https://github.com/ZataZhang/keda/issues/914#issuecomment-8313282672)).
- Starting point: `1ec20f96`, carried by #897 from #889. It is an ancestor of the fixed head, but no valid prior `checked_through_sha` exists.
- `checked_through_sha`: unavailable, unchanged. No checkpoint advancement is claimed.
- `git rev-list --first-parent --reverse 1ec20f96..fedcb6f5` yields 147 commits. Older history remains unconfirmed.

## Ordered source review

Compared each commit with its first parent using `git diff <sha>^1 <sha>`. The runner comparisons below use `docs/guides/agent-runner.md` at the corresponding revision. These are static checks of the named behaviors only. No mismatch was found in those comparisons.

| Order | Commit | Implementation and documentation compared |
| --- | --- | --- |
| 1 | `6989ade3` | In `cli_typer_eval.py`, `eval_replay_command` raises a general error for INCONCLUSIVE. The exit guidance in `docs/architecture/runner-behavior-eval.md` correctly requires reading the verdict for a completed regression comparison. |
| 2 | `e8252497` | `CheckFailureHistory.observe_timing` tracks consecutive attempts. The streak threshold of three agrees with the guide's extra confirmation for pytest duration changes. |
| 3 | `21a4b462` | `agent_runner_validation_publication.py` filters fresh files and drops an unchanged demo, consistent with the guide's new or changed evidence rule after repair. |
| 4 | `de34ae19` | Only the archived #599 PRD acceptance record changed. No runtime change. |
| 5 | `9b47960c` | `agent_runner_git.py::resolve_branch_base` uses merge-base against the resolved reference and stops if ancestry is missing, matching the verifier scope guidance. |
| 6 | `b8d5c33b` | The supervisor branches on `is_provider_capacity_failure` and `SupervisorCrashStats` tracks final-candidate exhaustion, matching the documented quota retry cutoff. |
| 7 | `e8c5d480` | `agent_runner_commit.py` writes the WIP prefix recognized by `unfinished_commit` for continuation, consistent with the checkpoint handoff guide. |
| 8 | `689f9dab` | `runner_recovery.py::adjusted_budget_deadline` caps rate-limit extensions at the original deadline plus one hour, matching the cumulative wait limit. |
| 9 | `bde83964` | `test_tiers.py` checks for a nav-only MkDocs diff and rejects symlinks. `testmon_seed.py` publishes and restores a shared snapshot. Compared with the CI selection and worktree cache sections in `docs/ai-standards/{testing,tooling}.md`. |
| 10 | `a8b57e0d` | Partial. `frontend-public/components/dashboard/task-workspace.tsx:99` uses a 1180px minimum media query, matching the Console split-view threshold. Search, saved views and workflow navigation remain open. |

## Correction to the previous finding

The previous round misread a sync policy as a local file inventory. The separate review of commit 14 (`fa73f648`) establishes only that local adapters were removed. It contributes no ordered coverage. At the fixed head, `scripts/shared/template/sync_template.sh` classifies both Cursor patterns as upstream-owned (420–421) and AI adapters (481–482). The default filter at 1046 excludes adapters even when upstream-owned. With `--all`, upstream-owned paths can appear when supplied by the template. Restored both patterns in the guide and clarified their scope for derived projects. The original stale-entry finding is withdrawn.

## Triage and verification

- Latest CI: success (`gh run list --branch main --limit 1` returned run `53322462042`, head `fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d`).
- Duplication scan: `jscpd src/backend --format python --min-lines 5 --min-tokens 50 --reporters console --silent` found 28 exact clone pairs (305 duplicated lines, 0.17%). Candidate review found no established high-ROI helper extraction with more than two call sites; the reported helper-like pairs were one or two locations, within the Issue's low-ROI exclusion. `pylint` is unavailable, so its alternate scan was not run.
- Dependencies: the latest lockfile upgrade commit in the inspected history is `86a4418a` (#883, Jan 1), within seven days of this round; deps scope is excluded by the Issue's churn rule.
- `git diff --check`: passed.
- `uv run mkdocs build --strict`: passed (existing warning list for non-navigation prototype/source assets; build completed successfully).
- Repair verification: loaded `_is_upstream_owned` and `_is_ai_adapter_file` from the script in Bash. Both returned success for `.cursor/commands/cursor.md` and `.cursor/rules/example.mdc`. The adapter predicate rejected `.cursor/AGENTS.md`. Reviewed the default and all-mode branches directly.
- Original round estimate: 18 minutes overall, including 5 minutes for docs.

## Remaining range

Keep the original starting point and checkpoint unchanged. Reconcile outstanding behavior in the first nine commits from `6989ade3`, finish #616, then proceed in first-parent order. The sampled checks do not establish continuous feature coverage.
