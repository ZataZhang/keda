# 装环境与查 Agent 配置 — initialize a repository, inspect presets, introspect the command tree

## When to use

The user says 「装环境」「初始化仓库」「把这个仓库登记进来」「kc init」, 「重装 skill」「刷新 skill」「kc skill install」, 「修复 operator skill」「kc skill repair-operator」, 「安装菜单栏 App」「kc desktop install」, 「这台机器装了哪些 agent」「该用哪个 agent」「跑不起来说 CLI 不存在」「注册一个自己的 agent」, or asks what agents/models/presets exist (「有哪些模型预设」「这条命令收什么旗标」), or translates the CLI directly: `kc init` / `kc skill install` / `kc skill repair-operator` / `kc desktop install` / `kc agent list` / `kc agent setup` / `kc agent add` / `kc agent presets` / `kc agent doctor` / `kc schema`. This route also owns the two interactive surfaces: 「裸 kc 进哪个入口」「 kc session 和 kc repl 有什么区别」「起个预览」「dev server 起不起来」 — `kc session` and `kc preview start|status|stop` are documented below.

## Confirm before acting

1. **`kc init` writes** — repository config, `.gitignore` entries, installed Skills in the user skill roots, a registry entry, and a GitHub label sync. Run `kc init --dry-run` first and show the plan; only a previewed init earns the real one.
2. **Skill conflict semantics** — a prior packaged `kedacode-operator` Skill that has not been edited refreshes automatically when the user next starts a native session. User changes to managed files are preserved by default; `kc session` stops before starting the provider until the conflict is resolved. To inspect or replace one copy only, use `kc skill repair-operator --skill-dir <absolute-path> --dry-run` and, only when the user explicitly asks to replace its managed files, add `--force`.
3. **The remote template download needs network and GitHub access** — `kc init` and `kc skill install` both fetch the `prd` / `code-reviewer` template skills from the release-pinned commit. A fetch failure or timeout is retried once; if that retry also fails, no partial remote Skill is installed. `kc init` warns, installs the packaged operator Skill, and continues repository registration and label sync; explicit `kc skill install` still exits nonzero. Retry `kc skill install` after GitHub access returns. A label-sync failure during init is reported, not fatal, but the user should hear why.
4. **Repository ambiguity** — when the working directory matches several registered repositories, later commands refuse to guess; init reports the repo id it registered, and other routes pass it as `--repo-id <id>`.
5. **By default, `kc agent setup` and `kc agent add --write` write machine-level config** — the first edits the global lifecycle matrix in `~/.kedacode/config.toml`, the second appends an agent registration to the same file. Both refuse to choose for the user: preview with `kc agent setup --dry-run` (or `kc agent add` without `--write`, which only prints the TOML), then apply the choice the user named. Never run either to make a failing run "go through" by swapping the user's agent without saying so.

## Local console

The default `kc console` startup requires complete bundled dashboard assets: the panel is considered ready only when its `index.html` entry file is present, so a missing directory and a half-synced one both fail before anything listens. Run `just console-sync` from the repository root or install a release wheel that includes the assets. Use `kc console --api-only` only when an API without the web panel is sufficient; `/` will not serve the panel.

## macOS menu bar app

On the first interactive macOS `kc` invocation, the CLI may ask once whether to install the matching menu bar app. Accepting downloads the DMG for the installed CLI version and CPU architecture, checks its Release SHA-256, and copies `KedaCode.app` to `~/Applications`; it does not replace or reinstall the `uv`-managed CLI. A declined prompt can be revisited with `kc desktop install`. On Windows, the same command requires GitHub CLI to verify the NSIS installer provenance against the release workflow and version tag before silently installing it. The public DMG is ad-hoc signed and not notarized, so macOS may require the user to approve the first launch in Privacy & Security settings. See the repository's `docs/guides/desktop-companion.md` for more.

## The native executor entry (`kc session`)

