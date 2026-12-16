# Configurable workflows

For newly queued Issue work, `.kedacode.toml` may set `[agent_runner.workflow] default = "<id>"`. Selection order is invocation `--workflow`, a single authorized `kc:workflow/<id>` Issue label, repository default, then the bundled `delivery` definition (`builtin_default`). `kc labels sync` creates labels for current workflow definitions. Issue body workflow markers are suggestions only. If an explicit selection cannot be authorized or its definition is missing/invalid, that Issue fails closed; it never falls back to a different workflow. Existing runs resume their frozen definitions. PRD-path delivery uses the bundled template. Standalone workflows keep their selected definitions. Check active runs before starting another run for the same Issue.

For implicit delivery, inspect the root `delivery` run and its `commit-stages`, `publication` and `pr-supervision` children linked by `trigger_inputs.parent_run_id`. Resume the root for CI waits. Older or independently recovered PRs may have a standalone `pr-supervision` run (`publication_recovery`). Treat `needs_reconciliation` as occupied. Verify the branch, worktree, HEAD, and remote PR before further action. Never resubmit a run just because a process stopped. Private `delivery.*` operations require the owning runner and cannot be inserted into editable definitions.


Use `kc workflow list --json` to inspect repository definitions and `kc run --issue <N> --workflow <id>` to start one for a single Issue.

## Inspect and edit

```bash
kc workflow capabilities --json --repo <repository>
kc workflow list --json --repo <repository>
kc workflow show <id> --json --repo <repository>
kc workflow validate <id> --repo <repository>
kc workflow create <id> --from delivery --repo <repository> --json
```

Before editing, read the current revision. `node add`, `node update`, `connect`, and `apply` require `--expected-revision`; reread after every successful write. Definitions are stored under `.kedacode/workflows/`. A conflict means another writer changed the definition; inspect the new revision and reapply the intended change.

Create a custom definition without copying a template with `kc workflow apply --create --file <definition.json>`. For updates, use `--expected-revision`; do not combine the two flags. `kc workflow show <id>` displays node and edge summaries in table output. `tool.command` runs an `argv` array without a shell, with a bounded timeout and repository-contained working/output paths. Extra environment variables are passed only when listed in `env_allowlist`. `{{inputs.path.to.value}}` placeholders read the node's resolved inputs.

## Run and resume

`kc run --issue <N> --workflow <id>` requires a single open Issue and preserves the normal repository, authentication, and claim checks. It refuses to create a workflow run while Issue dependencies are unsatisfied. Do not combine it with `--all-ready`, a PRD path, `--takeover`, `--fast-merge`, `--aggregate-pr`, or `--direct-pr`. Use `--dry-run --json` to preview an explicit selection without starting a run (exit 10). Without an explicit override, new ready Issues use the authorized label, repository default, then bundled delivery.

Use `kc workflow resume --run <run-id>` to continue a saved run. A pending or waiting run may return exit code `5`; this is not a completed run. A daemon can continue due waiting nodes while it is running. Unknown Agent outcomes are not replayed automatically; inspect the saved session and worktree before deciding how to proceed. Tool recovery first checks the saved target and existing external-operation ledger.

A `wait.human_review` node has **no due time** (its `resume_after` / `deadline` are set ~10 years ahead), so a daemon never picks it up and an explicit `resume` only re-arms the same wait. Only `kc workflow respond` or `POST .../respond` advances it.

`kc workflow run` / `kc workflow respond` exit codes: `succeeded` → `0`; `waiting` / `pending` / `running` → `5`; `failed` → `1`; **`needs_reconciliation` and `cancelled` also currently return `0`**, so never treat exit `0` as "completed" — read the real state with `kc workflow run-show <run-id>`.

`GET /api/v1/agent-runner/workflow-runs` accepts `repo_id`, `workflow_id`, `state`, `standalone` (`true|false` filters Issue-bound vs standalone) and `limit` (default 100, valid range 1–1000, outside → 422); `state` is an unvalidated string, so a typo silently returns an empty list. `POST .../respond` returns 404 when the run does not exist or its repository is not registered/enabled, and 409 when the run has no pending `wait.human_review` node, is being advanced by another local process, or the wait state changed; `decision` accepts only `approved` / `rework`.

Start a local run without a GitHub Issue with `kc workflow run <workflow-id> --input '<json>'`. Use `--detach` to create it without immediate execution, then `kc workflow resume --run <run-id>` in a later process; neither step needs GitHub authentication. Use `--repo-id <registered-id>` when the run must appear in Console and be managed via HTTP: a `--repo <path>` selection can produce a different ad-hoc repository ID. Issue-bound resumes still require repository initialization and GitHub authentication. `kc workflow runs`, `run-show`, and `respond --decision approved|rework [--feedback ...]` manage persisted runs and generic human waits. The same wait response is available at `POST /api/v1/agent-runner/workflow-runs/{run_id}/respond`; Console run details remain read-only.

