# Issue #464 人工复核清单

> 历史审阅清单。#457 的两项人工验收已记录在 main 上的归档 PRD。下文保留 #464 当时的审阅记录。当前基线的跨进程补发复跑见同一证据包的 verification plan。

**需要的决定：** 请确认下面两项现有 Human-Confirmed 内容。若报告没有清楚交代未知写入或待投递通知，错误地确认会让人工处理者误以为业务写入安全完成；如有差异，请指出具体内容。

- Issue: [#464](https://github.com/ZataZhang/keda/issues/464)
- 当前状态：Issue #464 在本轮查询时为 open / `agent/running`；本地分支 `issue-464`；[PR #469](https://github.com/ZataZhang/keda/pull/469) 为 open，查询时 head 为 `2a57dc4a604f0ff78fff27860384f75fe593a67c`。Issue #457 已关闭，标签中没有 `agent/failed`。
- 本轮改动：补全 rv-2/rv-3 故障矩阵与独立 verifier 复核；明确 PRD 发布属于建单/发布边界、证据 prune 属于显式维护边界；增加存储兼容、429 分类及 prune 默认 dry-run 测试。没有改生产实现。
- 证据入口：查看完整原始 [rv-3 报告](../P1-FEAT-20261024-162357-agent-interruption-recovery/rv-3-human-handoff.txt)；总结与写入口审计见 [evidence report](../P1-FEAT-20261024-162357-agent-interruption-recovery/P1-FEAT-20261024-162357-agent-interruption-recovery.evidence-report.md)，独立判定见 [verifier report](../P1-FEAT-20261024-162357-agent-interruption-recovery/P1-FEAT-20261024-162357-agent-interruption-recovery.verifier-report.md)。原始 `.txt`、manifest 和 harness 随本次变更提供；完整命令与指纹记录在报告中。

**已运行的检查：**

- `uv run kc evidence check --evidence tasks/evidence/P1-FEAT-20261024-162357-agent-interruption-recovery`：此前执行侧与独立 verifier 各 3/3 通过；本次证据发布修复后重跑 3/3 通过。独立 verifier 未对本次文档修复重新审查。
- `uv run pytest tests/test_github_client.py tests/test_agent_runner_recovery.py tests/test_agent_runner_publish.py tests/test_recover_publish.py tests/test_runner_recovery_store.py tests/test_issue_prd_publication.py tests/test_create_issue_from_prd.py tests/test_agent_runner_evidence_prune.py -q --no-testmon`：214 passed；独立 verifier 重跑也是 214 passed。
- `JUST_LOCAL_TEST_TARGET=tests/test_runner_recovery_store.py just test`：17 passed。
- `just lint --repo`：通过。
- 审阅反馈提供的当前 head `2a57dc4a604f0ff78fff27860384f75fe593a67c` 的 `just test all` 结果为通过；反馈未提供测试数量或完整日志。本次文档修复未重跑该套件。此前 `just test` 的两项失败及后续定向验证是历史记录，详见 verification plan。

**仍未验证：** 本地 TLS forge 不代表 GitHub 服务端传播、真实公网 DNS/TLS 或运营商链路；2026-11-30 查询 PR #469 上述 head 的检查：13 项成功、2 项跳过（包括 public PyPI 安装）；macOS install smoke 成功。跳过不计为通过；这些结果不覆盖本次文档修复的后续提交，后续 head 的远端 CI 状态尚不可知。

## 1. 确认人工交接报告是否可操作

请决定报告是否足以让处理者核对未知 PR 创建、避免盲目重发并知道下一步。若不够，确认会掩盖未解决的副作用或通知状态。

> §9.2 Human-Confirmed 项 1：§2 人工交接报告可指导操作，未知副作用和通知失败没有被隐藏；依据 rv-3 实际报告确认。

实际 runner 报告摘录：

> - 失败步骤：`ready` / `outcome_unknown`
> - 未知或未完成的对外写入：`draft_pull_request_create`：`unknown`。
> - 下一步：按操作键核对 GitHub 对端对象；确认已创建则保留现状，确认未创建且目标可安全补发后，运行 `kc run --issue 73`。
> - 通知状态：待投递；本地报告已保存，通知成功前不会标记为已送达。

`unknown` 表示请求结果仍无法从远端确认；操作键是用于核对同一写入的稳定标识。报告还说明已完成成果、重试预算与恢复入口。请按原始 rv-3 文件确认全文。

**回复格式：** “通过”，或列出缺失、误导的具体内容。

## 2. 确认 §9.1 人读呈递区符合预期

请决定实际报告呈递内容是否符合预期。若只确认摘要而未核对报告本身，PRD 的人工呈递验收将没有完成。

> §9.2 Human-Confirmed 项 2：已查看 §9.1 人读呈递区的实际产物，结果符合预期。

实际产物包含：

> “状态：自动恢复预算耗尽或需要人工处理；业务写入已停止。”
> “通知状态：待投递；本地报告已保存，通知成功前不会标记为已送达。”

**回复格式：** “通过”，或列出具体差异。

## 回复与关闭条件

请按两项分别回复“通过”或列出差异。下一步由 runner 完成交付。#464 的关闭条件是该 Issue 所列的 RV 矩阵、写入口边界审计、独立 verifier PASS、PRD 执行侧状态收口及 #457 标签核查均已交付；人工回复记录在 PRD 现有 Human-Confirmed 项中。本清单只是审阅入口，不增加验收条件。PRD 保持 `🧍 待人工验收`，直到人工结果落入 §9。
