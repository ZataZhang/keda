# 人审导航 / Human Review Navigation

## 当前状态

本地展示材料未生成：实现尚无跨仓生产依赖图，不能提供 §9.1 要求的目标与真实 Console 配对画面或主演示录屏。

Issue #798 的跨仓产品行为尚未实现。本轮修复了未支持 URL marker 被误当作无依赖的问题：执行器现在 fail closed 并以通用原因等待。该局部安全护栏及本地依赖回归通过不能代表跨仓依赖验收通过。当前 PRD 标记为 `⏸️ 验证阻塞`；产品、前端、文档和真实入口验收仍开放，§8 依赖核对项已有证据并已勾选。

可复核入口：

- [验证计划](verification-plan.md)：交付依赖、三项 RV 状态及剩余真实验证顺序。
- [rv-1 URL marker 安全护栏](rv-1-url-parser.txt)：记录未知 URL 的旧行为红灯与 fail-closed 修复绿灯；稳定仓库 ID 解析和逐边放行仍未实现。
- [rv-2 隐私边界盘点](rv-2-privacy-surface.txt)：相关数据模型、评估器和 Console 投影路径，以及未执行的隔离负控。
- [rv-3 环路与未知状态盘点](rv-3-cycle-unknown.txt)：本轮 99 个旧单仓依赖/安全护栏测试结果及其覆盖限制。

## 验收项结果

- rv-1：INCOMPLETE。格式错误 Issue URL 的 fail-closed 红/绿见 `rv-1-malformed-url-negative.txt` 和 `rv-1-malformed-url.txt`。本轮新增 `DependencyReference`，公开 URL 可以往返保存 host/owner/repository/issue number 与 `merged` / `accepted` 条件，局部 11 passed（`rv-1-reference-url-roundtrip.txt`）。这不是稳定仓库 ID、外部状态查询或调度放行；跨仓引用仍是 blocker，完整 rv-1 未通过。
- rv-2：INCONCLUSIVE。缺少产品路径与隔离环境结果。
- rv-3：INCONCLUSIVE。旧单仓测试通过；跨仓负控和正例均未执行。

`kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` exited 0 and reported 3/3 manifest commands passed. This is command/artifact integrity only; it does not upgrade any incomplete RV behavior to acceptance.

`uv run pytest --no-testmon 'tests/test_marker_compat_replay.py::test_marker_parsers_replay_baseline_semantics[depends-on]' -q` first failed because the parser result added `has_unsupported_references: false`; after recording that new default in the legacy parse-result fixture, the same focused test passed. Item-scoped red and green outputs are in `rv-1-marker-compat-negative.txt` and `rv-1-marker-compat.txt`.

本轮另外修正了 `docs/guides/agent-runner.md` 和随包 operator 的 Issue 创建参考，明确当前依赖只支持选定仓库内的 Issue 编号；跨仓 URL/别名、merged/accepted 和私有绑定未实现时，下游必须暂停。严格文档构建通过。

没有真实 Console 截图或主演示录屏，因为依赖图跨仓功能尚未实现。不会以组件预览代替生产入口验证。rv-1 仅对“未知 marker 不得静默放行”建立了红/绿对照；没有任何 RV 完成 PRD 所述跨仓功能目标的红/绿对照。registry 可读和旧单仓测试通过不构成替代。


## 本轮追加结果

