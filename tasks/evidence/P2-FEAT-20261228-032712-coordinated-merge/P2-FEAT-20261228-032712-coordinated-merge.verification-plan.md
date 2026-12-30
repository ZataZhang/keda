# Verification Plan

## Scope and baseline

- PRD: `tasks/pending/P2-FEAT-20261228-032712-coordinated-merge.md`
- Worktree baseline: `f6a2e37aa9032969b2ada170ec7cfa408aded79d`
- Dependency gate: PR #877 and PR #869 both merged to `main`; the worktree baseline includes merge commit `87d6dce349bdc6bbc106bb810efdc2fb42a6e005` and dependency commit `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`.

## Required realistic validations

- rv-1: real coordinated-merge CLI across three isolated GitHub-protocol fixtures; negative control changes the third member's head and authorization after approval; expected failure is zero merges and an exact drift/authorization blocker.
- rv-2: real CLI sequential execution with second-step failure and remote-success/response-loss; a fresh process must reconcile the first two steps and never invoke step three until explicit resume.
- rv-3: race the real daemon CLI and a second coordinator against a reserved member, then cancel; confirm one writer, preserved merged history, and continued processing of an unrelated ordinary task.

## 2026-12-31 continuation

`53e71672` has `87d6dce349bdc6bbc106bb810efdc2fb42a6e005` as its first parent; the published PRD was brought onto that post-dependency baseline. GitHub read-only queries confirmed both dependency PRs are merged into `main`. The interpretation and decision checkboxes remain user-owned.

The current implementation exposes a read-only plan and local unexecuted draft save/status/cancel, with an optional read-only refresh. A development smoke test invokes the actual worktree CLI against three local bare Git remotes and a state-driven `gh` protocol fixture; it checks missing/restored repository role, changed candidate head, remote refs, trusted comments, host pinning and request methods. It also reads and cancels a saved draft from new CLI processes and compares the preserved snapshot against a changed candidate and revoked role. Authorized cross-repository merge/acceptance observations use a fixed, version-pinned read-only query; release/deployment probes and final Stack source remain unknown without invoking the final-source fetch path. A real reference hook serves as a negative control. A separate bare-ref update is displayed as a remotely observed merge with unverified attribution. This is not the rv-1 acceptance: it does not approve or execute a plan. Scripts and raw output remain local under the worktree. The rv-1/rv-2/rv-3 scenarios above and independent verification remain required.

The executing environment initially imported a different maintenance checkout through `PYTHONPATH`; use `PYTHONPATH=src` from the worktree for CLI and test commands, and confirm the imported module path before relying on results.

## Recovery check

2026-12-31 再次只读核对：[PR #877](https://github.com/ZataZhang/keda/pull/877) 与 [PR #869](https://github.com/ZataZhang/keda/pull/869) 的公开页面均显示已合入 `main`。本地 `refs/remotes/zata/main` 为 `5c902c7f07225b8dc62eacd85ec23da5497c8ed2`；`git merge-base --is-ancestor` 对两个交付提交 `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`、`87d6dce349bdc6bbc106bb810efdc2fb42a6e005` 分别检查当前 HEAD 和该远端跟踪引用，四次退出码均为 0。`git show -s --format='%H%n%P%n%s' 53e71672` 显示第一父提交为 `87d6dce349bdc6bbc106bb810efdc2fb42a6e005`；`git diff --stat 87d6dce3 53e71672` 仅包含任务 PRD。以上证明开工基线和顺序，不证明本 Issue 的功能或验收。

The reported `just ci-local` failure was reproduced at 1004 non-empty lines in `github_pr_ops.py` and fixed by moving coordinated metadata reading to its own adapter. The same gate now passes. The current CLI additionally reports confirmed intra-plan hard dependencies, ordering conflicts and cycles; the local isolated smoke first injects a cycle and then removes it while checking real Git refs remain unchanged. This remains only preview development evidence, not rv-1.

The evidence manifest intentionally has no passed `items`: rv-1 still requires approval and an attempted execution; rv-2 requires execution and restart reconciliation; rv-3 requires a competing daemon, reservation and cancellation. `kc evidence check` currently fails on the incomplete manifest. After implementing these product behaviors, replace the pending notes with separately captured, reproducible rv-1/2/3 evidence and negative controls; the runner must perform its independent final verification.