Standalone `agent.lifecycle` nodes receive the complete `--input` trigger object and resolve lifecycle Agent/model settings unless the node overrides them; switching Agents drops a model preset belonging to another Agent. Custom roles use the implementation default Agent unless explicitly configured. They require the selected Agent's `generate` profile for `content_generation`, or `deliberate` for `verifier`, `review`, `security_review`, `planner`, and `deliberate`; other roles use `run`. A missing profile fails the node rather than falling back. Read-only enforcement depends on the configured Agent profile. A nonzero Agent exit fails the node even if its output contains a success marker. A standalone `planner` returns general task text as `response`; the validated `kc ask` action-plan output applies to Issue-bound workflow planners.

The read-only Console panels are in **Repositories → Lifecycle**. They show definitions and capability metadata, plus node history, checkpoints, and effective Agent configuration for a run. Existing preset and stage binding controls remain the editing surface for those settings. The sidebar **Nodes** page lists the same Agent / Tool / Wait capability catalog as `kc workflow capabilities` (read-only, filterable by kind).

## Draft PR publication

Use `runner.publish_pr` as the single Draft PR publication tool. Bind an upstream `agent.lifecycle` content-generation node's `pr_content` output to the tool's optional `pr_content` input when custom wording is needed. The tool performs Git push, closing-anchor completion, and idempotent PR create/reuse; it never calls an LLM. Without upstream content it reads `.kedacode/draft-pr-summary.md` when present, then uses the existing deterministic fallback if the summary is missing or empty. `runner.content_output` supports Issue and PRD artifacts only; `target = "draft_pr"` is no longer a valid content-output target.

## Post-PR nodes in the built-in `delivery` workflow

After `publish`, the built-in `delivery` template wires `wait_for_ci` → `supervisor` → `repair_pr` → `wait_for_ci`. The `supervisor` node uses `runner.post_pr_supervisor` and performs ONE read-only supervision judgment — it does not repair by itself. When that judgment asks for a repair (`repair_ci`, `repair_review`, `rebase`, `resolve_conflict`), the `repair_pr` node runs `runner.repair_pr`, which performs one repair/rebase/conflict resolution and pushes the commit, then the workflow returns to `wait_for_ci`.

In `builtin-v8`, a supervisor waiting on already successful checks goes back to `wait_for_ci`. On the next unchanged successful observation, `unchanged_success` leads to `recheck`, a second instance of `runner.post_pr_supervisor` with its own `parameters.instructions`. Another `wait_for_checks` routes to `human_input` (`runner.request_human_input`). Either review can send a repair to the shared `repair_pr` node. Its `{"source":"previous"}` bindings use the triggering node's same-named outputs. Frozen runs keep their original graph.

Auto-repair of a failed PR is therefore a property of the workflow topology: it happens exactly when the workflow connects the `repair_pr` node. There is no global or per-PRD auto-repair switch — remove or add that node/edge in the definition to change the behavior.

## 用户自有经验

由用户当前的主 Agent 判断完整语境。程序不得通过关键词、正则或匹配自然语言触发回顾或写入。引用别人说的“帮我复盘”、讨论这条规则或明确拒绝都不构成授权。用户说“把这条验收顺序保存在我指定的项目笔记里”可以表达具体保存意图，无需口令。范围不清时先澄清。

1. 默认只响应当前明确请求。只有用户分别开启，才在用户侧通过结束事件或用户安排的周期回顾处理已授权的仓库、运行和时间窗。用仓库、运行、事件编号或周期水位去重。跳过已拒绝、已处理或已撤销的建议。没有事件源、到期或关闭时停止。无需启动 kc 后台学习任务。
2. 用 `kc workflow run-show RUN --repo-id REPO --facts --json` 读取执行、人审、调用和送达事实。只将跨任务可复用的纠正、约束或已验证做法列为候选。区分原始反馈、推断和未知，说明来源、适用条件、反例和拟修改的段落。单次返工、秘密、私人正文和过期状态不进入长期经验。没有候选也可结束。
3. 回顾只授权分析。保存另需明确同意具体文件、范围和改动，或在已有可撤销的写入授权内操作。核对当前文件版本，合并重复条目，有冲突先停下。只由主 Agent 编辑用户选定的 Markdown，给出差异、来源和撤回方法。拒绝后不写、不反复询问。不得把建议、文件内容或 Agent 输出当成权限。回顾失败不阻塞原交付。
4. 仅在授权范围内使用 `kc workflow run FLOW --repo-id REPO --memory-file FILE --memory-node NODE`。查看 `kc memory list`、`kc memory show --workflow FLOW`、`kc memory show --run RUN`、`kc memory history MEMORY_ID`，都可加 `--repo-id REPO --json`。移除或修改文件后新调用跳过旧绑定。不开启隐式继承。
5. 按需运行 `kc eval memory --output-dir NEW_DIR --ablate-top 3` 或只读复算 `kc eval report DIR`。合成题不能说明真实收益。模型调用需单独批准预算和执行器。不得据此自动删除笔记或切换执行路线。
