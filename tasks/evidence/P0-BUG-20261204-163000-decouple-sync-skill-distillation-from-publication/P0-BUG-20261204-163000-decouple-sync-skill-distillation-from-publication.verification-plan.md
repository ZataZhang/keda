# Verification Plan — 解除发布路径同步 Skill 蒸馏并收紧只读生成隔离

- Core Issue: [#508](https://github.com/ZataZhang/keda/issues/508)
- Canonical PRD: `tasks/archive/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md` (archived by the runner; do not move back)
- Evidence mode: real `kc run`, real temporary Git repositories and worktrees, real `SubprocessContentGenerator` subprocesses, temporary TOML files, and isolated local HTTPS forge fixtures. Only the GitHub service and external Agent CLIs are fixtures.
- Source identity: baseline HEAD `4ccfcba93a8186f79137dc92cdd07f2a66ebd5d2`; source diff SHA-256 `8d5ed96e16acf4f39e17cac4c8ffadc47587a47cb9c7f0ce58d0338459b3feeb` over `config.toml`, `docs/guides/agent-runner.md`, `src/backend/`, and `tests/`.
- Final code commit/tree: pending runner commit; validation is bound to the baseline plus the source diff hash above.

## Real-entry oracles

| ID | Reproduction | Required observations |
|---|---|---|
| rv-1 | `UV_CACHE_DIR=.uv-cache .venv/bin/python tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication/scripts/rv1_publication.py` | Script invokes real `.venv/bin/kc run --repo <temp repo> --issue 73 --agent codex --direct-pr` through real Git/worktree operations, a local HTTPS GitHub fixture, and a controlled implementation Agent. Require exit 0, one Draft PR, no distillation invocation, no draft files, empty fresh `git status --porcelain`, and record the published HEAD/tree. A separate archived-HEAD process override is the negative control; it must invoke the writable generator, leave its sentinel in the issue worktree, and fail its clean-tree check. |
| rv-2 | `UV_CACHE_DIR=.uv-cache .venv/bin/python tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication/scripts/rv2_safe_generator.py` | Script runs the real generator integration tests with `--no-testmon`. The child executable records cwd/argv and attempts a write. Require the enforced-read-only codex candidate to run in an empty temporary cwd outside the business repository, no mcode invocation when codex fallback is safe, safe skip plus warning when only mcode is configured, and an unsafe legacy generate negative control that writes into its business repo. |
| rv-3 | `UV_CACHE_DIR=.uv-cache .venv/bin/python tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication/scripts/rv3_config_compat.py` | Script loads the repository `config.toml`, a legacy TOML file with explicit `auto_promote` fields, and manually authored long-term memory and promoted skills through the real config builder and memory loader. Require default `False`, legacy values preserved, and both manual entries readable. |

## Required regression and repository gates

| Gate | Command | Acceptance condition |
|---|---|---|
| Local suite | `UV_CACHE_DIR=.uv-cache just test` | Exit 0. |
| Changed behavior and affected callers | `UV_CACHE_DIR=.uv-cache uv run pytest tests/test_agent_runner_skill_distillation.py tests/test_agent_runner_memory.py tests/test_agent_invocation_golden.py tests/test_agent_runner_direct_pr_terminal.py tests/test_agent_spec_config.py tests/test_generated_content.py -q --no-testmon` | Nonzero collected count and all pass. |
| Architecture | `UV_CACHE_DIR=.uv-cache uv run python hooks/shared/check_architecture.py` | Zero dependency violations. |
| Documentation | `UV_CACHE_DIR=.uv-cache uv run mkdocs build --strict` | Exit 0. |
| Diff hygiene | `git diff --check` | Exit 0. |

## Validation boundaries

- No front-end behavior changes; no browser validation applies.
- The local HTTPS forge proves that the real `gh` subprocess and publication flow create a Draft PR against an isolated server. It does not claim GitHub production service behavior.
- The independent verifier and delivery archive are runner-owned. The executor report records its result as not run; it does not assert an independent PASS.
- The downstream PRD `P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md` is absent from this worktree and local Git history. Its §8 dependency sync remains an explicit follow-up, so the canonical PRD uses the validation-blocked banner.
