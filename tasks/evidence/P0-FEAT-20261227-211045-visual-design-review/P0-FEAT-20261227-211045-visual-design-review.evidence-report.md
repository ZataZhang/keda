## 人审导航 / Human Review Navigation

| 预期呈递 | 当前证据 | 打开方式 | 状态 |
|---|---|---|---|
| rv-1 分栏偏差、修复前后和同状态复验 | [rv-1-kernel-contract.txt](rv-1-kernel-contract.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-kernel-contract.txt` | 仅判定内核通过；无真实页面、修复或复验 |
| rv-2 还原度与设计质量分项 | [rv-2-kernel-contract.txt](rv-2-kernel-contract.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2-kernel-contract.txt` | 仅判定内核通过；真实偏好负控未执行 |
| rv-3 缺可信图像回执 fail-closed | [rv-3-scope-required.txt](rv-3-scope-required.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-3-scope-required.txt` | required 写 INCONCLUSIVE 报告并阻断的范围测试通过；真实浏览器弹窗场景未执行 |
| rv-4 关闭模式兼容 | [rv-4-scope-off.txt](rv-4-scope-off.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-4-scope-off.txt` | off 模式不生成报告的范围测试通过；无关后端真实入口调用计数未测 |

没有真实界面对照截图或主演示录屏。以上证据不构成 §7.6 产品负控/正例，也不构成独立 verifier 通过。

## 当前交付与验证

生产范围入口现在对未知范围或缺少可信读图回执写入任务本地 `visual-review.json`：版本 1、候选 SHA、`INCONCLUSIVE`、空回执和具体原因。`required` 记录后阻断，`report` 记录后继续，`off` 不写报告。final verification 的缓存和跳过 verifier 路径同样调用该范围检查。该改动没有把通用 Agent 自述视为可信回执。

- `just test`: exit 0，lint passed，140 项本地快速测试通过。
- `uv run mkdocs build --strict`: exit 0；存在仓库原有 prototype 未列 nav 的 INFO 提示。
- `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json`: exit 0，manifest_errors 为空，4/4 命令重放通过。manifest 明确标注 item 1/2 只是纯内核证据，item 3/4 只是范围模式证据。

## 未完成项

缺少隔离 Issue 输入/传输、真实浏览器 fixture、可信基线/状态采集、获准的视觉适配器和实际图像读取回执，也未实现视觉结论消费、受控修复、同状态重采和 PR 并排证据呈递。因此四项 §7.6 产品验收仍开放；旧记录中的 GitHub Issue #1 HTTP 410 仅是历史入口事故，不是产品负控或当前验证结果。
