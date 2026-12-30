# Verification Plan

## Scope and baseline

- PRD: `tasks/pending/P2-FEAT-20261228-032712-coordinated-merge.md`
- Worktree baseline: `f6a2e37aa9032969b2ada170ec7cfa408aded79d`
- Dependency gate: PR #877 and PR #869 both merged to `main`; the worktree baseline includes merge commit `87d6dce349bdc6bbc106bb810efdc2fb42a6e005` and dependency commit `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`.

## Required realistic validations

- rv-1: real coordinated-merge CLI across three isolated GitHub-protocol fixtures; negative control changes the third member's head and authorization after approval; expected failure is zero merges and an exact drift/authorization blocker.
- rv-2: real CLI sequential execution with second-step failure and remote-success/response-loss; a fresh process must reconcile the first two steps and never invoke step three until explicit resume.
- rv-3: race the real daemon CLI and a second coordinator against a reserved member, then cancel; confirm one writer, preserved merged history, and continued processing of an unrelated ordinary task.

No feature implementation or realistic validation has run yet. These items remain open.
