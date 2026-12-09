# Realistic Validation Evidence — Standalone workflows and command nodes

## 人审导航 / Human Review Navigation

1. **工作流是否在真实 Console 页面呈现？** macOS 本地 Console 生产路由 `/app/repositories/lifecycle/`，截图视口 1280×720。

![真实 Console 中的 video-pipeline 工作流图](rv-1-console-workflow.png)

- 本地 gitignored 截图；打开：`open "tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/rv-1-console-workflow.png"`
- 图中显示 `agent.lifecycle → tool.command → wait.human_review` 和有界返工边。CLI 创建、校验和列表记录见 [rv-1-cli.txt](rv-1-cli.txt)。

2. **运行详情是否展示独立运行、真实媒体路径和返工意见？** 同一路由读取持久化的真实 workflow run。

![真实 Console 中的独立运行轨迹和返工意见](rv-2-console-run-detail.png)

- 本地 gitignored 截图；打开：`open "tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/rv-2-console-run-detail.png"`
- 完整真实 CLI/API 流程与 ffprobe 输出见 [rv-2-end-to-end.txt](rv-2-end-to-end.txt)；该 run 的重新启动后 JSON 状态见 [rv-2-fresh-run.json](rv-2-fresh-run.json)。截图是生产路由，不是组件预览；Console 仅只读，无响应表单。

## Repair revalidation — 2026-12-09

The repair was tested in an uncommitted worktree based on HEAD `6b436127919905081737ed0a7e6c9385547ed833` (base tree `e2cbc9a45346e6c118505f1e1fe1506b0fecec29`). The manifest below identifies the tested source, docs, and test files; it is not a Git tree or an independent verifier verdict. The runner must commit, bind the final HEAD/tree, rerun applicable gates, and publish the independent verdict.

### rv-3: actual `kc` failure branch and old delivery history

Reproduce with the `rv-3` pytest command in the verification plan. The test starts the installed `kc` executable against a newly initialized local Git fixture and a real SQLite database; each `apply`, `run`, and `run-show` is a separate process. It creates a failing command with a `failed` edge to a successful recovery node, then creates a second workflow with a terminal failure. The captured output was:

```text
RV3_CLI: command exit=17, stderr='rv3 failure', failed edge=recovery, fresh run-show preserved outputs, terminal CLI exit=1
RV3_MIGRATION: delivery run + execution + attempt rows identical; foreign keys valid
test_tool_command_timeout_is_recorded_as_failure PASSED
4 passed in 32.98s
```

The four-test run also covered detached and simulated interrupted-tool recovery through new CLI processes with GitHub credentials isolated. The legacy fixture contains an `issue_number NOT NULL` `delivery` run with an Issue, a node activation and an attempt. It compares **all columns** before and after migration, checks `PRAGMA foreign_key_check`, verifies the frozen delivery definition and repeats store initialization. Timeout was verified by a real subprocess at the command adapter boundary; the nonzero failure branch and persistence were verified through `kc`.

### Related repair checks

- `uv run pytest --no-testmon tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py tests/test_agent_runner_e2e_browser.py tests/test_kedacode_operator_skill.py -q`: **98 passed**. This includes `E2E_API_KEY` and `PLAYWRIGHT_PASSWORD` excluded unless explicitly listed, an explicitly allowed `PUPPETEER_TOKEN`, an Issue-bound resume auth/heartbeat regression, structured content success/failure, and a real CLI content-to-downstream run using a local Agent executable fixture.
- `uv run pytest --no-testmon tests/test_agent_runner_workflow.py tests/backend/test_workflow_publish_pr_tool.py -q`: **10 passed**; `tests/test_process_runner.py -k 'env_profile or sanitized_child_env'`: **3 passed**.
- `just lint --reuse`: passed. Full pre-commit on tracked files and a separate check of the new test passed with `archive-tasks` and `check-test-flag` skipped to respect the no-staging / worktree-only instructions. `uv run mkdocs build --strict` and `git diff --check` passed. `just test` and `just lint --full` were not run by this repair worker because their tree-flag helper invokes `git add` and writes Git metadata outside the worktree; runner must run them after handoff.
- The existing video fixture was rerun on the repair worktree through the installed `kc` executable. Run `934813e4-debf-4c17-b2fb-964ffcefd668` used the local Agent stub, generated and regenerated a real H.264 160×90 1-second MP4, persisted CLI rework feedback, accepted an approval with HTTP 200 through the production router mounted in FastAPI `TestClient`, and returned `succeeded` / `issue_number: null` from a fresh `kc run-show` process. FFmpeg and the fixture configuration were local; this is not a live external model call or a new Console screenshot.

