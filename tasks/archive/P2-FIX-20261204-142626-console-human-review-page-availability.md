# 修复 Console 任务 Review 的人审页加载与缺页提示

- GitHub Issue: https://github.com/ZataZhang/keda/issues/504

> ✅ **交付门禁**：无交付依赖。
> ⏸️ **验收状态**：验证阻塞 — 本地真实 Console 浏览器入口不可用；rv-1、rv-2、rv-3 均未完成真实入口验收。

## Feature Overview (功能一览)

从任务看板打开 Review 时，用户能查看人审页、访问已有证据，或得知读取失败的原因和如何重试。

# Part A · Review Layer

## 1. Introduction & Goals

SecondBrain #4 点击 Review 后出现「读取人审页失败（HTTP 404）」。已只读核实该 Issue 的证据分支存在，含视频、报告及证据清单，未发现约定名称的人审 Markdown。服务端目前也会把证据分支读取失败映射为同一个 404。当前证据仅覆盖 #4。

### Interpretation (解读回显)

| 验证 | 场景 | 预期 |
|---|---|---|
| 👀 人审 + 自动验证 | SecondBrain #4 只有其他证据 | 显示缺少人审页，并提供可访问的证据分支入口 |
| 👀 人审 + 自动验证 | 已发布 Markdown 和图片 | Review 在弹窗内展示正文和图片 |
| 👀 人审 + 自动验证 | 证据分支读取超时 | 显示读取失败，允许重试 |
| 👀 人审 + 自动验证 | 新证据包含人审页 | 发布后可由同一 Review 入口读回 |

采用现有 Review 弹窗、证据分支和发布流程。任务范围仅涉及人工查看证据与后续人审页交付。

- [ ] 确认以上解读。

## 2. Human Review Map (介入与风险地图)

验收时确认缺页、正常展示和读取失败三种弹窗状态。执行侧自动验证任务与证据的归属、图片加载和发布读回。

## 3. Usage And Impact After Implementation

使用者仍从任务行点击 Review。缺少 Markdown 时可从弹窗找现有证据，读取失败时可重试。维护者可根据发布诊断判断后续任务为什么没有可查看的人审页。

## 4. Requirement Shape

操作者是 Console 的任务审阅者，输入是选中仓库和 Issue，输出是人审页或具体的可操作状态。成功展示仍遵循现有访问权限。

# Part B · Build Layer

## 5. Repository Context And Architecture Fit

沿用前端 `frontend-public/components/dashboard/runtime-task-evidence-page.tsx` 和任务行入口，API 继续使用 `GET /agent-runner/console/runtime/evidence/page`。在 `agent_runner_evidence_branch.py` 区分分支缺失、确认无页与读失败。复用 `agent_runner_evidence_media.py` 的本地页规则和现有证据发布链。API 只消费 core 返回的结果，保持 Git 操作在现有适配边界内。

## 6. Recommendation

保留本地优先和远端回退。已确认无页时返回可识别的缺页状态，已有证据分支时附可验证的访问入口。远端失败保留可诊断且经过脱敏的原因，复用当前弹窗请求做重试。发布侧沿着 `evidence.json` 中的 `review_page` 与约定文件名查找链检查页面入包情况。

现在修复的收益是减少人工找证据和误判任务失败。补齐现有状态比新建审阅入口或回填历史任务成本低。

```mermaid
flowchart LR
  Review --> Local[本地人审页]
  Local -->|缺页| Remote[证据分支]
  Remote --> Page[展示页面]
  Remote --> Missing[显示缺页和证据入口]
  Remote --> Error[显示错误和重试]
```

## 7. Implementation Guide

本节为随实施更新的实施指南。

1. 先从实际 Console 请求确认 #4 的响应及清单声明，记录服务端落在哪个分支。
2. 在既有读取链区分缺页和失败，检查分支缓存、超时与旧版约定文件名兼容。证据入口必须来自已解析的仓库和分支。
3. 更新弹窗状态与重试行为，保留现有 Markdown 和图片来源处理。
4. 在现有发布和检查流程内覆盖 PRD 与普通 Issue 的人审页入包和读取。缺页应给出明确诊断，沿用现有交付门禁策略。

