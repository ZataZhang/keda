# Nightly docs check · 2027-01-01

**Partial audit. No checkpoint established.** The previous #889 assessment of positions 21–40 is withdrawn. It cannot establish coverage of the first batch.

## Continuity

- Fixed main `head_sha`: `078a098e62a88c62a3068b502bcd72fbdd7a815a` (recorded in [Issue #889](https://github.com/ZataZhang/keda/issues/889#issuecomment-8281605002)).
- `checked_through_sha`: **unavailable, unchanged**. [#601](../issue-601/doc-check-record.md) started at `1214a96b` and left earlier history unconfirmed. Its upper bound `7dad2ef3` is only a counting base.
- [#882](../issue-882/doc-check-record.md) kept all 135 commits through `46ad1896` pending. Seven more lead to the fixed head. All **142** remain pending under [#889](https://github.com/ZataZhang/keda/issues/889), plus older unconfirmed history.
- Resume at `1ec20f96`. The earliest 20 remain partial. The other 122 start at `9e12cbc2` (position 21). Do not reset the window or advance until continuous coverage is established.

## First-parent order and coverage

The first 20 entries of `git rev-list --first-parent --reverse 7dad2ef3..078a098e` match #882's sample. This is the review queue, not a list of completed checks.

`1ec20f96`, `6989ade3`, `e8252497`, `21a4b462`, `de34ae19`, `9b47960c`, `b8d5c33b`, `e8c5d480`, `689f9dab`, `bde83964`, `a8b57e0d`, `c10d29d8`, `fe8c9f41`, `afc04b80`, `fa73f648`, `b399fda4`, `ea8c4a3a`, `57c932ad`, `395355a3`, `50b39ec5`.

Rechecked both #882 corrections for `1ec20f96` at the fixed head. Followed the CLI calls in `src/backend/api/cli_parsed_commands/runner.py` to `src/backend/core/use_cases/recover_publish.py` and compared [the recovery guide](../../../docs/guides/agent-runner.md) lines 3299–3312.

1. `recover_publish_issue` raises `PublishRecoveryError` if the initial Issue read fails (lines 873–878). Admission reads it again before push (line 449). The guide correctly directs users to restore access and retry. PR body fallback cannot bypass this failure.
2. `_recover_publish_issue_owned` handles DIRECT and calls `complete_direct_pr_round` before testing supervisor enablement (lines 664–668). The guide correctly distinguishes direct review handoff from ordinary supervision.

No new discrepancy in these two paths. Diff sizes and ordering alone cannot establish behavioural coverage. For example, #882 sampled the workbench in `a8b57e0d` (216 files) and dashboard selection in `50b39ec5` (81 files against parent one). The latter also changes token accounting and the Console loops API. Complete the outstanding feature comparisons, including CI seed reuse in `bde83964`, before crediting this batch.

## Other scope decisions

- Higher-priority CI did not trigger (latest run conclusion `success`). Duplicate-code scans did not trigger the refactor scope: `pylint-duplicate-code` passed and jscpd found no duplicate on the inspected changed lines. Dependency threshold was met (`outdated_count=87`) but deps is lower priority than the partial docs audit.

## Original verification (before review)

- `uv run mkdocs build --strict`: passed; MkDocs emitted its existing list of non-navigation prototype/source assets.
- `git diff --check`: passed.
- `uv lock --check`: passed.
- `just lint --reuse`: Python duplicate detection, architecture, guideline consistency and file-size checks passed; jscpd's pre-commit environment setup failed because nodeenv could not parse `27.0.0-alpha.0.6.0`. A direct jscpd wrapper run against the inspected changed Python file passed with no duplicate on changed lines.
- `just test`: not run; this is a docs-only audit and no product files were changed.
- Time spent: approximately 12 minutes.

## Repair verification

- Compared the ordered queue with Git first-parent history and checked both documents against the pending total. Positions 39 and 40 leave 103 and 102 descendants respectively. Neither is a checkpoint.
- Passed `git diff --check` and `uv run mkdocs build --strict`. Source inspection only, no live publication or product tests during repair. Repair took about two minutes.
