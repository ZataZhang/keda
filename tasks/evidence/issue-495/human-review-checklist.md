# Human review checklist — Issue #495

## Human decision

Should the cancelled macOS Install smoke job be rerun, or should its cancellation be investigated first? Recommended next action: rerun the failed job in [run 46891543646](https://github.com/ZataZhang/keda/actions/runs/46891543646). If it passes, close the Issue without a PR. If it cancels again, inspect the Actions cancellation event before changing source or workflow code.

## Issue and branch status

- Issue: [#495](https://github.com/ZataZhang/keda/issues/495) — still open.
- Branch: `kc/zatazhang/keda/issue-495`.
- PR: none. No source fix was made because the failed run has no failed step to reproduce.

## What changed

This checklist records the CI investigation. No application, test, or workflow source files changed.

## Evidence and commands

- `gh run list --branch main --limit 5` — latest Install smoke run is **failure** (`46891543646`); the CI run on the same commit succeeded (`46891543636`). Rechecking showed no newer recovery.
- `gh run view 46891543646 --log-failed` — returned no failure log output. Job metadata shows the `install.sh with a too-old ambient python3 on macos-latest` job was **cancelled**, with no failed steps; the other Install smoke jobs succeeded or were skipped. See the [failed run](https://github.com/ZataZhang/keda/actions/runs/46891543646) and the [successful CI run](https://github.com/ZataZhang/keda/actions/runs/46891543636).
- `python3 -V` — `Python 3.9.6`.
- `bash install.sh --check --source pypi` — passed; selected `uv` for Python 3.9.6.
- Expected-failure probe `bash install.sh --check --source pypi --method pip` — rejected Python 3.9.6 as intended.
- `gh issue view 495 --json number,title,state,url,comments` — Issue is `OPEN`.
- `gh pr list --head kc/zatazhang/keda/issue-495 --json number,url,state` — no PR found.

The relevant workflow is [.github/workflows/install-smoke.yml](../../../.github/workflows/install-smoke.yml). It uses `cancel-in-progress: true`; the available evidence does not show that this setting caused this job's cancellation.

## Still unverified and next action

The cancellation reason and actor are unknown because the cancelled job has no failure log. The local installer checks cover its low-Python behavior, not GitHub's macOS runner setup. A human should rerun the cancelled job or inspect the Actions cancellation event; if it cancels again, capture that reason before deciding whether a workflow fix is needed.

## Issue closing condition

Close #495 without a PR only after the latest main run is confirmed successful. If rerun or subsequent evidence shows a real source/configuration failure, fix and verify it, then open the required draft PR referencing #495 and the failing run. Leave the Issue open and blocked while the cancellation remains unexplained.
