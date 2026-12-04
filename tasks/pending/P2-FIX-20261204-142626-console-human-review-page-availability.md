# 修复 Console 任务 Review 的人审页加载与缺页提示

- GitHub Issue: https://github.com/ZataZhang/keda/issues/504

> 交付门禁：待确认需求解读。
> 验收状态：尚未开始。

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

- [ ] rv-1 真实缺页与证据入口。
- [ ] rv-3 证据发布与独立 checkout 读回。
- [ ] rv-2 读取失败与重试恢复。
- [ ] 相关证据读取和看板回归测试及 `just test` 通过。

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