### Tested candidate file manifest

Each line is `sha256  repository-relative-path`; the manifest SHA-256 is calculated over these lines in path order with a final newline. PRD/evidence record files are excluded so they can record the result without changing the tested source identity.

```text
bf06fa69bfa1153e175072233aac675bc2f30378c1c1f5ddea1f568967d30805  docs/guides/configurable-workflows.md
2b457f9ca4f4727a3dbdc2b327b0787fc2be7d4e3a8bffcf3e843212a5fe4741  src/backend/api/cli_parsed_commands/workflow.py
76d2d65caef92cbdd8d89a889780021439e839fcf7c6f3ab2f9c412a6f053c88  src/backend/core/shared/interfaces/agent_runner.py
3705d649627b9ecd95a465f7449431abbed505117b30295919ce4bcf66d9a4a7  src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md
7f160cb2049566031759d4146993b9c768657da3b59dc91f68d9924ce44d35f9  src/backend/engines/agent_runner/workflow_capability_executors.py
99d71d50a6ccec55ddb38c4dacd1843630d9b7364a56d1f121ab2141eb54452f  src/backend/engines/agent_runner/workflow_capability_results.py
98c07151bdde226f087a3dc22fd2f64c76719e1cd24d143daed400b4f5908185  src/backend/engines/agent_runner/workflow_local_capabilities.py
f940495f1ad8361842f6532f66be2ca2c72d13e9c5659da166f7257c837cfd5d  src/backend/infrastructure/child_env.py
976a105b1179efaecafdcd07c211e998effd7efdd199355d36148913e1b78e9e  src/backend/infrastructure/process_runner.py
60ef1080a9be9c51abd1fdea34b19d33726662a2fabb2489a5d91235ded7caeb  tests/test_workflow_cli_recovery.py
e6e6f303cb77d50f95b9233dcb4148b879058ae1c78a00c7949d2f31f9280f97  tests/test_workflow_execution.py
```

Manifest SHA-256: `28a2a9c021c712b81fe20285108037fa85dc20cd77e2ce0176848b78bb62c4ef`.

## Earlier validation results (before this repair)

| Oracle | Result | Evidence |
|---|---|---|
| `rv-1` | PASS — CLI 从零创建、校验、展示，并在生产 Console 路由显示流程图 | `rv-1-cli.txt`, `rv-1-console-workflow.png` |
| `rv-2` | PASS — 独立运行的 `agent.lifecycle` 调用本地受控 executable stub；真实 FFmpeg `tool.command` 生成 H.264 160×90、1 秒 MP4；CLI rework + 意见、API approved、新 CLI 进程成功读取均通过 | `rv-2-end-to-end.txt`, `rv-2-fresh-run.json`, `rv-2-ffmpeg-run.json`, `rv-2-console-run-detail.png` |
| `rv-3` | Historical adapter-only check; insufficient on its own for the required real CLI failure oracle | `rv-3-failure-migration.txt`; superseded by the repair revalidation above |
| `rv-4` | PASS — 重复创建及空 argv 均由真实 CLI 拒绝 | `rv-4-negative-cli.txt` |
| Regression gates | PASS — `just test`: 369 passed, 538 deselected；reuse/full lint、pre-commit、strict docs、frontend typecheck/ESLint 通过 | worktree validation records and verification plan |

## Boundary and verifier status

`agent.lifecycle` 使用本地 fixture executable 替代付费外部模型调用；Agent 生命周期节点本身通过 workflow CLI 与现有 agent runner 执行。旧截图对应修复前运行，本轮媒体复验没有重新截图。独立 verifier 尚未执行，见 `*.verifier-report.md`，不将 executor 检查表述为独立审查结论。