- 新发现的最小缺口：Issue 路径后不是数字时，原 fail-closed 检查仍丢弃 marker。测试先红（`declaration is None`），收紧后绿；最终生产回归 2 passed，依赖专项 99 passed，`just test` 162 passed，`just lint --reuse` 通过。
- `uv run mkdocs build --strict` exit 0；输出保留既有原型未纳入导航与一处 guide anchor 提示。
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` 3/3 passed，证明清单命令可复跑和文件可读，不代表完整 RV 通过。
- 完整 rv-2 和 rv-3 负控在产品入口尚不存在时标为 `not feasible`；私有授权恢复、跨仓环路、限流和调度槽行为仍没有真实红/绿结果。没有真实 Console 页面证据或主演示录屏。

## Recovery attempt 2 · 新鲜架构核对与验证

首先执行了 PRD §7.3 的调用点检索并保存原始输出到 `rv-1-architecture-callgraph.txt`。核对结果：

- 依赖声明模型仍只有本仓 `issue_numbers`、`sequence` 与未知引用标志，没有稳定仓库身份或逐边 merged/accepted 条件。
- runner、daemon、direct-label、resume、publish-guard 与 Issue 编辑路径都消费同一个解析器；评估器仍通过当前仓库的 `get_issue(issue_number)` 查询。
- Console 仍只有当前 Backlog PRD 列表/拓扑组件；本轮没有跨仓下游投影、权限裁剪或任务详情链路改动。

因此 Architecture Acceptance 的实际调用链检查已完成，但检查结论是**验收未满足**：现有边界被复用，要求的跨仓行为没有落入这些入口。该核对不能勾选架构验收，也不能代替 rv-1/2/3。

本轮新鲜命令结果：`just lint --full` 复跑通过；`CI=1 just test` 首次因 lint 前置 exit 1 中止，单独复跑 lint 后同命令运行守卫 fallback，结果 **437 passed, 1 skipped, 2 deselected**（不是完整业务测试）；`uv run mkdocs build --strict` exit 0，仍报告仓库现有未导航 prototype 和一处失效 anchor 提示。首次 lint 错误在独立复跑中未重现，按瞬时前置异常保留记录。

## Recovery follow-up · URL 声明解析进展与真实缺口

- 生产模型与 marker 解析/格式化现在可以往返公开 GitHub Issue URL 和逐边 `merged` / `accepted` 条件；`rv-1-reference-url-roundtrip.txt` 为 11 passed。首次运行中 blocker-state 断言曾失败，修正后通过；marker replay 因新默认字段 `references: []` 首次失败，更新兼容基线后通过。
- `uv run pytest --no-testmon tests/test_agent_runner_dependencies.py tests/test_backlog_dependencies.py tests/test_issue_dependency_update.py tests/test_marker_compat_replay.py -q`：179 passed。当前 RV3 manifest 命令重跑 100 passed，只覆盖已有本仓行为与安全等待。
- `CI=1 just test` 按仓库策略运行 guard fallback：437 passed、1 skipped、2 deselected。`just lint --full` 通过；`uv run mkdocs build --strict` exit 0，保留仓库既有未导航 prototype 与 guide anchor 提示。证据 manifest replay 3/3 passed。
- 公开 URL 地址没有解析到注册表稳定仓库 ID，也没有仓库限定授权查询端口；跨仓 `merged` / `accepted` 还不会被评估。私有绑定/撤销、跨仓环路、领取前重查与 Console 图仍未实现。rv-2/rv-3 的完整负控入口不存在，不能宣称 RV 通过。
- 本地 `gh auth status` 只检查了登录状态，没有使用凭据访问仓库。隔离 alpha/beta/gamma sandbox、跨仓授权和 accepted 人审证据来源仍未知。

## Recovery attempt 2 · fresh manifest replay and evidence boundary

- Replayed the checked-in manifest: `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` reported 3/3 commands passed. This proves command/artifact replay only; it does not validate the RV behavior described by those commands.
- Fresh item-scoped outputs: rv-1 declaration parse/format 11 passed (`rv-1-current-declaration-check.txt`); rv-2 generic blocker comment redaction 1 passed (`rv-2-current-redaction-check.txt`); rv-3 current local dependency/backlog/edit suite 100 passed (`rv-3-current-legacy-check.txt`). rv-2 and rv-3 have no complete negative control or production entry point for the PRD behavior, so they are not green RV results.
- The evidence manifest now states these limits per item. Its `negative_control` fields for rv-2 and rv-3 remain explicitly unavailable; those entries do not satisfy the Issue's red/green evidence requirement. No product Acceptance Checklist item was newly checked.
- Current source confirms `DependencyReference` retains public URL address and per-edge condition, while `evaluate_dependencies` unconditionally returns an `unsupported` blocker for every cross-repository reference. Stable registry identity, authorized reads, merged/accepted evaluation, cycles, queue rechecks, and Console projection remain absent.
- `just test` passed the repository's local project test set: 163 passed. `uv run mkdocs build --strict` exited 0; it reported existing unnavlisted prototype files and an unresolved link anchor in `guides/ai-pr.md`. These are repository checks, not realistic cross-repository acceptance flows.

## Recovery attempt 2 · create sequence override and marker round-trip

- Found and fixed a concrete create-path defect: applying `--dependency-sequence` on a PRD with only a repository-qualified dependency sent an empty local Issue list through local dependency validation and rejected the declaration. That validation still runs for local Issue numbers; cross-repository `stack` remains rejected.
- Added production-path coverage for create with only a cross-repository reference and with a mixed local `#77` plus cross-repository reference. Added a direct marker replacement regression for the `accepted` condition. Temporarily removing reference forwarding made the direct regression fail (exit 1, expected URL absent); restored implementation passed 4 targeted cases. Item-scoped outputs: `rv-1-marker-roundtrip-negative.txt`, `rv-1-marker-roundtrip.txt`.
- Fresh repository checks after the final code changes: `just test` passed 148 tests; `uv run mkdocs build --strict` exited 0 with existing unnavlisted prototype and unresolved guide-anchor notices; `kc evidence check --evidence tasks/evidence/P0-FEAT-20261228-032712-cross-repository-dependencies` replayed 3/3 manifest commands. `git diff --check` and JSON parsing passed.
- Evidence boundary: these checks prove declaration creation/serialization and existing local compatibility only. They do not prove stable repository identity, authorization, merged/accepted evaluation, cross-repository cycle/rate-limit/claim behavior, private binding, or Console projection. rv-1 remains incomplete; rv-2 and rv-3 remain inconclusive because their full negative controls and product entry points are absent.


