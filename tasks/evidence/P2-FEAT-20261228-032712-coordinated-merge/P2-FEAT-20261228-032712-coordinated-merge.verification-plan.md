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

The current implementation only exposes a read-only plan. A development smoke test invokes the actual worktree CLI against three local bare Git remotes and a state-driven `gh` protocol fixture; it checks missing/restored repository role, changed candidate head, remote refs, trusted comments, host pinning and request methods. A cross-repository dependency is reported as unknown without invoking the final-source fetch path, and a real reference hook serves as a negative control. This is not the rv-1 acceptance: it does not approve or execute a plan. Scripts and raw output remain local under this evidence directory. The rv-1/rv-2/rv-3 scenarios above and independent verification remain required.

The executing environment initially imported a different maintenance checkout through `PYTHONPATH`; use `PYTHONPATH=src` from the worktree for CLI and test commands, and confirm the imported module path before relying on results.
