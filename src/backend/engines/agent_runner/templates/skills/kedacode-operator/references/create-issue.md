# 建 issue — create an Issue from a PRD file or a one-line request

## When to use

The user says 「把 tasks/pending/xxx.md 建成 issue」「建个 issue」「开个 Issue」「发 issue」, or translates the CLI directly: `kc issue create`. A question about whether an Issue already exists is read-only — that is the 查 issue route, not this one.

## Confirm before acting (each check has a concrete consequence)

1. **The PRD file exists and is readable** — the path is positional input to `kc issue create`; a missing or unreadable file fails before the GitHub Issue is created, so fix the input rather than treating creation as successful.
2. **The PRD does not already have a linked Issue** — read the `- GitHub Issue:` line inside the PRD file first, then double-check with `kc issue list --repo <path> --state open`. Explicit paths can resume an identified branch publication. Directory discovery skips linked files. Do not use `--force` to bypass this check casually: it replaces the PRD link with a new Issue and can leave duplicate work under the old Issue.
3. **No in-flight PR already delivers this PRD** — ask `kc backlog ci status --prd <prd-path> --repo-id <repo-id>`; if a PR for this PRD is still open, a fresh Issue re-queues work that is already moving.
4. **Whether the user wants the Issue to enter the queue now** — creating an Issue and enqueuing it (a daemon may pick it up) are different intents. PRD-path creation also back-writes the local PRD link and, by default, stages, commits, and pushes that PRD; only `--from-prompt` creation leaves local files untouched. Creation **enqueues by default**, so pass `--no-ready` when the user asked only to create the Issue and will run it explicitly later. Since enqueueing is the default, ask first when the user's wording does not make the intent clear.
5. **The working directory resolves to exactly one registered repository** — when it matches several, commands refuse to guess; pass `--repo <path>` or `--repo-id <id>` so the create targets the repo the user means.
6. **Commit the PRD with its new or changed companion files** — inspect `git status --short` and both staged and unstaged diffs; resolve the paths the PRD references, such as prototypes, design docs, diagrams, evidence scripts, and screenshots. If those files were created or changed for this PRD, include them in the same coherent commit as the PRD. Keep unrelated staged or dirty work out by selecting explicit paths; do not commit every workspace change just to capture the companions. If a referenced file is already present on the target branch and unchanged, it does not need to be recommitted.
7. **Put every required companion on the task's target history** — verify files appear in the intended commit with `git show --format= --name-only <commit>`. Default `kc issue create` uses a task branch. Pass one `--include` per companion file or directory. Direct publication requires `[agent_runner.prd] publish_strategy = "base_branch"` and a clean unrelated index. A merge conflict blocks the push and ready label. Resolve the local changes and retry the same Issue with `--recover-issue <N>` and the original selection.

## Execute and never do

**Delivery dependencies.** Use a full GitHub Issue URL or `restricted:<opaque alias>` in Delivery Dependencies or repeat `--depends-on-delivery 'https://github.com/org/alpha/issues/17 condition=accepted'` on create or dependencies set. Cross-repository edges require via-main and an enabled source bound in the machine-local delivery-sources.toml beside the registry. Never substitute a local number, disclose a private identity, or change a binding to force progress. Default merged needs a completed Issue with a unique merge into the configured repository and branch. Accepted also requires the authorized upstream reviewer’s unedited `/kc-accept <merge SHA>` after completion. Revoke, ambiguity, cycles, stale evidence or missing permission block progress. Use --no-ready to leave the task unqueued. Only use --clear-deliveries with explicit authorization to replace or remove prior references, listing all dependencies to keep.

