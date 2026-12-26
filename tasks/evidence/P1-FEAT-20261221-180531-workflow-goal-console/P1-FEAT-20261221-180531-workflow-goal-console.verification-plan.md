# 工作流目标配置与执行监控 · 验证计划

- PRD：`tasks/archive/P1-FEAT-20261221-180531-workflow-goal-console.md`
- 实现基线：stack 上游 #705 / PR #772 已合入当前工作树。
- 真实边界：Chromium → `/app/workflows/` → FastAPI → Core → 仓库 JSON / SQLite → 新浏览器或新 CLI 进程回读。
- 隔离：每项使用新的临时 Git 仓库、`KEDACODE_CONFIG`、SQLite 和 Console 端口。无远端、无真实业务数据。
- 外部执行器：rv-1、rv-3 使用真实 Codex 0.180.0；rv-5 仅在外部进程边界使用确定性断连/用量夹具，产品校验、状态判断和持久化不替换。

## 逐项命令

以下命令均从工作树根执行，脚本先运行负控并要求非零，再从全新样本执行正向。每项结束立即写入对应 `rv-N-command.txt`、`rv-N-negative-control.txt`、`rv-N-independent.txt` 和真实页面截图。

| 项目 | 命令 | 关键断言 |
| --- | --- | --- |
| rv-1 | `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv1` | PATCH 200；新 revision 不同于旧运行；新运行实际驱动 managed；旧运行独立回读仍保持旧 revision。负控要求 revision 不变，必须失败。 |
| rv-2 | `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv2` | 原生 max_turns 限制和 Claude 未验证原因可见且保存禁用；显式单次保存不含 goal。负控要求原生可保存，必须失败。 |
| rv-3 | `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv3` | 请求中不显示已生效；真实 pause/resume/cancel 回执均为 applied；取消返回和 Escape 零请求，确认后 cancelled。负控要求回执前已生效，必须失败。 |
| rv-4 | `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv4` | 两个独立浏览器上下文先后保存；旧版本 409，A 草稿不变，B 最新版本可对照并独立回读。390px 深色。负控要求草稿被 B 覆盖，必须失败。 |
| rv-5 | `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv5` | 写入后断连为 needs_reconciliation；第二轮达到 max_turns 且剩余 0；两种记录均无重跑按钮。负控要求出现重跑按钮，必须失败。 |

## 主演示与呈递检查

- `uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_demo.py` 独立录制四步真实 Console 演示，不复用回归视频；每步中文字幕停留至少 3.3 秒。
- 证据报告使用 `<video controls src="demo-goal-console.mp4"></video>` 原生播放器，随后直接调用 `ensure_video_evidence_embedded` 验证，不接受仅有文件或普通链接。
- 当前 PRD 与 Issue 只声明 rv-1 至 rv-5；永久解析修复只接受合法复选框。活跃 runner 仍缓存原始 17 项且不接受缺块，故 6–17 使用 `verify_attachment.py` 对 12 个真实附件执行缺失负控、路径/类型/字节数/SHA-256 校验；这些兼容块不虚构用户场景，也不承担产品行为验收。

## 证据判别与限制

- 截图只在真实生产路由和真实 API 上采集，标注为 `live integration / real user flow`；不使用原型、组件预览或手工状态注入。
- `rv-N-independent.txt` 保存当前 HEAD、实现差异摘要、工作流 show 和新 CLI 进程 run-show 原始 JSON，不包含凭据。
- 负控只反转有判别力的验收断言；环境错误、找不到浏览器、无测试或 CLI 用法错误不算负控通过。
- Playwright 只延迟真实控制请求 500ms 以观察“请求中”，不修改响应、状态或回执。
- 真实 Agent 的具体文案与完成结果不作为质量断言；验收只检查配置、驱动、状态、回执和持久记录的一致性。
