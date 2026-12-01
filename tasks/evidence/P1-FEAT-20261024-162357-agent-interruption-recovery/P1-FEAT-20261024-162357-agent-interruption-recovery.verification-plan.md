# Verification Plan — Agent Runner Interruption Recovery

- Core Issue: [#457](https://github.com/ZataZhang/keda/issues/457)
- Validation follow-up: [#464](https://github.com/ZataZhang/keda/issues/464)
- Canonical PRD: `tasks/archive/P1-FEAT-20261024-162357-agent-interruption-recovery.md`
- Evidence mode: isolated real `kc` / `gh` / Git / SQLite with a test-side TLS forge; no production network or injection switch.
- Final source identity: HEAD tree `9335302ba9091fd438be6407237fa7925b249925`; source diff SHA-256 `91383bebccdb92d6c2294ef8b68c1ecb766e28c67da09e4d8cbecbb8676c6ada`.
- Harness identity: `run_recovery_rv.py` `41e84a498194103ec6a6d2deaaf41ab964db370d11f910757fa27da651624f46`; `rv_harness.py` `38fdb61698b305478bdb5687f565cd6f08324084002ca3f0548eda6cc864e9b0`; `rv_setup.py` `6e366c98afa10da8cd17b102a3f61e4d5ccee0c28cbb0b5483d3c0e9c0c4e762`; `rv_fault_matrix.py` `698b6786e20f99ac4261356574d420bf8cdc44c3a2712b1a1f406513e9e5faa6`.

The results below are historical #464 branch results. The current checkout follows
main at `74a0359f`, which already records the maintainer's #457 acceptance. The
historical verifier identity does not cover the cross-process resend added here.

## Real-entry oracles

| ID | Command | Required observations and final result |
|---|---|---|
| rv-1 | `UV_CACHE_DIR=/private/tmp/uv-cache uv run python tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery/scripts/run_recovery_rv.py --scene stage-resume` | Five actual TLS socket drops; a fresh daemon resumed work with one Agent invocation, reused unchanged validation, invalidated it after its contract changed, and left one PR. Negative control failed on duplicate invocation as expected. |
| rv-2 | `UV_CACHE_DIR=/private/tmp/uv-cache uv run python tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery/scripts/run_recovery_rv.py --scene unknown-write` | Delayed visibility and page-2 comment lookup; server-side no-create without authoritative proof and permanently unavailable lookup stayed `unknown` with no second create; refusal before TLS/API bytes safely retried. Two local `kc run` processes produced one Agent call and one PR. Replacing a remote claim stopped business writes. A changed payload could not reuse the operation key. Strict SQLite write failure stopped before remote create with an explicit error. Negative control created a second PR and failed the uniqueness oracle. |
| rv-3 | `UV_CACHE_DIR=/private/tmp/uv-cache uv run python tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery/scripts/run_recovery_rv.py --scene human-handoff` | Five failed reconciliation reads exhausted the persisted budget and stopped business writes; the real runner saved an actionable report. An explicit permission 403 produced `needs_human` and no PR. Strict storage failure produced an explicit error and no remote create. Focused tests distinguish rate-limit 403/429 from permission 403 and prove `KeyboardInterrupt` propagates. A notification 429 was followed by one delivery of the same saved report. Negative control removed only a test copy of the runner report and failed the report-presence oracle. |

The harness uses a real local bare Git remote, SQLite, and `gh` as a subprocess routed through a test-only local HTTPS TLS proxy. The external Agent and GitHub service are deterministic fixtures. The harness never writes to a production repository. Each raw scene output records the final tree, source-diff digest, all four harness hashes, fresh Git/SQLite observations, and nonzero assertions.

## Regression and repository checks

| Check | Command and result |
|---|---|
| Evidence replay | `UV_CACHE_DIR=/private/tmp/uv-cache uv run kc evidence check --evidence tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery` — **3/3 passed** after all three negative controls were rerun against the final harness. |
| Relevant regression suite | `UV_CACHE_DIR=/private/tmp/uv-cache uv run pytest tests/test_github_client.py tests/test_agent_runner_recovery.py tests/test_agent_runner_publish.py tests/test_recover_publish.py tests/test_runner_recovery_store.py tests/test_issue_prd_publication.py tests/test_create_issue_from_prd.py tests/test_agent_runner_evidence_prune.py -q --no-testmon` — **214 passed** in 31.02 s. |
| Core scoped test entry | `UV_CACHE_DIR=/private/tmp/uv-cache JUST_LOCAL_TEST_TARGET=tests/test_runner_recovery_store.py just test` — **17 passed** in 1.48 s. |
| Repository lint and docs | `UV_CACHE_DIR=/private/tmp/uv-cache just lint --repo` — **passed**, including repo hooks and strict MkDocs build. |
| Full-suite attempt | `UV_CACHE_DIR=/private/tmp/uv-cache just test` executed 5,786 tests: **5,781 passed, 3 skipped, 2 failed**. One BrowserHost test hit sandbox `EPERM` writing under the host home; rerunning that node with a temporary writable home passed (**1 passed**). The second failure was a stale CLI test fixture missing `repo_id`; the fixture was corrected and its test plus the 214-test relevant suite passed. The full suite was not rerun. |
| Diff hygiene | `git diff --check` — passed after the final PRD and review-checklist edits. |

## Review boundary

All three `--negative-control` scenes were rerun after the final harness edit and exited 1 for their intended broken oracle: duplicated Agent invocation, duplicate remote PR after direct `gh` bypass, and missing test-copy report. `kc evidence check` then replayed all three green commands and passed their stdout assertions. Exact raw outputs are named `rv-1-stage-resume.txt`, `rv-2-unknown-write.txt`, `rv-3-human-handoff.txt`, and their `-negative-control.txt` counterparts.

A narrowly scoped `.gitignore` exception publishes the harness, manifest and raw captures for this evidence package. The original independent-verifier identity above is historical; current replay identities are in the raw outputs. Run `uv run kc evidence check --evidence tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery` from a checkout to replay. This evidence proves the test-side TLS boundary, not GitHub internal propagation, public DNS/TLS, or carrier-network causes. No screenshots or video apply to this backend/CI-only work. Do not run `just test all` locally for this ordinary delivery.

## Issue #464 review repair replay

`kc evidence check` reran all three real-entry scenes on 2026-11-30: **3/3 passed** (36.5 s, 80.0 s, 62.5 s). The published green outputs contain HEAD tree `8d5b24ed8e2630bbc28838658398221d37445173` and tracked non-evidence diff SHA-256 `8e420fbf5b7d34433da2672e3a73e65da892f395b16c768e839e3aaa64bcccd2` (the `.gitignore` publication exception). The production `src` tree is `7e103c43094aed2b36c33ff1cd41fda5665b3797` and `tests` tree is `d42a05fba3dad41c62a840b7f78bb9e6b0cce96c`; neither changed in this repair. Compare these subtree IDs with the runner's eventual commit to verify the tested code, and compare the harness hashes in each capture with the published scripts. The eventual commit tree cannot be recorded inside its own content without changing its hash.

The published negative controls and independent verifier report retain their earlier recorded identity; they were not rerun or independently re-reviewed during this documentation and publication repair. Their source and test contents were reconciled to commit `88fb1fc583a2690d7cb555b3ee5ca4240884637d` in the verifier report. The new manifest removes a machine-specific cache path; the replay used the equivalent prior commands. `uv run mkdocs build --strict` and `git diff --check` passed for this repair.


## Cross-process resend on the current main baseline

The test-side proxy refuses only connections from the real `gh pr create`
subprocess, before forwarding TLS or an API request. The claim-ownership reads
continue through the isolated forge. The first `kc run` must exit after its
bounded retries with recovery waiting and the operation still pending. The forge
must show zero create requests and zero PRs at that point.

Once the refused route is restored, a fresh daemon must confirm the pending
operation without another Agent invocation or a reset recovery budget. The forge
must end with exactly one API create and one PR. Run this in the Linux fixture
environment with a `gh` version that supports `gh api --slurp`, an installed
PRD skill, and the generated test certificate supplied via `SSL_CERT_FILE`.


The full rv-2 matrix returned success on the updated baseline. A separate replay
with the stronger same-operation-key and same-run-budget assertions also
succeeded. See [the targeted replay](rv-2-cross-process-resend.txt) for current
harness hashes, the SQLite rows, and the forge refusal events. The [read-only
probe](rv-2-cross-process-resend-probe.txt) records the earlier observed transition
from zero requests and zero PRs to one of each.


The independent review passed the targeted strict resend scenario. The host
and Linux capture produced different Git diff hashes because their abbreviated
blob IDs use eight and nine characters, respectively. Comparing the two diffs
showed differences confined to the three `index` lines. The recorded script
hashes and file changes match.

The final `kc evidence check` replay passed all three items at the configured
300-second gate limit. The three runs took 147.2 s, 239.3 s, and 94.2 s. See
[the gate output](rv-evidence-check.txt).

The current worktree passed 48 focused regressions and a strict MkDocs build.
The local repository run finished with 5,784 passed, 3 skipped and 3
failures in stall-supervision tests whose source and test files are identical
to the baseline. The three failed cases passed together on a focused rerun.
The local repository run remains recorded as failed.
