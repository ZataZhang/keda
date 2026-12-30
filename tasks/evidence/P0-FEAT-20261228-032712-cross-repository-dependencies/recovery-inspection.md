# Issue #798 recovery inspection

## Current worktree

- HEAD: `18936a28f88c` (`docs(prd): publish ... for issue #798`)
- Existing implementation commits for this issue: none.
- Initial worktree changes: none.
- Existing Issue #798 evidence directory: absent.

## First concrete check

Command:

```sh
uv run python -c 'from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker; print("url:", parse_dependency_marker("<!-- kc:depends-on https://github.com/acme/alpha/issues/17 condition=merged -->")); print("local:", parse_dependency_marker("<!-- kc:depends-on #17 -->"))'
```

Observed output:

```text
url: None
local: DependencyDeclaration(issue_numbers=(17,), sequence='via-main')
```

This confirms the current parser preserves local numeric dependencies but does not resolve a full GitHub Issue URL or a per-edge merged condition. It is a concrete missing-behavior result, not a passing acceptance result.

## Responsibility and authorization

- Executor-owned: implement FR-1 through FR-4, add the realistic isolated validation flows, and produce evidence after the final relevant tree. None is complete.
- Human-owned: the Section 1 interpretation sign-off and Section 2 choice confirmation remain unchecked in the canonical PRD. The PRD skill Machine Contract requires these first-touch decisions before implementation; the task request does not specify answers to the two choices.
- Runner-owned: independent verification, archive, PR, and merge gates remain outside this recovery attempt.

## Delivery dependency state

Section 8 says `Depends on tasks/issues: none`, `Gate type: none`, `Sequence: via-main`. This is the only dependency record currently present. Whether a separate GitHub or service contract is needed is not established by repository evidence; no external contract was inspected or claimed.

## Known, unknown, and impact

- Known: local integer parsing exists; cross-repository URL parsing, `merged`/`accepted` semantics, privacy-safe binding, cross-repository cycle detection, and the Console dependency projection are not present in the inspected paths.
- Unknown: the human's intended interpretation/decision choices, authorization to implement the proposed privacy and acceptance policy, any external repository/API contract, and availability of isolated GitHub credentials/sandbox for the PRD's realistic validation.
- Impact: without the first-touch decisions, implementation could encode an unapproved scheduling or privacy policy. Without isolated external validation access, rv-1/rv-2 cannot be claimed as passed even after local implementation.

## Next required step

Obtain the two PRD first-touch answers. Then implement the approved scope and run negative controls followed by positive real-entry validation. The current parser output above is the latest completed check; it is red for FR-1 and does not establish any green acceptance item.

## Recovery attempt 4 fresh reconciliation

- The first-touch boxes remain human-owned and unchecked. The Issue's explicit implementation authorization is sufficient to begin the approved implementation scope; it excludes merge, release and deployment. PRD §8 says there are no declared upstream dependencies, so the Issue wording “after dependencies are satisfied” is not treated as a separate human gate.
- Actual product output: added a fail-closed guard so an unrecognized GitHub Issue URL marker remains a blocker and its URL is not echoed to a waiting comment. The focused regression was red before the guard and green afterward. Cross-repository identity and release behavior are still absent.
- Independently completed work in this attempt: corrected the public Agent Runner guide and packaged operator reference to state that dependencies are currently single-repository and that unsupported cross-repository work must stay paused; dependency suite now passes 98 tests; `just test` passed 161 tests; `just lint --reuse` passed; strict docs built (exit 0); local registry read (exit 0). These results do not satisfy FR-1–FR-4.
- Known external-service facts: the local registry is readable and has registered repositories. Unknown: target repository permissions, isolated GitHub sandbox availability, stable upstream merge/base evidence, accepted-review evidence contract and permission-revocation behavior. No external writes were performed.
- Most recent product check: the pre-fix URL marker regression exited 1 because the parser returned `None`; the current guard passes that test while still leaving full URL resolution and all complete RV target behavior open.
- Next action: implement the remaining approved production behavior and real-entry isolated fixtures, then recapture each RV's red/green evidence from the final tree. Do not resolve the open checklist from this guard, documentation or local regressions.

## 补充交接（2026-12-28，来自原始任务会话）

