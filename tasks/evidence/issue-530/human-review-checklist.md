# Human Review Checklist — Issue #530

- **Human decision:** Review the repaired hint and its validation on PR #531; accept it or request a correction before deciding whether the draft is ready.
- **Issue:** [#530](https://github.com/ZataZhang/keda/issues/530)
- **Branch / PR:** `kc/zatazhang/keda/issue-530`; [PR #531](https://github.com/ZataZhang/keda/pull/531) is open in draft. Its head is `a131aad985f5a28875f09f52ea219215944c9cae`, which already includes the hint safety and warning repairs. This checklist refresh is a separate local change awaiting the runner's commit.
- **Change:** The hint warns that Issue state, activity, and merge status have not yet been checked. A copyable delete command is shown only when the effective fetch and push URLs match uniquely and the tracking ref maps unambiguously to a remote branch; the command uses that full source ref. Otherwise the user is asked to inspect the remote configuration. Skip reason, exit code, flags, and deletion conditions remain unchanged.
- **Evidence:** `src/backend/core/use_cases/worktree_cleanup.py`, `src/backend/api/cli_helpers.py`, `tests/test_worktree_cleanup.py`, `docs/guides/agent-runner.md`, `mkdocs.yml`.

The following original and pre-PR results are historical. The later code-repair evidence is tied to the recorded source fingerprints and is now included in the PR head.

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

## Prior code-repair validation (included in commit a131aad9)

- Focused automated tests: **27 passed**. They exercise real local Git repositories and cover exact and wildcard fetch refspecs, different and multiple push URLs, `pushInsteadOf`, a URL containing a newline, same-named remote groups, ambiguous and negative refspecs, tag sources, active Issues, flag combinations, and shell formatting. Two cases also start a fresh CLI process with a narrow terminal. The tests do not push or delete any remote branch.
- An intermediate run had two fixture failures because Git automatically fetched a same-named tag and changed the displayed local branch name. The fixture now disables automatic tag fetching; the final run above passed.
- Manual real-entry checks ran `.venv/bin/kc worktree cleanup --yes --force` in isolated local repositories: the custom mapping printed `refs/heads/team/issue-40`; a different push URL printed no delete command. Both reported one skip and exit code 0.
- Ruff formatting and lint, architecture, guidelines consistency, maximum file size, jscpd and pylint duplicate-code checks passed. The strict MkDocs build passed.
- The runner prohibited `git add` and changes outside this worktree. Consequently `just test` and `just lint --full` were not run: their quality flag helper invokes `git add` and writes Git metadata outside the worktree. Focused tests and directly invoked lint/reuse checks were used instead; the full gates and test flag remain unverified for this repair.
- Windows PowerShell and cmd formatting is covered by unit tests, but native Windows execution of those hints remains unverified. Actual remote deletion was not executed for this repair.

Reproduce the focused tests from the repository root, with temporary files kept in the worktree:

```sh
mkdir -p .agent-runner/tmp .agent-runner/cache
TMPDIR="$PWD/.agent-runner/tmp" XDG_CACHE_HOME="$PWD/.agent-runner/cache" \
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q --no-testmon \
  --basetemp "$PWD/.agent-runner/tmp/pytest-hints" \
  tests/test_worktree_cleanup.py::test_cleanup_hint_uses_source_branch_from_fetch_refspec \
  tests/test_worktree_cleanup.py::test_cleanup_omits_hint_when_push_target_differs \
  tests/test_worktree_cleanup.py::test_cleanup_omits_hint_for_fetch_url_containing_newline \
  tests/test_worktree_cleanup.py::test_cleanup_omits_hint_when_remote_name_also_names_a_group \
  tests/test_worktree_cleanup.py::test_cleanup_hint_keeps_special_remote_name_shell_safe \
  tests/test_worktree_cleanup.py::test_cleanup_omits_hint_for_ambiguous_or_negative_fetch_refspec \
  tests/test_worktree_cleanup.py::test_cleanup_omits_hint_for_tracking_ref_fetched_from_tag \
  tests/test_worktree_cleanup.py::test_cleanup_hint_through_real_cli_process \
  tests/test_worktree_cleanup.py::test_cleanup_warns_before_showing_hint_for_active_issue \
  tests/test_worktree_cleanup.py::test_cleanup_hint_quotes_powershell_and_cmd_arguments \
  tests/test_worktree_cleanup.py::test_cleanup_hint_uses_posix_for_ambiguous_powershell_quotes
```

The validated source tree was based on `f378c00904c157c0f4321021eaeddee8d0a7a324`; these are the final changed code, test, and guide SHA-256 fingerprints:

```text
26c431d429551d73d054431b23243b88920a228b251c0e2015184122e9f5bfb1  src/backend/core/use_cases/worktree_cleanup.py
4cfa38df9cc3f3d21c2b3d766661f6353472c085793ccfcce9639469642237c0  src/backend/api/cli_helpers.py
13388d6977678cb312dd8b709058997e98cb9f8dd0c188b57d29afc77cc6594a  tests/test_worktree_cleanup.py
ff16a7f8f234625b3d1103260d42fecb7aa74b98d9c875e4b7fadb8b385f9963  docs/guides/agent-runner.md
```

## Current handoff verification

- On 2026-12-08, PR #531 was still open as a draft at `a131aad985f5a28875f09f52ea219215944c9cae`. The source, test, and guide fingerprints above match the current worktree.
- GitHub checks on that head: [CI](https://github.com/ZataZhang/keda/actions/runs/47882278398) and [Validation Gate](https://github.com/ZataZhang/keda/actions/runs/47882278510) succeeded. [Install smoke](https://github.com/ZataZhang/keda/actions/runs/47882278410) concluded failure: the macOS old-Python and real-install jobs were cancelled; its other executed jobs, including Windows and the macOS editable install, succeeded. These results do not cover the separate local checklist refresh.
- Re-ran the focused reproduction above with `--no-testmon` and `-p no:cacheprovider`: **27 passed**. This includes real CLI processes against isolated local repositories for a mapped source ref and a mismatched push URL, plus the unchecked-status warning and flag combinations. No remote deletion was executed in this run.
- Ruff 0.7.4 `check` and `format --check` passed for the cleanup use case, CLI helper, and focused test file. The strict MkDocs build and `git diff --check` passed for this handoff refresh.
- `just test` and `just lint --full` were not run in this handoff: the test quality flag helper invokes `git add` and writes Git metadata outside this worktree, both prohibited by the runner. Native Windows execution of the printed shell hints remains unverified.

## Remaining review and next action

Review the warning, safe-target fallback, mapped source ref, and validation limits above. After the runner delivers this checklist refresh, review the checks for the resulting PR head and decide whether to mark the draft ready or request further work. The existing PR description already includes `Closes #530`.

**Issue closing condition:** close #530 when the PR containing `Closes #530` is merged.
