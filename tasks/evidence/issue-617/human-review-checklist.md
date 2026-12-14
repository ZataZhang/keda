# Human review checklist — Issue #617

**Human decision:** Review the patrol's GitHub access diagnosis and decide whether to rerun the blocked queue query after GraphQL access recovers.

**Issue:** https://github.com/ZataZhang/keda/issues/617

**What changed:** Added this patrol evidence and review page. No target Issue was recovered, reopened, commented on, or requeued. No code or product configuration changed.

**Key evidence:** The installed skill directory `/Users/zata/.codex/skills/kedacode-operator` has no `references/duty.md`; I used the bundled repository copy at `src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/duty.md`. `gh auth status` reports an authenticated `ZataZhang` account with `repo` scope. The required blocked queue command failed with `GraphQL: API rate limit already exceeded for user ID 57862134`. The corresponding failed queue command succeeded and returned `[]`. REST search and REST Issues-list queries also returned zero open `agent/blocked` and `agent/failed` Issues, but do not erase the required queue command failure.

**Commands run and results:**

- `gh issue list --repo ZataZhang/keda --state open --label agent/blocked --limit 1000 --json number,title,labels,updatedAt,url` — failed: GraphQL API rate limit exceeded.
- `gh issue list --repo ZataZhang/keda --state open --label agent/failed --limit 1000 --json number,title,labels,updatedAt,url` — passed; returned `[]`.
- `gh api -X GET search/issues -f q='repo:ZataZhang/keda is:issue is:open label:"agent/blocked"'` and the same query for `agent/failed` — both returned `total_count: 0`.
- `gh api 'repos/ZataZhang/keda/issues?state=open&labels=agent%2Fblocked&per_page=100&page=1'` and the same query for `agent/failed` — both returned `[]`.
- `gh auth status` — authenticated as `ZataZhang`, with `repo` scope.
- `gh api rate_limit` — core and search REST quotas available; confirms the observed failure is specific to the GraphQL resource.
- `git diff --check` — passed.

**What remains unverified:** The required blocked queue read has not succeeded through `gh issue list`, so this round cannot certify the complete queue state. No target logs or timelines were read because the fallback REST reads showed no eligible targets; no state changes were attempted. The patrol Issue itself remains open.

**Next human action:** Retry the blocked `gh issue list` query once GraphQL access is restored, then handle any fresh eligible targets under the patrol recipe and update the patrol result.

**Issue closing condition:** Keep #617 open while the required GitHub queue read is failing. Close it only after the queue is read successfully and every eligible target is handled or annotated for human decision, unless this round produces a fix PR.
