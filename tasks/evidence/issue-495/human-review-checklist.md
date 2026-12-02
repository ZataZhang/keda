# Human review checklist — Issue #495

## Decision and status

The latest main workflow has recovered. [Issue #495](https://github.com/ZataZhang/keda/issues/495) is closed, and its [recovery comment](https://github.com/ZataZhang/keda/issues/495#issuecomment-7354978495) records the result. [PR #497](https://github.com/ZataZhang/keda/pull/497) is open as a draft on `kc/zatazhang/keda/issue-495`. Its head was `7c212cc03d4073b786f1d4bce0b1ff186415545d` when checked; its generated description refers to the earlier publication head `03004f04809dbd3665fca035f852f462041a2964` and reports no tracked validation reports. GitHub showed no PR checks or reviews at that head.

The Issue's recovered-run condition requires no fix PR. The next human action is to review the recovery record and close the unnecessary draft PR rather than merge it. No rerun is required by the Issue.

## Evidence

- `gh run list --branch main --limit 5` — the latest Install smoke [run 46934357049](https://github.com/ZataZhang/keda/actions/runs/46934357049) and paired [CI run 46934357105](https://github.com/ZataZhang/keda/actions/runs/46934357105) succeeded on commit `117864ff7a38be0fbba9fd4e509171756ea00392`.
- `gh run view 46934357049 --json conclusion,headSha,url,jobs` — success, including all three macOS jobs: editable install, low ambient Python, and real install with console probe.
- `gh run view 46934357105 --json conclusion,headSha,url` — success on the same commit.
- `gh run view 46891543646 --log-failed` — no failure log output. The old [Install smoke run](https://github.com/ZataZhang/keda/actions/runs/46891543646) had a cancelled macOS low-Python job; the cancellation cause remains unknown.
- `python3 -V` reported Python 3.9.6. `bash install.sh --check --source pypi` selected `uv`; the explicit `--method pip` probe rejected that Python version as intended.
- `gh issue view 495 --json state,url,comments` — closed, with the recovery result recorded on the Issue.
- `gh pr view 497 --json body,comments,reviews,statusCheckRollup,headRefOid,isDraft,state,url` — open draft, no reviews or checks reported at the checked head. The successful main runs above validate main commit `117864ff7a38be0fbba9fd4e509171756ea00392`, not the PR head or this handoff edit. The local install probes cover only the described Python and installer selection paths; they do not reproduce the cancelled CI job.

No application, test, or workflow source changed. The earlier cancellation's cause was not established; the later successful run establishes recovery, not its cause. The Issue's closing condition was met by the successful latest main run and the recorded check result.
