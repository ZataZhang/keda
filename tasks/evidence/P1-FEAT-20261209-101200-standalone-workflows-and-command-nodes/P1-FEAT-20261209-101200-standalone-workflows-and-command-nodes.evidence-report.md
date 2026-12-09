# Realistic Validation Evidence — Standalone workflows and command nodes

## Current repair candidate

All observations below are executor checks on the uncommitted repair based on HEAD `5372b04bcfc17a3d6c1834561b9d0e90a88e670d` / tree `ee0579d0c0aec1d15cd204c4622eff916386d8cc`. The replay's source/docs/tests diff SHA-256 is `f6af417794f3b19d44dc142d9623b6204b1d0c7dc098728135995a3500e9aa08`; see [metadata](rv-repair-metadata.json) and [raw-file checksums](rv-repair-sha256.txt). Neither this hash nor the local screenshots is a final committed-tree verifier verdict. The runner must rerun and publish the evidence after committing.

### Human review navigation

- **Workflow graph:** [production Console graph](rv-1-repair-console-graph.png) shows `agent.lifecycle → tool.command → wait.human_review` and the visible portion of the rework edge. The graph is horizontally scrollable; the fourth node is outside the captured viewport. [CLI raw records](rv-repair-cli-raw.json) include create, validate, show and list.
- **Run and response:** [run header](rv-2-repair-console-header.png), [rework and feedback](rv-2-repair-console-review.png), and [second render and approval](rv-2-repair-console-artifact.png) show run `07da1012-ee6b-428a-9b63-331da176b56a`. [Browser action/snapshot trace](rv-repair-console-trace.json) records navigation to that run. The output area scrolls horizontally for the full local artifact path.
- **Media and API:** the [MP4](rv-2-repair-video.mp4) is real H.264, 160×90, 1 second, SHA-256 `9fa4cc586909dc3e5a65b56dc2581a7c1891486a2adb3ae15cb63d5c69ccb9ef`. The [CLI records](rv-repair-cli-raw.json) contain the two executions and ffprobe output; the [HTTP record](rv-2-repair-http.json) contains the approval request/response (200); a fresh CLI `run-show` reports `succeeded` and `issue_number: null`.

The screenshots are **real user flow** on the production Console route, local Chromium on macOS, 1280×720, light theme, backed by the actual isolated Console HTTP server, workflow store and API. The Agent boundary is a local executable fixture; it asserts that the `--input` topic reaches its real prompt. FFmpeg is real. The HTTP approval was exercised against the production router with FastAPI `TestClient`; it is not an external/live model or a network API test.

### Automated oracles

- **rv-3:** [raw CLI interactions](rv-3-repair-cli-raw.json) show command exit 17 and stderr `rv3 failure`, the `failed` edge to recovery, terminal CLI exit 1, and an actual one-second timeout taking its `failed` edge; fresh `run-show` processes preserve both outcomes. The historical `delivery` migration test compares every run/node/attempt column, checks foreign keys and reinitializes the store.
- **rv-4:** [CLI records](rv-repair-cli-raw.json) show duplicate `--create` exit 5 and empty argv exit 2.
- **Regression:** [pytest output](rv-repair-pytest.txt): 122 passed across workflow execution/CLI, delivery workflow, PR publication, child environment and packaged operator skill tests, including credential exclusion/explicit allowance, offline resume, structured content, trigger input and Agent profile selection.
- **Other gates:** `just lint --reuse` passed on the final production source; permitted `pre-commit --all-files` checks passed with `archive-tasks` and `check-test-flag` skipped; Ruff and `mkdocs build --strict` passed. `just test` / `just lint --full` are runner follow-ups because their helper invokes forbidden `git add` and writes outside this worktree.

The replay scripts and raw artifacts are in this evidence directory but are gitignored and **not yet published**. The previous screenshots and historical report results do not prove this candidate. Run the commands in the verification plan, bind the final commit/tree, publish the raw evidence and execute the independent verifier before claiming a final PASS.

### Review finding status

1. Environment leakage: fixed in base `5372b04`; the credential exclusion and explicit allowance regressions pass in the current candidate.
2. Offline CLI resume: fixed in base `5372b04`; detached and interrupted runs resume in fresh processes without GitHub credentials.
3. Standalone structured content: fixed in base `5372b04`; content targets and the real CLI downstream consumer pass. This repair also fixes lifecycle resolution, profiles and trigger input.
4. `rv-3` raw evidence: captured locally for real CLI nonzero and timeout branches and old SQLite migration; final-tree binding and remote publication remain pending.
5. Independent verifier: a provisional reviewer ran on the base and reviewed the candidate, but the required final committed-tree verdict remains pending.
6. PR contract anchors: the current PR body already contains both the archived PRD path and `kc:merge-acceptance`; the reported missing-anchor condition is no longer present. The body still needs its stale candidate status updated by the runner.
7. Media and Console evidence: captured locally against the same repair candidate and run; remote publication and final-tree binding remain pending.

### Remaining compatibility limits

For shared CLI/API/Console identity, use `--repo-id <registered-id>`: a path-selected ad-hoc ID can differ from the registered ID. The standalone `planner` emits general text as `response`; the advertised validated `plan` output currently applies to the Issue-bound planner. The latter limitation means a standalone definition binding `plan` can validate yet fail at execution and requires a separate compatibility fix.