- `kc issue create tasks/pending/<file>.md` creates and publishes the GitHub Issue, back-writes the link to the PRD, and **enqueues it by default**; add `--no-ready` when the user asked only to create it: `kc issue create tasks/pending/<file>.md --no-ready --repo <path>`.
- To override an explicit direct-push configuration, use `kc issue create tasks/pending/<file>.md --publish-to-issue-branch`; it publishes the PRD to `kc/<owner>/<repo>/issue-<N>` (confirmed legacy task branches remain supported) in an isolated Git worktree, pins the Issue's clickable PRD link to that commit, and adds `agent/ready` only after publication and metadata writes succeed. Runner lifecycle parsing reads the marker's commit even after the task branch advances; if that commit cannot be read, the Issue fails closed instead of using the branch tip.
- Creating the Issue alone is **not a completed handoff**: the deliverable includes any companion files the PRD needs to execute or review. Check the pinned commit for the PRD and companions. The source draft may remain modified locally. Repeat the same command after an interrupted request and use the original repository to reconcile an unknown create. Never assume an empty lookup means the request was lost.
- An Issue with no PRD behind it comes from a one-line request: `kc issue create --from-prompt "<一句话需求>"` — mutually exclusive with the PRD-path argument (neither or both is a usage error). Add `--require-validation` only when the user wants validation gates in the body.
- Creating an Issue **writes GitHub state**; PRD-path creation also updates and, by default, publishes the local PRD — confirm the target, readiness choice, repository, and these side effects under the hub's existing-authorization rule before running it.
- Never turn 「看看这个 PRD 有没有 issue」or any other read-only check into a create, and never invent a PRD path the user did not name.

## Recovery

- If Issue creation succeeded but PRD publication did not, use the recovery command printed by `kc issue create`, for example `kc issue create tasks/pending/<file>.md --recover-issue 42 --ready`. It reuses that Issue, checks the repository and PRD-path anchors, safely retries identical content, and refuses to overwrite different remote PRD content. Task-branch publication stores ready intent in an Issue-body marker, and the printed recovery command preserves the original request with `--ready` or `--no-ready`. When manually recovering a legacy Issue without that marker, pass the intended ready option explicitly.
- Wrong or duplicate Issue: close the extra one (`gh issue close <N> --comment "duplicate of <M>"`) and keep the one the PRD links back to; fix the PRD's `- GitHub Issue:` line if it now points at a closed Issue.
- Creation does not run an implementation Agent or create its Issue worktree. For `--from-prompt`, cleanup is GitHub-side only; for a PRD-path creation, also inspect the back-written local link and any already-published PRD commit. Correct the link through the normal authorized publication flow; do not reset Git history or discard unrelated changes.

## Target repository templates

AI content generation for PRD/prompt Issues and ordinary Draft PRs automatically reads the local repository's Issue/PR templates, including YAML Issue Forms (used as Markdown guidance). Template metadata does not change routing: the Issue/PRD commands and their gates stay exactly as documented in `docs/guides/agent-runner.md`.

- Existing ordinary PRs are reused rather than replaced; preserve template sections and human-written content in later edits.
- Disabled or failed AI generation falls back to the existing deterministic output without template guarantees, so do not describe a fallback Issue/PR body as template-compliant.
- Aggregate PRs and organization-level default templates are outside this support; do not claim the repository template was applied there.

## Related

When the user wants this Issue run right away after creation, continue with the 跑一次 route (`${CODEBUDDY_SKILL_DIR}/references/run-once.md`).

## Dependency strategy

- Create with branch continuation: `kc issue create tasks/pending/<prd>.md --depends-on 198`. If the CLI and PRD leave the strategy unspecified, the command counts the resolved, deduplicated upstream Issues. One upstream defaults to `stack` and multiple upstreams default to `via-main`. An explicit `stack` from the CLI, PRD Sequence field, or PRD marker is rejected when multiple upstreams resolve.
- Replace an existing Issue's full dependency selection: `kc issue dependencies set 199 --depends-on 198 --json`. The same default applies when `--sequence` is omitted. Use `--sequence via-main` to wait for upstream Issue closure; `stack` allows exactly one upstream and releases after an open or merged upstream-branch PR exists.
- This writes GitHub state and re-evaluates the dependency verdict while preserving existing queue readiness: an Issue that was `agent/ready` (or `agent/waiting` with `queue_ready` publication metadata) keeps `agent/ready` even when the new upstreams are unmet — ready and waiting then coexist and the runner re-evaluates later. An Issue that was neither ready nor waiting is not re-queued when dependencies become satisfied. Linked PRDs are updated locally and published as a PRD-only commit on the task branch in an isolated worktree; the Issue's pinned PRD link is updated. Confirm these effects under the existing-authorization rule before executing. Never change human-controlled, running, reviewing, failed, blocked or closed tasks through this command.
- Other body text is preserved. A conflicting remote PRD is never overwritten. Publication failure leaves the Issue dequeued; inspect the reported error and retry the same command. JSON reports `issue_number`, `depends_on`, `sequence`, `status_label` (nullable — `null` when no status label applies), `prd_path`, `prd_commit`; rejection exits 2 and execution failure exits 1.
