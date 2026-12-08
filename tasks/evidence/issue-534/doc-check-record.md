# Nightly docs record — 2026-12-08

- **Status:** Not executed. The backend duplicate-code scope triggered and takes priority over docs under `CI > refactor > docs > deps`.
- **Base `head_sha`:** `e8f5fb7d5c2dd9471269c06e46952723288ca461` (`zata/main`, recorded for this note).
- **Starting checkpoint:** The most recently closed loop Issue, [#529](https://github.com/ZataZhang/keda/issues/529#issuecomment-7477945488), records that the preceding Issue [#478](https://github.com/ZataZhang/keda/issues/478#issuecomment-7476670617) was closed without a doc-check record. No valid checkpoint was available in #529; this is an unconfirmed range, not a first run. The seven-day window was not applied.
- **`checked_through_sha`:** Unavailable and not advanced.
- **Commits and docs checked:** None. No documentation gap or sync conclusion is claimed.
- **Findings and unresolved items:** No behavioral docs audit was performed, so no new docs finding is asserted. The missing prior checkpoint recorded by #529 remains unresolved; the next docs round must not silently reset it to a seven-day window.
- **Remaining range:** Unconfirmed from the unknown prior checkpoint through this round's `head_sha`. The `head_sha` in #529 is an earlier upper bound, not a checked checkpoint.
- **Verification:** The behavioral docs audit was not run. The runner later completed `uv run mkdocs build --strict` successfully for the committed change; this does not establish docs-range coverage.
- **Time spent:** 0 minutes on the behavioral docs audit; approximately 3 minutes during pre-PR review inspecting prior checkpoint records.