## Recovery attempt 3 · current evidence

Published PRD claim identity was rechecked read-only: GitHub API and local published commit both identify blob `0796a028a93a05affad57278cccbc9cb12c57fcd` (`rv-1-claim-baseline.txt`). Current-tree create/replace declaration checks passed 3 cases; the local compatibility suite passed 102 cases; `just test` passed 148 cases after lint; strict MkDocs build exited 0 with the existing informational notices. Manifest replay passed 3/3 commands.

These results do not satisfy the feature oracles. Stable repository identity and authorization, merged/accepted evidence, private binding, cross-repository cycle and claim-time checks, and Console projection are absent. No full RV item has been accepted and no human-owned item has been changed. Independent review status is INCONCLUSIVE in the companion verifier report.

## 2026-12-29 中断后复核

在 0dc1810e 上核对中断工作树，确认新版已包含结构化依赖声明与创建前校验。新增重复条件、未知条件和 URL 查询参数三类负控，断言不会发起 Issue 创建。依赖与创建专项 186 项通过，just test 137 项通过。未据此宣称真实跨仓授权与合并、验收证据已通过，原产品验收仍保持阻塞。

## 2026-12-29 Recovery attempt 1 · malformed condition red/green

- Exact command: `uv run pytest --no-testmon tests/test_create_issue_from_prd.py::test_create_rejects_malformed_structured_issue_url_before_publishing tests/test_create_issue_from_prd.py::test_create_materializes_mixed_prd_dependency_references tests/test_create_issue_from_prd.py::test_create_preserves_repository_marker_when_sequence_is_overridden -q`.
- Negative control: temporarily forced structured URL conditions to `merged`; the command exited 1. The `condition=unknown` case did not raise and the fake GitHub client recorded `create_issue`. The captured output is `rv-1-malformed-condition-negative.txt`.
- Restored implementation: the same command exited 0 with 9 passed (`rv-1-malformed-condition.txt`). It rejects malformed/ambiguous conditions before creation while retaining valid accepted conditions through mixed declaration and sequence override paths.
- Evidence boundary: this is a create-path fail-closed declaration check. It does not establish registry stable identity, authorization, upstream merged/accepted proof, runtime claim behavior, private binding, cycles, or Console presentation. rv-1 remains incomplete; rv-2 and rv-3 remain inconclusive.
