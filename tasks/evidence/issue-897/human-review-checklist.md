# Human review checklist · Issue #897

## Selection and review finding

CI succeeded. The installer conversion had only two independent sites. Four calls counted separate handlers twice. Both installer and desktop test files now match the base, preserving the original handlers and suite.

On base `c10c06e5` and the final tree, run `jscpd src/backend --min-lines 5 --min-tokens 20 --reporters json --output .agent-runner/scan` (4.1.1). Across 713 sources the reported clone count went from 902 to 901. Inspect the two baseline matches in [agent_stream_usage.py](../../../src/backend/infrastructure/agent_stream_usage.py) starting at 132/228 and 133/268. They overlap the same six complete lines at 135–140, 231–236 and 270–275 in three independent functions.

- `_extract_stream_usage_event`, `extract_session_id_event` and `extract_reported_model_event` now use `_parse_stream_event` for JSON decoding and object validation. Each keeps its cheap filter and field rules.
- This shared failure boundary affects usage, resume and model attribution in a module changed by #867 and #772. The five-site CLI repository lookup candidate already delegated to one resolver and repeated argument forwarding. The stream extraction removes three implementations without coupling commands.
- The sensitive final scan still matches the usage/session caller guards (142/235). Only one decoder remains. No public contract or navigation changed.
- [Docs checkpoint](doc-check-record.md) remains unchanged because refactoring qualified.

## Verification

- [Collector regression](../../../tests/test_agent_stream_usage.py) passed before and after extraction. Truncated JSON and a wrapped object yield no observations, and the next valid event populates all three fields.
- `uv run pytest tests/test_agent_stream_usage.py tests/test_desktop_companion.py -q` passed 121 tests. `just test` passed lint and 211 tests.
- `just lint --reuse` hit a nodeenv version parsing error installing the jscpd hook. Running `uv run python hooks/shared/run_jscpd_duplication_check.py src/backend/infrastructure/agent_stream_usage.py` directly with jscpd 4.1.1 passed.
- Pylint reported no candidate-touching duplicates. Its wrapper flagged a concurrent edit to this checklist during the scan. Architecture, guideline consistency and file length checks passed.
- `git diff c10c06e5 --check` passed. No live provider session was run.

Review the three preserved caller filters and the collector regression, then accept or request changes.
