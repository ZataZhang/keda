## 人审导航 / Human Review Navigation

| 要看的结果 | 呈递入口与打开命令 | 十秒自查 |
|---|---|---|
| 无法自动恢复时，报告能指导人处理；离线通知不会假成功 | `tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery/rv-3-human-handoff.txt`；运行 `open "tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery/rv-3-human-handoff.txt"`。归档后可运行 `just prd review tasks/archive/P1-FEAT-20261024-162357-agent-interruption-recovery.md`。Issue #464 摘要见 `tasks/evidence/issue-464/human-review-checklist.md`。 | 查看报告中的失败步骤、成果、未知 PR 写入、恢复办法与待投递通知；该原始报告已在本报告下方摘录。 |

执行者已核对真实 runner 产物。Issue #457 已关闭，当前标签中没有 `agent/failed`；Issue #464 仍 open，分支 `issue-464`，尚未找到该分支的 PR。文件落盘不等于人工验收。

**原始证据可访问性：** 依仓库规则，RV 脚本、manifest 与 `.txt` 原始输出在 `tasks/evidence/**` 中保持本地忽略，不会随代码提交。下文保存 final source/harness 指纹、关键输出与命令；完整日志文件名可在本次执行工作区打开，干净检出不能直接重放。没有为后端任务制作截图或视频。

## Final source and harness identity

**Committed source reconciliation:** Commit `88fb1fc583a2690d7cb555b3ee5ca4240884637d` records the reviewed changes. `git diff 9335302ba9091fd438be6407237fa7925b249925 88fb1fc583a2690d7cb555b3ee5ca4240884637d -- src tests | shasum -a 256` returns the source diff digest below. Thus the reviewed source and tests match that commit; the tree identifier below is the pre-commit base, not the commit tree. Documentation-only review corrections do not change this source identity.

- `HEAD` tree: `9335302ba9091fd438be6407237fa7925b249925`
- Source diff SHA-256: `91383bebccdb92d6c2294ef8b68c1ecb766e28c67da09e4d8cbecbb8676c6ada`
- `run_recovery_rv.py`: `41e84a498194103ec6a6d2deaaf41ab964db370d11f910757fa27da651624f46`
- `rv_harness.py`: `38fdb61698b305478bdb5687f565cd6f08324084002ca3f0548eda6cc864e9b0`
- `rv_setup.py`: `6e366c98afa10da8cd17b102a3f61e4d5ccee0c28cbb0b5483d3c0e9c0c4e762`
- `rv_fault_matrix.py`: `698b6786e20f99ac4261356574d420bf8cdc44c3a2712b1a1f406513e9e5faa6`

The `HEAD` tree and source diff digest are a pair: the tree identifies the base commit while the digest binds the final tracked worktree diff used for this run. RV outputs carry the same identity. The harness was updated to discover the remote task ref after local worktree cleanup, and its duplicate-write negative control now uses the actual remote head ref. All three negative controls and green scenes were replayed after those edits.

## RV outcomes

- **rv-1 — stage resume:** Real `kc run --issue 73` suspended after five TLS socket drops. A fresh daemon reused the unchanged validation result and finished with one Agent invocation and one PR. Changing the validation command contract caused a new validation invocation without rerunning the Agent. Fresh Git and SQLite probes recorded final refs, a completed recovery run, confirmed PR/push operations, and a passed validation stage. See `rv-1-stage-resume.txt`.
- **rv-2 — unknown write and fault matrix:** The forge observed one create request and one PR after delayed visibility. A connection refused before TLS/API bytes safely retried to one confirmed PR. A server-side no-create result without authoritative negative proof and an unqueryable result remained unknown with one create request and zero PRs. The claim marker was found on page 2 after 100 comments. Two simultaneous real `kc run` processes shared one SQLite store: Agent invocations=1, create requests=1, PRs=1, exits=0/5. Replacing the remote claim after the local Agent reached a barrier produced a claim-loss diagnostic, zero business PR writes, zero PRs, and no pushed task refs. A test-side SQLite trigger caused an explicit strict-storage error before remote create. Five focused store tests covered CAS concurrency, claim loss before/after CAS, changed-payload key conflict, and transaction failure. The direct-`gh` negative control created a second PR and failed the uniqueness oracle. See `rv-2-unknown-write.txt`.
- **rv-3 — human handoff and fault matrix:** Five failed reconciliation reads exhausted the persisted budget and stopped business writes. A real runner report retained the failure step, completed work, unknown PR operation, retry budget, next step and recovery entry. A permission 403 was persisted as rejected and entered `needs_human` with one rejected create, zero PRs, and a local auth report. A strict-storage failure exited 1 with an explicit diagnostic and zero remote create requests. Six focused tests covered rate-limit 403/429 versus permission 403, typed denied-create behavior, strict SQLite failure and `KeyboardInterrupt` propagation. A notification 429 was followed by one delivery of the same saved report body. See `rv-3-human-handoff.txt`.

The real runner report included:

> - 失败步骤：`ready` / `outcome_unknown`
> - 已完成成果：保留故障前已落盘的 worktree、commit 与通过验证的阶段；未持久化的内容不会被视为已完成。
> - 未知或未完成的对外写入：`draft_pull_request_create`：`unknown`。
> - 下一步：按操作键核对 GitHub 对端对象；确认已创建则保留现状，确认未创建且目标可安全补发后，运行 `kc run --issue 73`。
> - 通知状态：待投递；本地报告已保存，通知成功前不会标记为已送达。

