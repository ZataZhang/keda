# Nightly docs check — Issue #601

- Issue: https://github.com/ZataZhang/keda/issues/601
- Fixed base `head_sha`: `7dad2ef30763afbbd6e8a40b855a5cb469ef9b22` (`main`, verified against `zata` remote at round start).
- Previous record: Issue #595, comment https://github.com/ZataZhang/keda/issues/595#issuecomment-7602309141. It explicitly reports no valid `checked_through_sha` (missing since #478), and left `1214a96b` and `0f7a10d4` for the next round. This is **unconfirmed history**, not a first run; no seven-day reset was used.
- `checked_through_sha`: not advanced. No valid prior checkpoint exists.
- This round reviewed 13 earliest pending first-parent commits from `1214a96b` through the fixed upper bound `7dad2ef3`, including merge-result diffs. Historical coverage before `1214a96b` remains unconfirmed and must continue next round.

## Commit and documentation review

| Commit | Behavioural review and related docs | Result |
|---|---|---|
| `1214a96b` | PRD moved to hold; documentation does not describe that task's execution state. | Checked, no difference. |
| `0f7a10d4` | New strategy documented in `ROADMAP.md`, `docs/project/agent-improvement.md`, `docs/project/verifiable-delivery-strategy.md`, and navigation. | Checked; docs present. |
| `40f45f5c` | `agent_stream_usage.py` now maps `inputTokens`, `outputTokens`, `cacheReadTokens`, `cacheWriteTokens` for assistant/result usage, preserving snake_case precedence. `docs/guides/agent-runner.md` described usage source and totals but omitted supported aliases. | Finding, fixed in this change. |
| `11826803` | Retired supervise commands and updated CLI suggestions/config defaults. README and `docs/guides/agent-runner.md` describe daemon supervision and retired commands. | Checked, docs in sync. |
| `94e337bc` | SPA mount now leaves `/api` routing to FastAPI to preserve 404/405 semantics. No API guarantee was contradicted in the API reference. | Checked, no material doc gap. |
| `8630f515` | Digital employee scope/roadmap changes and Alembic navigation addition are documented in the changed project pages and `mkdocs.yml`. | Checked, docs in sync. |
| `77e72bc3` | Evaluation-suite rationale PRDs and README wording; no production behavior changed. | Checked, no behavior doc change needed. |
| `2a77d0f9` | E2E package switched to pnpm; repository instructions and specs were updated. Existing E2E README/package metadata already use pnpm. | Checked, docs in sync. |
| `2f45ac98` | Previous docs sync; its changes are reflected in the current source/docs tree. | Checked, no new discrepancy found. |
| `11c28276` | Dashboard filters tracked observations without runtime evidence; `docs/guides/agent-runner.md` now explains the behavior and repository-monitor alternative. | Checked, docs in sync. |
| `0dd61abf` | Version-only package/lock change and test expectation updates. | Checked, no user-facing doc change needed. |
| `6344c8bf` | Dual-track routing is explained in architecture, runner, product-boundary docs and packaged skill. | Checked, docs in sync. |
| `7dad2ef3` | CI test-budget behavior changed; `docs/ai-standards/testing.md` documents elapsed-time enforcement and informational counts. | Checked, docs in sync. |

## Finding

- `40f45f5c` / `build_token_usage` → `docs/guides/agent-runner.md`, “Token 用量统计与会话续接” → the section described event sources and aggregation but not the accepted camelCase field aliases → `src/backend/infrastructure/agent_stream_usage.py` defines the four aliases and preserves an existing snake_case value → omission could make operators misdiagnose missing token usage from stream-json executors.
- Fixed by documenting aliases and precedence. Re-read against `_USAGE_CAMEL_FIELD_ALIASES` and `_coerce_standard_usage_field_names` in source.
- Previously tracked findings from #595 were checked for continued ownership and remain open; no duplicate fix was attempted: [#598, zview passes unsupported `--global`](https://github.com/ZataZhang/keda/issues/598); [#599, post-repair evidence refresh silently never runs](https://github.com/ZataZhang/keda/issues/599).

## Other scope triage

- CI: not triggered; Issue input says `success`, and the latest CI run at round start was successful.
- Refactor: checked, no actionable duplicate; `just lint --reuse` passed both jscpd and pylint duplicate-code.
- Dependencies: threshold input is 87, but `uv.lock` last changed on 2026-12-11, within the seven-day cooldown; skipped.
- Selected scope: docs.

## Verification

- `just lint --reuse` — passed (copy-paste duplication, pylint duplicate code, architecture, guideline consistency, max file lines).
- `uv lock --check` — passed (`Resolved 129 packages`).
- `git diff --check` — passed.
- `uv run mkdocs build --strict` — exited 0; full output: [mkdocs-build.log](mkdocs-build.log). Existing output includes unnav pages under prototypes, missing Black/Ruff signature formatter notice, and a broken Chinese anchor in `docs/project/product-boundaries.md`; these are outside this finding and were not changed.
- The first attempt to redirect the build log failed because `tasks/evidence/issue-601/` did not yet exist; after creating the directory, the documented build command above passed and its full output was captured.
- No tests run; change is documentation-only and makes no executable behavior change.
- Not verified: the older docs history before `1214a96b` remains unconfirmed because no valid checkpoint is available. No production behavior was re-tested; the implementation was inspected as the source of truth.

## Remaining range and time

- Remaining: all history before `1214a96b` remains unconfirmed; continue from the earliest unresolved commit in a later round. Do not advance the checkpoint until a valid continuous range is established.
- Time spent: approximately 6 minutes.