Bare `kc` in a terminal **is** `kc session`: KedaCode resolves `[agent_session].default_agent` (repository `.kedacode.toml` override > machine-wide `config.toml`, default `~/.kedacode/config.toml`; `--agent` overrides one invocation), checks and refreshes the packaged operator Skill in that Agent's own Skill directory, hands the terminal over, and returns the provider's exit code unchanged. Exact prior packaged versions refresh automatically; user-edited managed files remain untouched and block startup. It does not interpret the conversation, does not change permission policy, and does not start project services. Non-TTY `kc` prints help and exits **1** so pipes and CI cannot read a wrapped failure as success. The Keda REPL that interprets Agent output stays at `kc repl` with its own `[agent_runner.repl]` section — the two entries are deliberately separate risk surfaces.

- `kc session --agent <name>` — override the default executor. The Agent must declare an `interactive` profile; otherwise the entry fails fast instead of silently falling back.
- If the installed operator Skill differs from the packaged version because a managed file was edited, `kc session` preserves it and stops before starting the provider. Preview a one-directory repair with `kc skill repair-operator --skill-dir <absolute-path> --dry-run`; add `--force` only after the user asks to replace that copy's managed files. Extra files in the Skill directory are preserved.
- `kc session` never authorizes you to start a dev server, install dependencies, or open a tunnel. The human is now talking to the provider directly; your role is the same operator Skill, nothing wider.

## On-demand project preview (`kc preview start|status|stop`)

The preview dev server starts **only when the user asked for it in the conversation**. KedaCode never guesses that intent and never starts one on entry.

- `kc preview start` — start the repository's dev server from `[agent_session.preview].argv` (an exact argv array such as `["npm", "run", "dev"]`, never shell text, so no `sh -c` path exists). With no configured argv it falls back to "the repository's single candidate plus explicit user confirmation"; pass `--confirm` in scripts only after the user confirmed.
- `kc preview status` — read-only: managed process state and its loopback URL.
- `kc preview stop` — stop the KedaCode-owned process group; never a foreign PID.

`[agent_session.preview].ready_url` must point at a loopback host (`localhost`, `127.0.0.1`, `::1`); a routable host is a **config-load error**, raised before any process spawns. A live preview already registered for the repository blocks a second `start` and names `kc preview stop` instead of double-spawning. Tunnels, external preview platforms, and "auto-start the dev server because the user might want it" are out of scope.

## Availability, guided selection, and the pre-run gate

A `config.toml` that names an agent says nothing about whether this machine has that
executable. Availability has exactly one source of truth — the registered `bin` resolved on
`PATH` — and every surface reads the same serialization, so CLI and Console never disagree.

- `kc agent list` (read-only) marks each agent `available (<resolved path>)` or
  `missing (not found in PATH)`; machine output carries `available` plus `bin_path` (`null`
  when missing). `kc agent presets` adds `agent_available` for the agent each preset binds —
  a valid preset can still point at a CLI this machine does not have.
- `kc agent setup` writes the **global layer** lifecycle matrix, offering only agents actually
  installed here, for the three stages that really invoke an agent (`implementation`,
  `verifier`, `review`). Scripted calls state the choice: `kc agent setup --agent claude --yes`,
  `kc agent setup --stage verifier --agent pi --yes`,
  `kc agent setup --stage review --preset plan --yes`. `--dry-run` is read-only (it takes no
  write lock), `--fix` removes global-layer bindings pointing at unavailable agents in one
  batch, and JSON output reports `unbind_stage_preset` — binding a bare agent first unbinds the
  stage's preset, because a preset otherwise masks the matrix forever.
- **Validation never reaches the file.** An unregistered name, an unknown stage, or a bad
  `kc agent add` block exits `USAGE(2)`; an agent that is registered but not installed here
  exits `NOT_FOUND(3)`; either way no write lock is taken and the config stays byte-for-byte.
  A non-TTY call with no explicit choice is refused as `USAGE(2)` rather than guessing an agent.