This excerpt supports a human decision about report usability; it does not replace either Human-Confirmed checklist item.

## Negative controls and evidence replay

- `rv-1-stage-resume-negative-control.txt`: injected a duplicate Agent invocation observation; the single-invocation oracle exited 1 as expected.
- `rv-2-unknown-write-negative-control.txt`: a real `gh` command bypassed recovery and created a second PR; remote object count 2 caused the uniqueness oracle to exit 1.
- `rv-3-human-handoff-negative-control.txt`: removed only a test copy of the real report; the report-presence oracle exited 1.
- Final replay: `UV_CACHE_DIR=/private/tmp/uv-cache uv run kc evidence check --evidence tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery` — **3/3 passed** after the negative controls. It replayed each green command and checked its stable stdout assertion.

## Regression and repository checks

| Check | Result |
|---|---|
| Relevant recovery/publication/prune suite: `UV_CACHE_DIR=/private/tmp/uv-cache uv run pytest tests/test_github_client.py tests/test_agent_runner_recovery.py tests/test_agent_runner_publish.py tests/test_recover_publish.py tests/test_runner_recovery_store.py tests/test_issue_prd_publication.py tests/test_create_issue_from_prd.py tests/test_agent_runner_evidence_prune.py -q --no-testmon` | **214 passed** in 31.02 s. |
| Scoped core test: `UV_CACHE_DIR=/private/tmp/uv-cache JUST_LOCAL_TEST_TARGET=tests/test_runner_recovery_store.py just test` | **17 passed** in 1.48 s. |
| `UV_CACHE_DIR=/private/tmp/uv-cache just lint --repo` | **Passed**, including repository lint hooks and strict MkDocs. |
| `UV_CACHE_DIR=/private/tmp/uv-cache just test` full-suite attempt | **5,781 passed, 3 skipped, 2 failed** out of 5,786. One BrowserHost node failed because sandbox policy returned `EPERM` for writes under host home; the same node passed (**1 passed**) with a temporary writable home. The other failure was a stale test fake missing `repo_id`; the test fixture was updated and the test plus the 214-test relevant suite passed. Full suite not rerun. Log: `logs/test-failures/failures-20261130-191352-32095.log`. |
| `git diff --check` | Passed after final report/checklist edits. |

## Git write-entry boundary decisions

| Entry | Decision | Evidence and boundary |
|---|---|---|
| `issue_prd_publication.py::_publish_prd_commit` | Treat as Issue/PRD intake publication before task-run recovery, outside the agent-run recovery ledger. | The path creates or resumes an Issue's PRD branch in a temporary Git worktree and pushes only the target PRD; the run-scoped recovery key does not yet exist for initial intake. Existing tests cover target-only commit, staged-path rejection, push failure not marking ready, and real CLI issue-branch publication when `main` rejects the push: `tests/test_create_issue_from_prd.py::test_publish_prd_commit_contains_only_target_prd`, `::test_publish_prd_rejects_non_target_staged_changes`, `::test_publish_prd_push_failure_does_not_add_ready_label`, `tests/test_issue_prd_publication.py::test_real_cli_publishes_issue_branch_when_main_rejects_push`. This report does not claim ledger-backed recovery for that intake write. |
| `create_issue_from_prd_helpers.py::publish_prd_file` | Same Issue/PRD intake-publication boundary; retain its target-path-only Git operation. | Existing publication tests assert only the selected PRD is committed, unrelated staged changes are rejected, and ready labeling follows successful push. No recovery ledger is added because this is a separate explicit PRD publication action. |
| `agent_runner_evidence_prune.py::delete_remote_branch` | Treat as separate, explicit evidence-retention maintenance, outside task-run recovery. | The CLI defaults to dry-run; `--apply` is the only path that calls deletion. Added `tests/test_agent_runner_evidence_prune.py::test_evidence_prune_deletes_only_with_explicit_apply`, covering zero delete calls for dry-run and exactly one for explicit apply. This maintenance deletion is not represented as ledger-backed recovery. |

The recovery store's three additive tables use `CREATE TABLE IF NOT EXISTS` in the existing Console SQLite database. It has no separate Alembic migration. Added `tests/test_runner_recovery_store.py::test_recovery_store_creation_preserves_existing_console_run_records` to seed and re-read an existing `run_records` row after recovery-store initialization, while checking the three side tables.

## Verifier and human status

- Independent verifier verdict: **PASS** on the final source and harness identity; it independently replayed `kc evidence check` 3/3 and the relevant regression suite 214 passed. Full findings: `P1-FEAT-20261024-162357-agent-interruption-recovery.verifier-report.md`.
- Human-Confirmed items remain unchecked until the human reads the rv-3 report and confirms the §9.1 presentation.
- Limitation: the TLS forge proves behavior at the real local socket and `gh` subprocess boundary; it does not establish GitHub's internal propagation timing, public DNS/TLS behavior, or carrier-network causes.
- PRD map check: source paths and symbols referenced by the PRD still exist. Historical `tasks/pending/...` references were corrected to the archived PRD path. The PRD's historical `references/rv-harness-cookbook.md` is absent from the current skill installation; this run used the PRD and existing local harness instead of recreating that reference.
