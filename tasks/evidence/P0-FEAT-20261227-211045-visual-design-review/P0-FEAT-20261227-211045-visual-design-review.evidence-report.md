## 人审导航 / Human Review Navigation

| 预期呈递 | 当前证据 | 打开方式 | 状态 |
|---|---|---|---|
| rv-1 分栏偏差、修复前后和同状态复验 | [rv-1-kernel-contract.txt](rv-1-kernel-contract.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-kernel-contract.txt` | 已核对浏览器样例，尚未由产品触发修复和复验 |
| rv-2 还原度与设计质量分项 | [rv-2-kernel-contract.txt](rv-2-kernel-contract.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2-kernel-contract.txt` | 仅判定内核通过；真实偏好负控未执行 |
| rv-3 缺可信图像回执 fail-closed | [rv-3-scope-required.txt](rv-3-scope-required.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-3-scope-required.txt` | required 写 INCONCLUSIVE 报告并阻断的范围测试通过；尚未验证仅提供弹窗组件预览的负控 |
| rv-4 关闭模式兼容 | [rv-4-scope-off.txt](rv-4-scope-off.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-4-scope-off.txt` | off 模式不生成报告的范围测试通过；无关后端真实入口调用计数未测 |

## 分栏样例复核（隔离浏览器样例）

[Frontend Build](https://github.com/ZataZhang/keda/actions/runs/52646751789/job/162921941311) 在 `cf5fc248` 的 PR 构建中采集了合成订单页。三天内可下载 [sidebar-fixture](https://github.com/ZataZhang/keda/actions/runs/52646751789/artifacts/18197654115)，过期后按开发指南运行 `node tests/visual-fixture/capture.mjs` 重新采集。归档 SHA-256 为 `3dba5c81121b03116f10340c5d4587152f905a368a65ca5477adc531e33a838e`。

- 视口 1280 × 800，打开明细再关闭。设计图和预设修复图的操作栏左上角为 (947.20, 149.42)，与正文顶端对齐。错版移到 (76.80, 292.75)，位于正文底部下方 24 px。三张 PNG 分别匹配采集摘要，设计图与预设修复图字节一致。
- 用样例 HTML、原始设计图和清单重建隔离仓库，三个 Git tree 分别匹配 `captures.json` 的 315f297c、f833c9bb、c6cb8d76。重建提交的 SHA 与 CI 提交不同。对两个候选分别调用生产函数 `check_visual_review_scope`，缺回执时 required 阻断，report 记录后继续，off 无报告。前两种模式的基线图摘要均与设计图一致，回执为空。
- 修复布局由样例预设。上述检查只覆盖浏览器样例和范围入口，未运行完整的 `kc run` 或自动修复。没有产品主演示录屏。

以上证据不构成 §7.6 产品负控/正例，也不构成独立 verifier 通过。

## 当前交付与验证

生产范围入口现在对未知范围或缺少可信读图回执写入任务本地 `visual-review.json`：版本 1、候选 SHA、`INCONCLUSIVE`、空回执和具体原因。`required` 记录后阻断，`report` 记录后继续，`off` 不写报告。final verification 的缓存和跳过 verifier 路径同样调用该范围检查。该改动没有把通用 Agent 自述视为可信回执。

- `just test`: exit 0，lint passed，140 项本地快速测试通过。
- `uv run mkdocs build --strict`: exit 0；存在仓库原有 prototype 未列 nav 的 INFO 提示。
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json`: exit 0，manifest_errors 为空，4/4 命令重放通过。manifest 明确标注 item 1/2 只是纯内核证据，item 3/4 只是范围模式证据。

## 未完成项

缺少隔离 Issue 输入/传输、生产流程中的可信基线和状态采集、获准的视觉适配器和实际图像读取回执，也未实现视觉结论消费、受控修复、同状态重采和 PR 并排证据呈递。因此四项 §7.6 产品验收仍开放；旧记录中的 GitHub Issue #1 HTTP 410 仅是历史入口事故，不是产品负控或当前验证结果。
