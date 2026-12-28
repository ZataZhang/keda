# Issue #827 docs check record — 2026-12-29

- Fixed upper bound: `cded8591afe778c6356db1ed0e00f7e48e26e114` (`main`). Recorded on the Issue before inspection.
- Starting point: prior loop record #796 says there is no valid `checked_through_sha`; the history is unconfirmed, not a first run. Counting reference is `7dad2ef30763afbbd6e8a40b855a5cb469ef9b22`.
- `checked_through_sha`: unavailable; not advanced. The earliest 20 commits were enumerated, but the whole batch was not behaviorally completed. Remaining range and older history are unconfirmed through the fixed upper bound.
- Round status: **partially checked; finding fixed**.

## Triage

- CI: not actionable for the Issue-provided `last_ci_status=success`; the `CI` workflow for the fixed SHA passed (run `52263548785`). A separate `Install smoke` run (`52263548713`) ended in failure because its macOS real-install job was cancelled after 15 minutes; its other executed jobs passed. No source failure was reproduced or changed.
- Refactor: not actionable. `just lint --reuse` passed both `jscpd` and `pylint-duplicate-code`, plus architecture, guideline consistency, and max-file checks.
- Docs: actionable. A strict build exposed a dead cross-reference in `docs/guides/ai-pr.md`.
- Dependencies: skipped because docs was the higher-priority actionable scope. The Issue reports 87 outdated dependencies.

## Finding and fix

- `7a74c1e24` / changed link in `docs/guides/ai-pr.md` → `docs/guides/agent-runner.md` → the source link used `#worktree-中的前端依赖node_modules`, which does not exist in the built page → source heading `## worktree 中的前端依赖（node_modules）` renders as `id="worktree-node_modules"` → readers following the worktree dependency recovery guidance landed on no section.
- Fixed the link to `agent-runner.md#worktree-node_modules` in `docs/guides/ai-pr.md`.

## Commit range and limits

The first 20 first-parent commits after the counting reference were enumerated, ending at merge `50b39ec5b7159e5b33574b01668bb0adf00b2c96`. Their change summaries include runner recovery/publication (`1ec20f96`, `e8252497`, `21a4b462`, `9b47960c`, `b8d5c33b`, `e8c5d480`, `689f9dab`), evaluation replay (`6989ade3`), CI/test-selection changes (`bde83964`, `afc04b80`), Console/workbench (`a8b57e0d`), documentation and planning commits, and the dashboard-density merge (`50b39ec5`). Existing docs were observed alongside most behavior changes, but this batch was not fully traced end to end; no no-difference conclusion or checkpoint advancement is claimed. The dead link was independently confirmed by the strict MkDocs output and traced to `7a74c1e24`.

## Verification

- `just lint --reuse` — passed: jscpd, pylint duplicate-code, architecture, guideline consistency, max-file-lines.
- `git diff --check` — passed after the fix.
- `uv run mkdocs build --strict` — passed after the fix; the dead-link warning is gone. The build still reports the existing un-navlisted prototype/source files and the optional Black/Ruff signature-formatting notice.
- Product behavior was not changed or behaviorally tested. No `just test` was run for this docs-only change.

Time spent: approximately 25 minutes.
