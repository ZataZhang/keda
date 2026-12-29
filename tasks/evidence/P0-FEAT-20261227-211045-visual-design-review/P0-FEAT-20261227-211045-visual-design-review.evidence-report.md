## 人审导航 / Human Review Navigation

| 预期呈递 | 当前证据 | 打开方式 | 状态 |
|---|---|---|---|
| rv-1 分栏偏差、修复前后和同状态复验 | [rv-1-review.txt](rv-1-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-review.txt` | `kc evidence check` 重放到 Issue #1，HTTP 410 / exit 3；视觉场景未执行 |
| rv-2 还原度与设计质量分项 | [rv-2-review.txt](rv-2-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2-review.txt` | 同一隔离入口在 Issue #1 HTTP 410 / exit 3；视觉场景未执行 |
| rv-3 缺证据 fail-closed | [rv-3-review.txt](rv-3-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-3-review.txt` | 同一隔离入口在 Issue #1 HTTP 410 / exit 3；视觉场景未执行 |
| rv-4 关闭/仅报告兼容 | [rv-4-review.txt](rv-4-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-4-review.txt` | 同一隔离入口在 Issue #1 HTTP 410 / exit 3；视觉场景未执行 |

本轮没有真实界面截图/原型对照或主演示录屏。不得把阻塞日志理解为产品通过。四份 rv 文件分别只含对应 item 的入口结果、未执行产品负控和预期失败。额外的 [rv-1-kernel-unit.txt](rv-1-kernel-unit.txt) 记录新纯判定内核的定向单测；它不满足 rv-1 的真实入口、视觉负控或修复后绿态要求。

## Delivery state

当前 worktree 新增了 `visual_review.py` 纯判定内核和 `tests/test_visual_review.py`，但没有接入 Issue #794 生产调用链。`ensure_frontend_visual_evidence` 只检查前端 diff 对应的图像/视频文件是否存在；通用 verifier 允许 Agent 自行读取非文本证据，但没有可信图像输入/读取回执，也没有视觉 verdict 消费链。源码核查记录见 [rv-1-boundary-inspection.txt](rv-1-boundary-inspection.txt)，它不是产品正例，也不能勾选 Architecture Acceptance。

本轮先证明 `KEDACODE_CONFIG` 可隔离注册 `visual-fixture`，随后真实入口因 Issue #1 已删除（HTTP 410）退出 3。将 manifest 命令改为自行生成并清理临时 registry 配置后，重新运行 `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json`，manifest_errors 为空，但 0/4 passed、4/4 failed；四项均真实到达 Issue 读取并因 HTTP 410 退出 3。入口配置已自包含，隔离 Issue 服务/传输、浏览器 app 和受控 Agent CLI 仍未创建。没有执行产品负控/正例，也没有修复后绿态。

`evidence.json` 按 PRD §7.6 的四个 RV 编号 1–4 分组，每项引用独立的 `rv-<n>-review.txt`；命令通过 `mktemp` 创建隔离 registry 配置并保留真实入口退出码。实际故障对照是缺失配置时 registry not_found（历史 `rv-6-fixture-registration.txt` 与本轮初探），恢复正确配置后推进到 HTTP 410；这不是视觉产品负控/正例，不能形成产品红绿证据。PRD 结构检查 `uv run python /Users/zata/.codex/skills/prd/scripts/check_prd_structure.py tasks/pending/P0-FEAT-20261227-211045-visual-design-review.md` 退出 0，`git diff --check` 退出 0；这些检查不证明产品行为。

本轮 `uv run mkdocs build --strict` 退出 0；输出包含已有未列入 nav 的 prototype 文件提示和一条既有失效链接提示。`uv run pytest -o addopts='' tests/test_visual_review.py -q` 退出 0、7 passed；默认 pytest addopts 会将这 7 项全部 deselect，因此需显式清空 addopts。该结果只覆盖纯判定内核。`just test` 本轮实际运行 lint 和本地快速档，95 passed。最后一次 `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review --json` 退出 1，manifest_errors 为空、0/4 passed、4/4 failed；四项均到达 Issue #1 并因 HTTP 410 退出 3。每项产品负控和产品正例仍未执行。

## Baseline and responsibility

恢复快照 HEAD 为 `e87611f108fe8daa23d5c4c0439757b96e7ffb1a`。本轮没有 fetch，未重新解析远端 main；此前报告的远端关系不当作本轮新证据。PRD §8 无交付依赖。fixture、浏览器 app、隔离 Issue 输入和受控 Agent CLI 是待创建的执行器产物。图像输入/读取回执属于未确认契约；没有可据此实现 required PASS 的可信证据路径。

## Open work

执行侧验收项全部开放，banner 维持 `⏸️ 验证阻塞`。最新 manifest 重放为 0/4 passed、4/4 failed，错误在外部 GitHub Issue #1 HTTP 410。该 §7.6 必选入口依赖已删除的托管 Issue，且仓库 testing standard 要求必选 RV 自包含；需要调整成隔离、跨机器可复现的 Issue 输入/传输和真实浏览器 fixture。另一个独立的未知条件是获准 reviewer 是否可提供可信的图像输入/读取回执；源码目前只传证据路径、允许模型自述，不能据此实现 required PASS。

当前已验证交付物：纯判定内核定向 pytest 7 passed；`just test` 95 passed；`uv run mkdocs build --strict` 退出 0；PRD structure check 退出 0；`git diff --check` 退出 0。它们均不替代视觉产品负控、真实浏览器路径、修复后同状态复验或独立 verifier。下一责任人为 PRD/fixture 维护者提供自包含真实入口，视觉能力契约负责人明确可验证图像回执或 required fail-closed 协议；随后实现调用链并执行每项先负控再正例。需求方 §1/§2 和 Human-Confirmed 仍待人处理。

## 2026-12-29 中断后复核

在 1a45e089 上核对中断工作树后，确认新版已保留适配器异常处理及无效返回保护。补测 report 与 required 两种模式，异常或空返回均记录 REVIEW_INCIDENT，仅 required 拦截，两者均不触发代码返工。视觉审查与最终验证专项 98 项通过，just test 179 项通过。尚未取得独立审查读取真实页面截图的回执，原产品验收仍保持阻塞。