- **The pre-run gate blocks before any work.** `kc run` / the daemon check those three stages
  (presets included) *before* claiming an Issue or creating a worktree, and exit `NOT_FOUND(3)`
  naming the stage, preset, agent, and `bin`, with `kc agent setup` as the next command. The
  fallback chain deliberately does not rescue a missing primary — "this agent failed, try
  another" is not "this machine never had it". A temporary swap must be explicit (`--agent`).
- The first interactive use of `kc` may print a one-time notice on stderr pointing at
  `kc agent setup` / `kc agent list`, then write `~/.kedacode/.agent-setup-hint-shown`. It is
  suppressed for non-TTY, shell completion, machine output, `--help` / `--version`, and the
  `agent` / `completion` subcommands, and it never changes the current command's exit code.
- Custom agents come from `kc agent add <name> --bin <bin> [--arg … --prompt-delivery …
  --prompt-flag … --output-protocol …]`, which prints the TOML block by default and only
  persists it with `--write --yes`. A `bin` that is not installed yet does not block
  registration — it is a reminder on stderr (configuring the agent before installing its CLI
  is a legal order), and
  `kc agent list` confirms availability once the CLI is installed.

## Execute and never do

### CLI 升级与 daemon 恢复

1. 用 `kc registry list` 记下哪些托管 daemon 正在运行，并确认是否有手动启动的 Runner 或 Console 共用同一套 CLI。优先等在途任务结束；`kc registry stop --repo-id <id>` 会中断该仓库仍在执行的任务。手动启动的进程按原启动方式停止。
2. 按当前安装方式升级，例如 `uv tool upgrade kedacode` 或 `brew upgrade kedacode`。KedaCode 源码仓库用 `just reinstall-kc` 打包重装全局 CLI，开发调试用 `uv run kc`。用 `kc --version` 确认安装成功后再继续。
3. 用 `kc registry start` 按仓库 ID 启动原先在跑的托管 daemon。仓库级启动命令和独立 supervisor 选项见 `docs/guides/agent-runner.md` 的「启动与停止托管 daemon」一节。按原方式启动手动 Runner 和 Console，再用 `kc daemon status --json` 核对 daemon 已启动及其加载版本。

重启后，启用了崩溃对账的 daemon 会检查本机遗留的 `agent/running` 任务。worktree 完好且有可续传会话时，重新入队后接回原会话；没有可续传会话时用新会话重跑。worktree 无法解析或恢复预算耗尽时会标记失败。已有的 `agent/failed` 和 `agent/blocked` 不会因重启自动重跑。详见仓库 `docs/guides/agent-runner.md` 的崩溃对账说明。

### 协作标记升级与显式迁移

新版只读写 `kc:` 协作标记和 `KC_EXEC` 执行标记，旧标记不会被识别。
迁移在途任务前，必须在所有电脑上停止 daemon、container 和运行中的 runner；本机检查不能证明其他机器已停。
升级后先运行 `kc config migrate --repo <path>` 预演，它只列出 open Issue / PR 正文与评论的旧标记位置和数量，不写入。
已有授权且预演范围正确时，再运行 `kc config migrate --repo <path> --apply`；它只改标记前缀，其他文字不变，重复执行不会再次编辑已迁移标记。
closed 的历史条目默认不改；仅在用户需要这些历史条目时使用 `kc config migrate --repo <path> --apply --include-closed`。
同步各目标仓库的 `validation-gate.yml`，使其识别当前 `kc:realistic-validation` 清单，完成迁移后再恢复 runner。
有本机活动进程、登记 PID 或锁时，`--apply` 会拒绝；无法枚举进程也拒绝，不得绕过此检查。
新仓库使用新目录；已有旧目录继续复用，只有显式迁移且无活动 linked worktree 时才允许改名。
迁移失败时保留停机状态，检查预演与错误后再重跑；不要让新旧 runner 同时运行。

