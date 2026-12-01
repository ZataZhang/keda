# 最终复跑入口

三个场景均从当前 checkout 读取源码。浏览器使用真实 Console，后端经真实 CLI、Git 和 SQLite 执行；GitHub API、CI、模型进程使用隔离 fixture。将下列命令从仓库根目录执行。

```bash
uv run kc evidence check --evidence tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows
```

`evidence.json` 声明三条实际命令和各自的输出断言。`scripts/replay.py` 为每条命令启动全新 Linux 容器并在退出时回收，镜像名默认 `keda-workflow-rv:local`，可用 `KC_WORKFLOW_RV_IMAGE` 指定。镜像内需要本项目的 Python 运行依赖和可执行 `kc`、Git、OpenSSL、支持 fixture REST/GraphQL 行为的 gh（本次用 2.92.0），以及 PRD skill。仓库通过只读挂载注入，运行写入临时工作树、SQLite 和本地 TLS forge。宿主机需安装 Docker、Node、`tests/playwright-e2e` 的 npm 依赖及 Chromium；从当前 `frontend-public` 执行 `pnpm build` 生成 `out`，或用 `KC_WORKFLOW_RV_CONSOLE` 指向同源码的静态导出。

rv-1/rv-2 的 Playwright 入口为 `tests/workflows/configurable-workflows.spec.ts`。单独复跑时可执行 `python3 tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/replay.py rv-1`，将最后的参数改成 `rv-2` 或 `rv-3` 可重跑对应场景。在相同 Linux fixture 内，以 `--negative-control` 执行 `scripts/rv3_recovery_probe.py` 可观察对重复 PR 的拒绝。

## 以下为早期验证计划与阻塞记录

# Verification Plan

## Scope and current status

The requested acceptance has three realistic-validation oracles. The plan retains their production boundaries and negative controls; it does not count nearby unit tests as substitutes for CLI, daemon, browser, or cross-process behavior.

| Item | Required real entry | Negative control | Green evidence | Status |
|---|---|---|---|---|
| rv-1 | Real `kc workflow` definition commands, run consumption, and a fresh browser reading the production lifecycle page | Run `kc workflow create` on the pre-change baseline and assert the missing command; separately the page test must fail if the canonical API path or rendered node detail is absent | CLI definition and execution history, browser request path, screenshots paired with the target prototype | CLI definition slice passed; page test stopped before page assertions; full item blocked |
| rv-2 | Real CLI + SQLite + daemon; stop and restart the scheduler while a monitor node is waiting on one external task | Make the real checkpoint commit fail and assert the run is not reported as durably waiting | New process reads the same external task, cursor, deadline and history, then activates the expected successor | Not run; real harness and negative control absent |
| rv-3 | Real CLI and two independent recovery processes against a persistent local GitHub-compatible service | Make the test-side reconciliation adapter incorrectly create again and assert the remote object count becomes greater than one | Fresh remote enumeration and SQLite/API reads show one PR, one winner, the frozen original workflow revision, and a pending reconciliation when outcome cannot be confirmed | Not run; real harness and negative control absent |

## Executed gates

