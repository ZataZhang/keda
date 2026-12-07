# Human Review Checklist — Issue #530

- **Human decision:** Accept this cleanup hint and proceed with the runner commit/PR handoff, or request a correction.
- **Issue:** [#530](https://github.com/ZataZhang/keda/issues/530)
- **Branch / PR:** `kc/zatazhang/keda/issue-530`; no PR has been created in this invocation. The runner handles publication after the requested commit.
- **Change:** When cleanup skips a branch because its remote ref still exists, the CLI prints a copyable remote deletion hint using the full `refs/heads/<branch>` ref. Special names receive shell-specific commands. Skip reason, exit code, flags, and deletion conditions remain unchanged.
- **Evidence:** `src/backend/core/use_cases/worktree_cleanup.py`, `src/backend/api/cli_helpers.py`, `tests/test_worktree_cleanup.py`, `docs/guides/agent-runner.md`, `mkdocs.yml`.

## Original implementation validation (commit 2b841463)

- `uv run pytest tests/test_worktree_cleanup.py -q` — focused run: 1 passed, 11 deselected by pytest-testmon.
- `just test` — full run: 5,993 passed, 3 skipped; 13m40s. After a docstring-only cleanup, the incremental run passed 1 test with 11 deselected.
- `just lint --reuse` — passed.
- `just lint --full` — passed after the test flag was updated; the pre-test invocation stopped only at the repository's `check-test-flag` gate.
- `uv run mkdocs build --strict` — passed.
- The CLI test uses `--dry-run` and confirms the worktree and local branch remain. No remote deletion command was executed.

## Pre-PR review repair validation

- `uv run pytest tests/test_worktree_cleanup.py tests/test_worktree_cli.py -q --no-testmon` — 40 passed. The tests cover cleanup flags, shell metacharacters and quotation marks in remote names, narrow output, a same-named remote tag, and formatting of the Windows shell hints.
- Real CLI processes: created three isolated repositories and bare remotes with a same-named branch and tag, using remote names `mirror;false`, `mirror"quote`, and `mirror’quote`. Ran `.venv/bin/kc worktree cleanup --yes --force` with `COLUMNS=40` and `KEDACODE_SKIP_GH_AUTH_CHECK=1` in each. All exited 0 and retained the local and remote branches. Executing each printed POSIX hint against its temporary bare remote deleted the remote branch and retained the tag and local branch. No GitHub lookup was needed for the remote-branch skip.
- `just test` — 26 passed in the testmon-selected local run; the test flag was written for the repaired code tree.
- `just lint --reuse`, `just lint --full`, `just ci-local`, `uv run mkdocs build --strict`, and `git diff --check` — passed.
- Windows PowerShell/cmd formatting was checked by unit tests, but this macOS environment cannot execute a native Windows shell; native Windows execution remains unverified.

## Remaining review and next action

Human review and GitHub PR CI remain pending because the PR has not been created. Review the separate command line and the guide update, then let the runner finish the commit/PR handoff. Ensure the PR includes `Closes #530`.

**Issue closing condition:** close #530 when the PR containing `Closes #530` is merged.