### 其他安装与配置操作

- Initialize: `kc init --dry-run`, then `kc init`.
- Refresh user-level Skills only (already-initialized repo, renamed packaged skill, or an explicit skill-refresh request): `kc skill install --dry-run`, then `kc skill install`. It never reads or writes `.kedacode.toml`, so it also works where `kc init` would stop at the existing config; it takes no repository (reject `--repo` / `--repo-id` / `--config` as a usage error).
- Repair one `kedacode-operator` copy without touching any other Agent root or remote Skill: `kc skill repair-operator --skill-dir <absolute-path> --dry-run`; add `--force` only for an explicitly requested overwrite of that copy's managed files. The path must name the exact `kedacode-operator` directory.
- Check what this machine can actually run, read-only: `kc agent list` (or `--json` for `available` / `bin_path`) — `missing (not found in PATH)` means the registration is fine and the executable is not there.
- Guide the stage choice by what is installed: `kc agent setup --dry-run [--json]` to preview, then `kc agent setup --agent <installed-name> [--stage <implementation|verifier|review>] --yes`. Pass a name the machine has; do not invent one, and do not pick a stage the user did not ask about.
- Clean up stale bindings, read-only first: `kc agent setup --fix --dry-run` then `kc agent setup --fix --yes` — it removes **global-layer** stage/preset bindings that point at agents this machine cannot run, and leaves available ones alone.
- Configure Token collection for a registered agent with `kc agent usage template stdout-jsonl` (or `session-jsonl`, `kimi`). Edit the TOML mapping and run `kc agent usage test demo --rule demo.toml --sample sample.jsonl --json` offline. The result is in `token_usage`. File samples do not check session ownership. Never use an untrusted session directory. Use `kc agent usage show demo --json` to inspect, `kc agent usage set demo --rule demo.toml` or `kc agent usage reset demo` to preview. Append `--write --yes` only for an authorized global write. Exit codes 2/3/4/5 mean invalid rule or sample, unknown agent, unsafe directory, or write conflict. For a real invocation check `usage` and `usage_observation.status` in `kc agent exec --agent demo --json OK`. Missing metrics do not change the agent exit code. Direct execution can incur costs and does not create an Issue.
- Register a custom agent: `kc agent add <name> --bin <bin> [--arg <flag> …] [--prompt-delivery argv_tail|flag|stdin] [--prompt-flag <flag>] [--output-protocol <id>]` prints the TOML block; add `--write --yes` only when the user asked to persist it.
- Inspect model presets (agent + model + reasoning effort), read-only: `kc agent presets` — lists every defined `[agent_runner.presets.<name>]` entry.
- Preview a stage's or preset's exact command line, read-only: `kc agent doctor <agent> --preset <name> --json`; `kc agent doctor --lifecycle <key>` — the nine lifecycle keys are accepted; fix/closeout without an implementer context report `follows_implementation` instead of argv.
- The agent profile listings (`kc agent doctor <agent> --all-profiles`, and the profiles shown for each registered agent) cover five profiles: `run` / `deliberate` / `generate` / `repl` / `judge`. `judge` is the tool-disabled form used by model evaluation (empty cwd, no built-in tools); only `claude` / `codebuddy` / `qoder` / `pi` declare it, and an agent without it cannot be a judge. `mcode` declares `run` / `deliberate` / `generate` / `repl` but no `judge`, because it has no switch that disables all built-in tools. Its `generate` profile is marked read-only by convention only (`read_only_enforced = false`); `--permission full` is writable and does not provide sandbox isolation. `dsh` declares `run` / `deliberate` / `generate` / `repl` but no `judge` either: it has no switch that disables all built-in tools. Its `generate` profile uses dsh's `--permission-mode read-only` sandbox and declares `read_only_enforced = true`, and it declares resume via `--session-id` (which requires the same cwd and agent preset).
- View the effective lifecycle matrix and executor fallback chain, read-only: `kc agent lifecycle list [--scope effective|global|repository] [--repo-id <id>] [--output json]` prints the nine stages with effective agent/model/effort, bound preset and per-field source; `kc agent fallback list [--scope …] [--repo-id <id>] [--output json]` prints the ordered fallback candidates with each candidate's preset and the `max_agent_switches` budget. `effective` resolves to a repository when the cwd or a selector uniquely matches one registered repo, otherwise global.
- Persist lifecycle settings, **always an explicit write scope**: `kc agent lifecycle set <stage> --preset <name> --scope global|repository [--repo-id <id>]` binds a stage to a named preset; `kc agent lifecycle unset <stage> --scope …` removes only that stage's binding in the target layer (a stage bound in the personal `.kedacode.local.toml` shows `field_sources.preset = "local_override"` / `binding:local-override` and is read-only here: repository-scope `set`/`unset` on it exits 2 naming that file — tell the user to edit it directly); `kc agent preset set <name> --agent <a> [--model <id>] [--reasoning-effort <v>] --scope …` upserts a preset triple (omitted flags mean "do not set that field"). Writes go to global `config.toml` or the named repository `.kedacode.toml`; repository writes require `--repo-id`/`--repo`, `--scope global` refuses those selectors (usage error, nothing written), preset names are trimmed before they are written, and a missing scope, unknown stage/preset/agent, or a preset whose agent mismatches fail before touching the file. An unset/delete that **cannot take effect in the target layer** — unbinding a stage only bound in the other layer, or deleting a preset the target file never declares — is a usage error (exit 2) naming the layer to edit, not a silent success: nothing is written, so the stage keeps the binding the user meant to remove. Multi-section saves (preset definitions plus stage bindings, candidate chain plus budget) land in a single read-modify-write, so a failed save leaves the file byte-for-byte unchanged; a target file that is not valid TOML is reported as a general error (exit 1) telling the user to repair it, never silently rewritten. Each write holds a per-file lock (`<config>.lock`) across "read baseline → validate → write", so two concurrent writers cannot drop each other's keys or replace the candidate array from a stale snapshot; a write that finds that lock still busy after the bounded wait exits 5 (conflict) with the file unchanged — re-run the command rather than assuming it partially applied.
- Edit executor fallback candidates: `kc agent fallback candidate add --agent <a> [--preset <p>] [--position <n>] --scope …`, `… preset set <position> --preset <p>` / `preset unset <position>`, `… remove <position>`, `… move <position> --to <n>` — candidates are ordered `(agent, preset)` pairs, the same agent may repeat with a different preset, an exact duplicate is rejected, and `max_agent_switches` counts candidate steps. A candidate's preset applies only when the chain actually reaches it. Write target follows `--scope`: `--scope global` writes the machine-level `config.toml` (the chain every repository inherits); `--scope repository --repo-id <id>` writes `[[agent_runner.runner.agent_fallback_candidates]]` into **that repository's** `.kedacode.toml`, where a non-empty array takes the chain over wholesale for that repo — the command materializes the currently effective chain (plus that repo's `max_agent_switches`) into the repo file, after which the repo no longer follows machine-level edits. Use `--scope global` unless the user explicitly wants a per-repository chain; the Console saves fallback candidates and the switch budget to the selected scope.
- When any flag, default, or enum is unknown to you, introspect instead of guessing: `kc schema --json` is derived from the live command tree.
- `kc agent lifecycle list` and `kc agent setup` emit one advisory on stderr if any of verifier, review, and supervisor share implementation's explicit effective model ID. The advisory leaves JSON output and exit codes intact.
- Never run `kc init --force` to "fix" an installation problem — skill refresh has its own entry in `kc skill install`; treat `presets` / `doctor` / `schema` / `lifecycle list` / `fallback list` / `agent list` as read-only, and treat `lifecycle set/unset` / `preset set` / `fallback candidate …` / `agent setup` (without `--dry-run`) / `agent add --write` as persistent writes that need an explicit `--scope` (and `--repo-id` for repository writes) — never let a bare one-shot `--preset/--model/--reasoning-effort` be mistaken for a persistent command, and never write these without the user asking to persist it.

## Recovery

- A conflict report from `kc session`, `kc init`, or `kc skill install` means the modified Skill files were preserved — nothing was lost; use the one-directory repair command and act only on the user's explicit overwrite request.
- `kc init` refusing to run because `.kedacode.toml` already exists is not an installation failure: run `kc skill install` for the Skill side, and reserve `kc init --force` for a genuine config rebuild (it rewrites the whole file).
- A wrong repo id registered at init: re-run `kc init --dry-run` to see the current registration before deciding.
- `kc run` / the daemon exiting `NOT_FOUND(3)` with a stage, preset, agent, and `bin` named in the message is a **pre-work** refusal: nothing was claimed and no worktree was created. Install that CLI, or ask the user which installed agent to bind (`kc agent list`, then `kc agent setup`); `kc agent setup --fix` clears global-layer bindings this machine cannot honor. Do not paper over it by editing the fallback chain — the fallback ladder means "this agent failed", not "this machine never had it".
- `kc agent setup` refusing with `USAGE(2)` (unregistered name, unknown stage, no choice on a non-TTY pipe) or `NOT_FOUND(3)` (registered but not installed) wrote nothing; correct the choice and re-run, no cleanup needed.

## Related

Once the environment is set up, everyday operations start from the routing table in the main file — most commonly 建 issue (`${CODEBUDDY_SKILL_DIR}/references/create-issue.md`).


For an initialized repository, run `kc agent setup --local --dry-run --json` from its checkout. Report its effective implementation executor and binaries found on PATH. Reuse a valid choice or ask the user to choose an installed executor. After confirmation, use `kc agent setup --local --agent <name> --yes` to write the Git-ignored personal override. An empty candidate list is compatible with completing CLI installation. PATH discovery does not verify startup, authentication or model access.

## 本地评测

For an offline comparison on macOS/Linux, use
`kc eval replay --suite recovery-behavior --baseline main --candidate HEAD --output-dir ./replay-result --json`.
Use `--suite supervisor-ci-resume` to compare two daemon polls with pending and completed checks on a non-workflow PR. Use `kc eval show keda-refactor-review` for the separate paired review tasks. Calibrate both before live scoring.
Use only trusted local commits with compatible dependencies. `--repo PATH` selects the source checkout.
Uncommitted edits are excluded. The output directory must be new.
Each cell runs real Issue orchestration with controlled agent and check responses, a local GitHub fixture
and a bare Git remote. This does not call a live model or sandbox untrusted code.
Read `verdict` and per-case `evidence` in `report.json`. Exit 0 includes `REGRESSION`, `NO_GAIN`
and `IMPROVED`. Missing evidence yields `INCONCLUSIVE` and a nonzero exit unless regression is already
proven. Never infer permission to adopt, publish or merge from an offline result.

Use `kc eval suites --json` to inspect versioned suites in the selected checkout. Pass `--repo <path>`
when running from outside it. Reading suites or a report does not start model calls.

1. Run `kc eval calibrate --suite keda-behavior-v2 --case console-port-reuse --output-dir /tmp/keda-calibration`.
   Each case requires three valid empty-patch failures and three reference-patch passes. Keep the directory for the next step.
2. When the user authorizes real model use, run
   `kc eval run --live --suite keda-behavior-v2 --case console-port-reuse --calibration /tmp/keda-calibration --output-dir /tmp/keda-live`.
   A run requires calibration for the same suite content and Git bases. Add `--review-preset <name>`
   to add a fourth workflow with a different review preset. The implementation preset and total per-cell budget stay matched.
3. Read `kc eval report /tmp/keda-live --json` for completed cells, valid scores, patch passes, and
   passes that also finished delivery. No model invocation is needed to rebuild reports.

Execution and calibration require macOS/Linux. GitHub issue and PR operations in the benchmark use
local fixtures. A finished matrix may contain wrong answers or timeouts. Exit 1 instead indicates
failed calibration or missing/invalid benchmark data. Check per-cell logs before interpreting scores.
Use unique output directories so earlier records remain available.

## Orchestrator routing (kc vs native CLI)

Authoritative rules live in the repository doc [产品边界 · 主 Agent 与执行器调用边界](docs/project/product-boundaries.md#主-agent-与执行器调用边界) when this skill ships inside the keda tree; otherwise treat the following as the operator contract.

| Intent | Use | Never |
|---|---|---|
| Implement / fix / review / supervise an Issue | `kc run`, `kc handoff`, `kc logs --issue` | Start `kc run` for a read-only “what’s the status?” request |
| Mid-run extra requirements or executor change | `kc handoff --issue <N> …` | Expect hot injection into a running `codex exec` / `kc agent exec` child |
| Delivery phase heartbeat while you own the `kc run` process | `kc run --progress` (read stderr `KC_PROGRESS`) | Treat phase heartbeats as domain-level partial results |
| Interactive streaming with the provider | Native agent CLI or `kc session` | `kc agent exec --json` when the user needs live partial output |
| One-shot preset + terminal JSON + `session_id` | `kc agent exec --json` | Default to `agent exec` for open-ended research that needs streaming |

## Direct executor invocation (`kc agent exec`)

Invoke any registered executor (such as `codex` or `claude`) directly in a working directory without GitHub Issue/PR workflow overhead:

- Default mode is writable (`run` profile); pass `--read-only` to use the read-only `generate` profile.
- Pass `--agent <name>` or `--preset <name>` (omitting both falls back to the configured `implementation` agent; conflicting `--agent` and `--preset` exits `2`).
- Pass the prompt as a positional argument, `-` for stdin, or omit it when stdin is piped.
- Always pass `--json` for programmatic callers (`agent`, `profile`, `read_only`, `cwd`, `exit_code`, `text`, `stderr`, `duration_seconds`, `session_id`, `resumed_session_id`, `reported_model`, `preset`, `requested_model`, `requested_reasoning_effort`, `usage`).
- **Not a sub-agent stream**: no incremental events during the call; for streaming or frequent partial updates, route via native CLI or `kc session` (see **Orchestrator routing** above).

Examples:

- `kc agent exec --agent codex --json` (piped stdin, writable default)
- `kc agent exec --agent codex --cwd <dir> --read-only --json`
- `kc agent exec --agent codex --model <id> --reasoning-effort <level> --json`
- `kc agent exec --preset <name> --read-only --json`
- `kc agent exec --agent codex --resume <session_id> --json`

- 执行器调用故障可走既有回退；交付验证失败、提交失败、无提交或恢复停滞在耗尽时先做只读恢复诊断。查看日志与尝试详情中的 `[kc-recovery-decision]`：continue 仅追加一次尝试，switch 才允许换执行器，human 表示有证据的人工阻塞，uncertain 保留未知原因并停止。换人不重置完整恢复预算。不要把交付失败解释为 Codex 等服务不可用。

- Verifier diversity is advisory for explicit selections: a stage agent, preset, legacy verifier setting, or one-time override may use the builder agent. Only auto selection requires a different agent; executor failures still use the configured fallback chain.

## Evaluation Suite Inspection

Use `kc eval suites --json` to list versioned evaluation suites. Use `kc eval show <suite_id> --json` to read one suite's description and all cases, including prompt, rationale, source, split and check recipe. Both commands are read-only; suite YAML remains the source of truth.