- `UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache just lint --reuse` — passed.
- `UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache SKIP=check-test-flag just lint --full` — passed; the post-test marker was subsequently refreshed by `just test`.
- `UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache just test` — 13 passed.
- `UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache uv run pytest tests/test_workflow_execution.py -q --no-testmon` — 13 passed.
- `UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache uv run pytest tests/test_lifecycle_agent_resolution.py tests/test_lifecycle_agent_routing.py tests/test_lifecycle_settings_local_override.py tests/test_run_verifier_agent.py tests/test_agent_runner_publish.py tests/test_agent_runner_direct_pr.py tests/test_agent_runner_recovery.py tests/test_generated_content.py tests/test_run_agent_deliberation.py -q --no-testmon` — 272 passed.
- `pnpm --dir frontend-public typecheck` — passed.
- `UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache uv run mkdocs build --strict` — passed.
- Recovery attempt 2: `UV_CACHE_DIR=.venv/uv-cache just lint --full` — passed after isolating the browser-host test runtime under pytest's `tmp_path`.
- Recovery attempt 2 targeted regression: `UV_CACHE_DIR=.venv/uv-cache uv run pytest tests/test_browser_host.py::test_browser_host_is_lazy_isolated_and_closes_on_exception -q --no-testmon` — 1 passed. The original failure was an `Operation not permitted` write to the real user's `~/.kedacode/browser-host` path; the test now patches `Path.home()` to its temporary directory. Production browser-host behavior is unchanged.
- Recovery attempt 2 full required gate: `UV_CACHE_DIR=.venv/uv-cache just test all` — 5,788 passed, 3 skipped in 509.16 seconds. The full suite completed with exit code 0.
- A real Playwright E2E attempt with isolated HOME stopped before the page test because the Chromium executable was missing under that HOME. A retry using the available browser cache exited 101 before page assertions and produced no screenshot.
- Closeout E2E command: `just e2e tests/workflows/lifecycle-settings.spec.ts --project=chromium`, with `PLAYWRIGHT_BASE_URL=http://127.0.0.1:3514`, `PLAYWRIGHT_API_BASE_URL=http://127.0.0.1:8314`, and the health URL set to the worktree backend. The repo runner reused the existing backend and started Playwright; its auth-setup browser launch failed before page assertions with `MachPortRendezvousServer ... Permission denied (1100)`. One setup test failed, ten tests did not run, and no screenshot was written.
- Recovery retry: `PLAYWRIGHT_BROWSERS_PATH=/Users/zata/Library/Caches/ms-playwright PLAYWRIGHT_BASE_URL=http://127.0.0.1:3513 PLAYWRIGHT_API_BASE_URL=http://127.0.0.1:8314 PLAYWRIGHT_HEALTH_URL=http://127.0.0.1:8314/api/v1/agent-runner/health just e2e tests/workflows/lifecycle-settings.spec.ts --project=chromium`. The runner reused ports 8314/3513, invoked Playwright, then produced no test result while the frontend port accepted connections but returned no HTTP response. It was interrupted after 155 seconds (exit 130); see `rv-1-e2e-retry.txt`. No screenshot was written.
- Browser runtime probe: the matching Chromium headless shell was present but failed at `bootstrap_check_in org.chromium.Chromium.MachPortRendezvousServer ... Permission denied (1100)`. A matching Playwright WebKit 2287 browser downloaded into the evidence scripts directory also terminated with `Abort trap: 6` before page creation; the temporary download was removed. This is an environment/browser-startup failure, not a passing page assertion.
- To avoid the unresponsive frontend listener on port 3513, a temporary dev copy of the worktree's `frontend-public/` source was served from the evidence directory on port 3514, with the real worktree backend on port 8314. The lifecycle route returned HTTP 200. This was only an HTTP response check; no browser rendered or inspected the page, so it does not count as visual evidence.
- The computer-use tool denied access to both installed browser apps (`Computer use was not approved to use Microsoft Edge` / `Safari`). No alternate screenshot was fabricated.
- Recovery attempt 2 retried the RV-1 harness with a worktree-local uv cache and dynamically selected free ports, restoring `.env.run-state` afterward. The real stack reported ready, but the Playwright entry ended with exit code 101 before page assertions and produced no screenshot. The CUA browser host was unavailable and Edge access was denied; see `rv-1-page-blocker.txt` and `rv-1-browser-access-blocked.txt`.
- Recovery attempt 5: `node tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1_real_page.mjs` used an isolated HOME inside `.venv` so local state writes stayed in the worktree. The latest attempt exited 1 before service readiness: Next reported an existing dev server on port 3513 (PID 13860). `lsof` confirmed the listener; the managed shell denied `kill -0 13860` with `operation not permitted`, so the process was left untouched. A prior isolated-HOME attempt started the real backend and frontend but the E2E entry exited 101 before page assertions. Firefox 150.0.2 was installed repository-locally; its `about:blank` launch probe aborted with `SIGABRT`. No production screenshot was captured.
- Closeout retry: `PLAYWRIGHT_TEST_RESULTS_DIR=tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/runs/rv1-production-page UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache node tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1_real_page.mjs` — the harness started the real backend and public frontend, then `just e2e` exited 101 before page assertions; no screenshot was written.
- Headed retry: `PWDEBUG=console PLAYWRIGHT_TEST_RESULTS_DIR=tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/runs/rv1-production-page-headed UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache node tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1_real_page.mjs` — same real stack and production route test, headed Playwright mode, same exit 101 before assertions; no screenshot was written. Browser-host access remains unavailable and Edge / Safari app access was denied.
- `.venv/bin/python /Users/zata/.codex/skills/prd/scripts/check_prd_acceptance_checklist.py --repo-root . --check-provided --archive-ready tasks/archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md` — passed; the blocked banner, open executor-owned items, runner-owned `[~]` gates, and blocker/follow-up fields are consistent.

## Boundaries still required

- The #457 hard dependency is archived as code, but its own Acceptance Status Banner remains `⏸️ 验证阻塞`; its validation debt is unresolved.
- The current generic `agent.lifecycle` adapter has not been shown to preserve all specialized legacy paths listed in §7.1a.
- No rv-1 overview/run screenshot or separate primary demo was produced. The latest harness could not start its stack because an existing Next dev process holds the public frontend's `.next/dev/lock`; another attempt started the real services but the E2E command exited 101 before browser assertions. Browser launch probes also failed. Results are recorded in `rv-1-page-blocker.txt` and `rv-1-browser-access-blocked.txt`. No rv-2 or rv-3 real entry or negative-control-first run was performed.
- An independent verifier has not produced a verdict. Keep executor-owned gaps open; the independent verifier item is recorded as a `[~]` runner-owned gate and must not be represented as a PASS.
