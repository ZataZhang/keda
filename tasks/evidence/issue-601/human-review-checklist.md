# Human review — Issue #601

**Decision:** Confirm that the Agent Runner guide accurately documents the accepted camelCase token usage fields, then approve the draft PR for merge.

Issue: https://github.com/ZataZhang/keda/issues/601

## Change

`docs/guides/agent-runner.md` now lists `inputTokens`, `outputTokens`, `cacheReadTokens`, and `cacheWriteTokens` as accepted aliases for assistant/result usage and states that snake_case wins when both forms are present.

## Evidence

- Source: `src/backend/infrastructure/agent_stream_usage.py` (`_USAGE_CAMEL_FIELD_ALIASES`, `_coerce_standard_usage_field_names`).
- Change: `docs/guides/agent-runner.md`, “Token 用量统计与会话续接”.
- Full docs audit and limitations: [doc-check-record.md](doc-check-record.md).

## Commands run

- `just lint --reuse` — passed.
- `uv lock --check` — passed.
- `git diff --check` — passed.
- `uv run mkdocs build --strict` — exited 0. The [audit verification section](doc-check-record.md#verification) lists the existing build notices.

## Not verified

No tests or runtime behavior checks were run because this is a documentation-only change. Historical docs coverage before `1214a96b` is unconfirmed; the checkpoint was not advanced.

## Next action and closing condition

Review the single documentation change and approve merge if accurate. Issue #601 closes when its draft PR merges with `Closes #601`.