上文的两个开工问题已有对应的 [KC 交接说明](https://github.com/ZataZhang/keda/issues/798#issuecomment-8128689423)。需求方同意四项方案并明确要求创建 PRD 后交给 KC 实施，覆盖本项 §1 跨仓库依赖、自动等待与放行、依赖图以及 §2 区分合入和验收、私有关系隔离。该交接针对开发与隔离验证，不属于产品验收结果。用户确认框未代勾。上面的解析失败记录保持不变。

## Recovery attempt 5 handoff

- **Primary gap:** The Issue #798 product scope is still not implemented end to end: repository identity and authorization, merged/accepted evidence, cross-repository cycle and scheduling checks, and Console graph projection are absent. Keep the PRD validation-blocked and do not tick these acceptance items.
- **Completed now:** malformed GitHub Issue URL markers can no longer disappear as no dependency; a real test failed before the parser repair and passed afterward. The earlier unsupported URL fail-closed behavior and local marker compatibility remain covered. §8 status evidence was separated into its own item-scoped file. Evidence manifest now states that full rv-2/rv-3 negative controls are not feasible until the production entry points exist.
- **Evidence:** `rv-1-malformed-url-negative.txt`, `rv-1-malformed-url.txt`, `rv-1-url-parser.txt`, `rv-2-worktree-status.txt`, `verification-plan.md`, and `evidence-report.md`; fresh command results: 99 dependency tests, `just test` 162 passed, `just lint --reuse` passed, strict MkDocs build exit 0, evidence replay 3/3 passed, PRD structure/checklist/JSON/diff checks passed.
- **Known external facts:** local repository registry is readable; no isolated GitHub sandbox or permissions were proven. **Unknown:** private repository authorization, accepted-review evidence source, and real Console cross-repository projection behavior.
- **Owner and next action:** implementation owner should add stable repo identity plus authorized fail-closed upstream read ports, then wire create/edit/queue/manual/daemon paths and Console projection; add self-contained alpha/beta/gamma real-entry fixtures and execute all three oracles after the final relevant tree. Independent verifier remains runner-owned.
- **Most recent error:** An initial evidence helper used `python`, which is not installed under that command name in this environment (`zsh: command not found: python`). The operation was rerun with `uv run python` and succeeded; no evidence was lost.

## Recovery attempt 2 correction

- The earlier “obtain the two PRD first-touch answers” statement is superseded by the Issue #798 authorization record and handoff comment: the user authorized implementation and isolated validation of the approved scope, while retaining the human-owned confirmation boxes for final acceptance. No duplicate authorization is required.
- Current source change remains the fail-closed unsupported URL marker guard; it is real production code but does not implement FR-1 through FR-4 end to end. The fresh architecture scan is in `rv-1-architecture-callgraph.txt` and confirms the remaining call paths and Console work are absent.
- External state: local registry read is known from prior evidence. Isolated GitHub sandbox credentials, cross-repository permissions, a review-evidence source for `accepted`, and production Console cross-repository projection are unknown. Their absence prevents realistic RV claims but does not establish that the product implementation itself is impossible.
- Latest completed checks: full lint passed on rerun; `CI=1 just test` completed guard fallback (437 passed, 1 skipped, 2 deselected); strict MkDocs build exited 0; evidence replay reported 3/3 command passes. These are not full cross-repository acceptance. The initial test invocation’s lint precheck exited 1 and did not reproduce on the standalone lint rerun.
- **Most recent error:** the first `CI=1 just test` attempt stopped because its lint precheck exited 1; standalone `just lint --full` passed immediately afterward and the repeated test command completed the documented guard fallback. The RV product gap remains unresolved.

## Recovery attempt 2 continuation handoff

### 首要缺口

完整 Issue #798 产品流程仍未落地。当前真实实现只把公开 Issue URL 编码成带 owner/repository/number 与逐边条件的 marker reference；运行时仍 fail closed。缺少从 URL 地址映射到本地注册表稳定 repository ID 与明确跨仓授权、仓库限定 Issue/PR 查询、merged/accepted 证据判定、跨仓环路与领取前重查，以及 Console 跨仓拓扑/详情投影。

### 已完成部分及证据来源

- `DependencyReference` 与 marker parser/formatter 可往返 `merged` / `accepted`；生产解析器测试 11 passed：`rv-1-reference-url-roundtrip.txt`。
- 旧本仓路径和依赖相关回归加 marker replay 合计 179 passed；manifest 的 rv-3 命令保存 100 passed 到 `rv-3-current-dependency-suite.txt`。
- 未支持 URL 仍脱敏阻塞，格式错误 URL 的修复前红/修复后绿在 `rv-1-malformed-url-negative.txt`、`rv-1-malformed-url.txt`；现有 `#N` marker 兼容的红/绿在 `rv-1-marker-compat-negative.txt`、`rv-1-marker-compat.txt`。
- `just test` 本地项目档 163 passed（5 个关联文件）；`just lint --full` 通过；严格 MkDocs build exit 0；manifest 命令回放 3/3 passed。所有这些都不表示 RV1/2/3 完整目标通过。
- PRD 与 evidence report 的最新 Change Log/Final Reconciliation 记录了这次增量；没有勾选产品、Console 或完整真实入口验收项。

### 责任、授权与外部依赖

- 实现与本地证据由当前 executor 负责；用户已在 Issue handoff 授权实现与隔离验证，Human-Confirmed 项和最终验收仍属人类。
- 已确认的本机条件：`gh auth status` 显示已登录，但未使用凭据查询外部仓库；本机 registry 可读取。既有 `RepositoryIdentity` 可给当前 repository id 和可选 owner/name，尚无跨仓授权绑定。
- 未知条件：可用且可自包含的隔离 alpha/beta/gamma GitHub sandbox、各目标仓权限、权限撤销行为。仓库也没有找到可代表“同一交付版本已获人审”的现成契约；`kc:validation-evidence` 是验证身份，不等于人审接受记录。

### 下一步 owner 与行动

实现 owner：产品 executor。先补本地显式授权绑定和 repository-qualified read port，再将 PRD/CLI create/edit、runner/daemon/direct-start 与 Backlog API/Console 投影全部接入；`accepted` 需定义并记录可撤销、绑定提交版本的人审审计来源。随后构造自包含隔离仓逐项先负控后正控，并采集生产 Console 桌面/窄屏截图。外部凭据不得从本机登录态借用；若没有授权 sandbox，则将对应 RV 记为 INCONCLUSIVE，继续完成本地真实组合验证并保留阻塞。

### 最近错误

本轮一次 `just lint --full` 因 `.last_tested_commit` 对最终代码树过期而失败；按仓库流程重新运行 `just test` 后，lint 与 163 个项目选测用例通过并更新标记。另有一次 `uv run ruff` 因环境未安装独立 `ruff` 命令失败，随后通过已配置的 `uv run pre-commit run ruff --files ...` 成功。两项均已复跑，不是尚未解决的产品错误。

## Recovery attempt 2 final state

### 首要缺口

实现与验证仍未完成：当前 evaluator 对每条 `DependencyReference` 固定生成 `unsupported` blocker；没有跨仓授权查询、PR base/merge SHA 归属、人审接受记录、跨仓环检测、领取前再次检查或 Console 依赖投影。完整 rv-1/2/3 都没有最终树上的真实入口红/绿结果，因此不可请求正常交付或勾选这些项。

### 本轮完成的可独立产物

- 按当前树重新运行三个 manifest 命令，输出分别保存到 `rv-1-current-declaration-check.txt`（11 passed）、`rv-2-current-redaction-check.txt`（1 passed）、`rv-3-current-legacy-check.txt`（100 passed）。
- 更新 `evidence.json`、evidence-report、verification-plan 和 PRD Change Log：局部安全/兼容测试与完整 RV 通过明确分开。`kc evidence check ...` 3/3 passed 只证明命令和引用文件可回放；rv-2/rv-3 仍因无完整负控而无效。
- `just test`: 163 passed（项目本地测试档）；`uv run mkdocs build --strict`: exit 0，报告既有未导航 prototype 与 `guides/ai-pr.md` 中缺失的 agent-runner anchor；`git diff --check` 与 manifest JSON 语法检查通过。

### 责任与未知条件

- 产品 executor：实现仓库注册稳定身份映射、显式授权的 fail-closed 读取端口、逐边 merged/accepted 证据、循环/调度入口和 Console 投影，并重采最终树证据。
- PRD 对 accepted 只规定“同一交付版本的可审计人审记录”，本仓检索未找到此记录的现行契约；该契约的权威字段、撤销语义与读取来源仍未知。没有隔离 GitHub sandbox/凭据，也未核实跨仓权限；不得使用本机登录态代替授权。
- Human-Confirmed 和最终验收由需求方负责；独立 verifier、归档与 PR 流程由 runner 负责。

### 最近错误

本轮没有未解决的命令失败。最终本地测试、严格文档构建、manifest replay、JSON 解析及 `git diff --check` 均完成；最重要的未解决结果是产品入口缺失而非环境命令失败。