### 7.5 Risk Classification Register

| 改动 | 等级 | 理由 | 验证 |
|---|---|---|---|
| 读取状态与证据入口 | R2 | 涉及远端读取和跨仓库证据归属 | rv-1 |
| 错误重试 | R1 | 单弹窗状态变化 | rv-2 |
| 发布和读取兼容 | R2 | 涉及发布产物与消费端衔接 | rv-3 |

### 7.6 Realistic Validation Plan

```yaml
  - id: rv-1
    behavior: "缺页时可查看已有证据"
    reviewer: human
    real_entry: "启动实际 kc Console，从任务看板点击 SecondBrain #4 的 Review"
    expected: "显示缺页和实际证据分支入口，入口指向 SecondBrain #4"
    mock_boundary: "真实 GitHub 分支和 Console"
    tier: R2
    test_layer: "真实 Console 浏览器端到端"
    required_for_acceptance: true
    presentation: "录制看板打开弹窗和证据入口"
    critical_value_source: "SecondBrain #4 的真实证据分支"
    must_cross: "任务行、页面 API、分支解析及弹窗"
    forbidden_bypasses: "注入缺页状态或手填证据 URL"
    fresh_state_probe: "新浏览器页面重开同一任务"
    final_tree_evidence: "在最终提交重跑并记录 Git tree"
    negative_control: "本次不执行：目标是 SecondBrain #4 的真实证据分支，用户明确要求不触碰生产系统或真实业务数据；没有获批的非生产镜像。"
    expected_fail: "未观察；本次在访问真实任务前阻塞，不能据此判定该检查点变红或变绿。"
  - id: rv-2
    behavior: "远端读取失败后可重试"
    reviewer: human
    real_entry: "真实 Console 打开受控远端的任务并点击重试"
    expected: "首次提示远端读取失败，远端恢复后正确展示页面"
    mock_boundary: "仅在远端边界注入暂时读取错误"
    tier: R1
    test_layer: "Console 浏览器端到端"
    required_for_acceptance: true
    presentation: "录制失败、重试和恢复全过程"
    negative_control: "在受控测试远端边界让初次读取和点击重试后的读取都超时，再从实际 Console 任务行打开弹窗并重试。"
    expected_fail: "重试后仍停留在读取失败状态，页面恢复断言失败。"
  - id: rv-3
    behavior: "发布后能读回人审 Markdown 和图片"
    reviewer: human
    real_entry: "在测试仓库走现有证据发布入口，再从独立 Console checkout 打开 Review"
    expected: "发布的 Markdown 和图片在弹窗中可见，内容与目标 Issue 匹配"
    mock_boundary: "使用沙箱远端，保留实际 Git 和发布流程"
    tier: R2
    test_layer: "发布至 Console 端到端"
    required_for_acceptance: true
    presentation: "正常页面与内联图片截图"
    critical_value_source: "发布流程产出的证据文件及清单"
    must_cross: "发布、远端分支、实际路由和浏览器取图"
    forbidden_bypasses: "手工上传页面到证据分支或 mock 页面 API"
    fresh_state_probe: "独立 checkout 从远端读取页面及图片"
    final_tree_evidence: "在最终提交重跑并记录 Git tree"
    negative_control: "在一次性沙箱任务中让 evidence.json 声明一个未上传的人审页文件，经实际发布入口发布后从独立 Console checkout 打开 Review。"
    expected_fail: "独立 checkout 无法展示声明的人审正文或关联图片，发布读回断言失败。"
```

## 8. Delivery Dependencies

- Depends on tasks/issues: none

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

1. 从真实看板打开 SecondBrain #4，查看缺页提示及证据入口。
2. 打开受控任务，查看远端失败提示，重试并确认恢复。
3. 打开新发布的人审页，核对正文、图片与任务归属。

实现时在同一验收报告中提供三个场景的真实 Console 录像或截图及打开方式。

### 9.2 Acceptance Evidence Package

