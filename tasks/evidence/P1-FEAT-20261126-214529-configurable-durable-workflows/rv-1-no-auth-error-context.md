# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: rv1-page-1796032429574-29706.no-auth.spec.ts >> CLI 定义从生产页面读取并展示节点详情
- Location: ../../tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1-page-1796032429574-29706.no-auth.spec.ts:4:5

# Error details

```
Error: browserType.launch: Failed to launch the browser process.
Browser logs:

<launching> /Users/zata/code/keda/.kc-worktrees/issue-458/.venv/playwright-browsers/firefox-1522/firefox/Nightly.app/Contents/MacOS/firefox -no-remote -headless -profile /var/folders/jl/9j2rmds528z0gl5xd89jmdfm0000gn/T/playwright_firefoxdev_profile-uDODaU -juggler-pipe -silent
<launched> pid=30113
[pid=30113][err] *** You are running in headless mode.
[pid=30113] <process did exit: exitCode=null, signal=SIGABRT>
[pid=30113] starting temporary directories cleanup
Call log:
  - <launching> /Users/zata/code/keda/.kc-worktrees/issue-458/.venv/playwright-browsers/firefox-1522/firefox/Nightly.app/Contents/MacOS/firefox -no-remote -headless -profile /var/folders/jl/9j2rmds528z0gl5xd89jmdfm0000gn/T/playwright_firefoxdev_profile-uDODaU -juggler-pipe -silent
  - <launched> pid=30113
  - [pid=30113][err] *** You are running in headless mode.
  - [pid=30113] <process did exit: exitCode=null, signal=SIGABRT>
  - [pid=30113] starting temporary directories cleanup
  - [pid=30113] <gracefully close start>
  - [pid=30113] <kill>
  - [pid=30113] <skipped force kill spawnedProcess.killed=false processClosed=true>
  - [pid=30113] finished temporary directories cleanup
  - [pid=30113] <gracefully close end>

```
