# Human review checklist

**Human decision:** Review and accept the refactor, then merge the resulting PR. Issue #789 closes when a PR containing `Closes #789` is merged.

**Issue:** https://github.com/ZataZhang/keda/issues/789

## Change

Centralized the watchdog termination and process wait sequence used by four exception paths in `src/backend/infrastructure/process_runner.py` and `src/backend/infrastructure/process_runner_streams.py`. The helper keeps the PID reuse safe termination behavior described by Issue #278.

## Evidence

- `uv run pytest tests/test_process_runner.py -q` — 74 passed.
- `just test` — passed, 88 tests. The first run applied Ruff formatting and stopped; the rerun passed.
- `just lint --reuse` — passed, including jscpd, Pylint duplicate-code, architecture, and guideline checks.
- `git diff --check` — passed.
- The scan and docs triage record are in [the Issue comment](https://github.com/ZataZhang/keda/issues/789#issuecomment-8099859204).

## Unverified and next action

The docs-history scope was not executed because refactor had higher priority. Its range remains unconfirmed and `checked_through_sha` was not advanced. Review the four call-site replacements and merge the PR with `Closes #789` after acceptance.
