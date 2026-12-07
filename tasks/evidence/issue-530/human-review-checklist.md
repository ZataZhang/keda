# Human Review Checklist — Issue #530

- **Human decision:** Accept this cleanup hint and proceed with the runner commit/PR handoff, or request a correction.
- **Issue:** [#530](https://github.com/ZataZhang/keda/issues/530)
- **Branch / PR:** `kc/zatazhang/keda/issue-530`; no PR has been created in this invocation. The runner handles publication after the requested commit.
- **Change:** When cleanup skips a branch because its remote ref still exists, the CLI prints a separate, copyable `Run: git push <remote> --delete <branch>` line. Skip reason, exit code, flags, and deletion conditions remain unchanged.
- **Evidence:** `src/backend/core/use_cases/worktree_cleanup.py`, `src/backend/api/cli_helpers.py`, `tests/test_worktree_cleanup.py`, `docs/guides/agent-runner.md`, `mkdocs.yml`.

## Validation

- `uv run pytest tests/test_worktree_cleanup.py -q` — final focused run: 1 passed, 11 deselected by pytest-testmon.
- `just test` — full run: 5,993 passed, 3 skipped; 13m40s. After a docstring-only cleanup, the final incremental run passed 1 test with 11 deselected.
- `just lint --reuse` — passed.
- `just lint --full` — passed after the test flag was updated; the pre-test invocation stopped only at the repository's `check-test-flag` gate.
- `uv run mkdocs build --strict` — passed.
- The CLI test uses `--dry-run` and confirms the worktree and local branch remain. No remote deletion command was executed.

## Remaining review and next action

Human review and GitHub PR CI remain pending because the PR has not been created. Review the separate command line and the guide update, then let the runner finish the commit/PR handoff. Ensure the PR includes `Closes #530`.

**Issue closing condition:** close #530 when the PR containing `Closes #530` is merged.