- [ ] rv-1 真实缺页与证据入口。（当前阻塞记录：`rv-1-secondbrain-4-entry-blocked.txt`；未满足验收。）
- [ ] rv-3 证据发布与独立 checkout 读回。（本地 Git 发布与独立 checkout 辅助测试通过；真实 Console 读回未完成，见 `rv-3-publish-console-readback-blocked.txt`。）
- [ ] rv-2 读取失败与重试恢复。（当前阻塞记录：`rv-2-console-retry-blocked.txt`；未满足验收。）
- [x] 相关证据读取和看板回归测试及 `just test` 通过。（定向 Python 回归 90 passed；最新增量 `just test` 为 22 passed、41 deselected；恢复轮次 `just test all` 为 5,952 passed、3 skipped；fixture-backed production composition Review E2E 1 passed，见 `rv-1-review-ui-production-composition.png` 与 `.evidence-report.md`。）

### Human-Confirmed

- [ ] 确认看板三种状态及可执行的后续操作。

## 10. Functional Requirements

- **FR-1** 有本地或远端人审页时，弹窗展示页面与关联图片。
- **FR-2** 已确认缺页时显示清晰状态，存在可访问的证据分支时提供入口。
- **FR-3** 读取失败时显示可操作提示，提供重试。
- **FR-4** 验证后续证据发布包含已有的人审页和相关图片，并对缺失情况给出诊断。

## 11. Non-Goals

范围限于 Review 人审页读取和证据发布，代码审查执行器、模型配置及历史证据回填留在本任务之外。

## 12. Risks And Follow-Ups

先核实 #4 的清单声明，再用受控远端区分实际缺页和读取故障。实际 Console、仓库授权或真实证据不可用时，在验收报告记录对应阻塞项。

## 13. Decision Log

| 决策 | 考虑过的方案 | 原因 |
|---|---|---|
| 复用任务 Review 弹窗和证据分支 | 新建审阅页或回填历史人审页 | 现有入口足以呈现三种状态，可直接复用已发布的证据 |

### Final Reconciliation

- Outcome: 代码实现、自动回归和 fixture-backed production composition Review UI E2E 已完成；真实 Console RV-1、RV-2、RV-3 尚未完成，因此本 PRD 保持验证阻塞。
- Narrative: 本地优先、远端回退、明确缺页、分支入口、脱敏读取错误与重试，以及现有发布链诊断仍符合本 PRD；全量 `just test all` 与 `/app/dashboard/` fixture-backed Review UI E2E 通过。截图/录屏只展示 Issue #21 fixture 的本地生产 UI 组合，不代表 SecondBrain #4、真实远端或人工验收。
- Validation blocker: `kc browser open http://127.0.0.1:3842/app/dashboard/` 在宿主提示缺少 `playwright-cli`；CUA 浏览器宿主不可用，Edge 操作未获批准；`kc console` / 本地服务报告 registry 数据库不可读，因此没有可用于真实 Console Review 的任务数据。此前本地 Playwright 浏览器下载曾遇到 `ECONNRESET`；本轮用 `/private/tmp/keda-504-browsers` 的 Chromium 完成 fixture-backed UI E2E，但该 fixture 不访问 SecondBrain #4。用户明确禁止触碰生产系统或真实业务数据，因此没有访问真实分支。
- Validation follow-up: GitHub Issue #504（本 PRD）— 在获批的非生产 SecondBrain 镜像、可读写的一次性沙箱远端和可用的真实浏览器宿主就绪后，按 rv-1、rv-2、rv-3 顺序先运行各自 negative control，再运行修复态真实入口，保存对应截图/录像、独立 checkout 读回与最终 Git tree 证据；完成后由 runner/verifier 重新核验。
- Checklist disposition: 自动回归及看板 production-composition UI 项已完成；rv-1、rv-2、rv-3 与 Human-Confirmed 仍未完成、保持未勾选。fixture-backed UI 截图只作为视觉回归证据，不替代 Realistic Validation。

## Change Log

### 记录真实入口验证阻塞与红控要求
- Type: evidence / validation
- Before: 验收状态为尚未开始；RV-1 至 RV-3 未定义 negative control 与 expected_fail；没有记录当前运行环境对真实 Console 验收的限制。
- After: 将验收横幅设为 `⏸️ 验证阻塞`；为三条 RV oracle 增加 negative control 与 expected_fail；保留全部 Acceptance Checklist 未完成项并新增 Final Reconciliation 与逐项阻塞证据。
- Reason: 实际浏览器宿主和 Playwright headless shell 不可用；本地 Console 的静态资源与 registry 也不可用；同时用户明确要求不触碰生产系统或真实业务数据。
- Impact: 未降低任何用户可见、安全、范围或真实入口要求；没有声称负控或真实验收通过；后续必须通过获批沙箱补齐原验收。
- Review: 本次仅记录执行事实与阻塞；独立 verifier 和 Human-Confirmed 尚未完成，交由 runner 按阻塞路径处理。

### 补充最终增量测试结果
- Type: evidence
- Before: Acceptance Evidence Package 的回归说明记录了 `just test` 与 Python 回归通过，但没有说明前端改动后的最后一次 testmon 运行未选中测试。
- After: 记录非空 `just test` 的 47 passed、26 deselected 与最后一次增量运行的 `no tests ran`；该验收项继续保持未勾选。
- Reason: 避免把 testmon 无测试的退出码当作通过证据。
- Impact: 不降低验收要求；明确区分已执行的定向 Python 回归和未完成的看板/真实浏览器回归。
- Review: 对照本次 pytest 输出核实；真实入口、negative control 与独立 verifier 仍未完成。

### 更新最终增量测试结果
- Type: evidence
- Before: 验收说明提及一次非空 `just test` 和前端改动后的 no-test 复跑，但没有包含后续源代码变更触发的最终增量运行结果。
- After: 记录最终定向回归 90 passed 和最新 `just test` 的 22 passed、41 deselected；因真实浏览器看板回归阻塞，验收项继续未勾选。
- Reason: 更新证据说明以对应最后一次代码状态，并保持看板真实入口门槛可见。
- Impact: 不降低真实验证要求；仅更新自动回归的实际结果。
- Review: 已对照最后一次命令输出；RV-1 至 RV-3 及 Human-Confirmed 仍未完成。

### 记录恢复轮次全量测试结果
- Type: evidence / verification
- Before: 恢复轮次 `just test all` 暴露 10 个 Draft PR 测试从仓库根目录误读 runner handoff 摘要，以及 packaged skill 超出 token 预算 9 tokens；此前全量套件失败。
- After: 将受影响的发布测试改用隔离的 `tmp_path` 工作区，并将 skill 规则压缩到预算内；恢复轮次 `just test all` 通过（5,952 passed、3 skipped），无跳过 `just lint --full` 通过。自动化全量项更新为通过，但 Acceptance Evidence Package 的真实浏览器看板回归项继续未勾选。
- Reason: 修复 runner 失败中的实际回归并重跑原全量命令，确认当前工作树结果。
- Impact: 不改变产品行为或验收要求；rv-1、rv-2、rv-3、真实浏览器回归和 Human-Confirmed 仍未完成，PRD 继续处于验证阻塞。
- Review: 对照恢复轮次测试汇总与最终 lint 输出；浏览器入口、真实 negative control 和独立 verifier 仍未完成。

### 补充 Review UI 视觉回归证据
- Type: evidence / verification
- Before: runner recovery attempt 2 报告前端改动缺少视觉证据；Acceptance Evidence Package 的看板回归项仍未完成，证据目录没有被 manifest 引用的 Review UI 截图。
- After: 保存 fixture-backed production-composition Review UI 的 PNG、WebM 与单项运行记录；Playwright 从真实 `/app/dashboard/` 路由打开任务行和弹窗，1 passed；勾选自动回归与看板回归项。RV-1、RV-2、RV-3 继续未勾选。
- Reason: 补充 runner 指出的用户可见前端证据，并记录本次真实页面路由的 Review UI 回归。
- Impact: 只证明当前页面组合对 fixture 数据的缺页/重试呈现，不宣称真实 SecondBrain #4、受控远端、发布后 Console 读回或人工验收通过；验收 banner 仍为 `⏸️ 验证阻塞`。
- Review: 已查看截图并核对运行记录、Playwright 通过状态和 manifest 文件引用。runner 先前为何报告目录内无视觉文件无法从现有日志确定，原因保持未知；真实 RV 负控、独立 verifier 和 Human-Confirmed 仍待完成。
