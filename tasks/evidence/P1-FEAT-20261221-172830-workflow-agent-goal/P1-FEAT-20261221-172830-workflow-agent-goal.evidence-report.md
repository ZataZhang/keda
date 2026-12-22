# Goal 节点验证报告

## 人审导航 / Human Review Navigation

用本机浏览器打开 `open tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/human-review-checklist.html`，可直接查看两组证据。

| 打开 | 核对 |
| --- | --- |
| `cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/rv-1-goal.txt` | 看普通模式与目标模式的轮次、交付文件和停止原因 |
| `cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/rv-2-controlled.txt` | 看补做、预算、超时和断连的实际分支 |

本地开发分支基于 3bbf6dd2。没有创建 PR 或运行远端 CI。工作区未提交，按仓库约定保留独立复核和正式验收，未归档。HTML 是本地证据阅读页，非产品截图，已在 400 和 1200 像素宽度通过 Chrome 实际打开、展开用量说明及检查三个本地链接，没有页面脚本错误。

## rv-1 · 有意制造首轮早停

2026-12-21，macOS，Codex CLI 0.179.0，gpt-6-luna。通过本地工作树的 kc 可执行文件，在隔离临时 Git 仓库和 SQLite 数据库中调用 workflow apply、run 和 run-show。独立进程重新读取执行记录、首轮消息、工具事件和磁盘文件。每组使用独立生成的校验码。合成任务要求首轮只回复 EARLY_STOP 后结束，再写文件，不涉及真实 Issue 或远端操作。脚本会消耗真实模型额度。

| 观察项 | 省略目标 | 设置目标 |
| --- | --- | --- |
| 首轮 | 1 条早停消息，0 次工具调用 | 1 条早停消息，0 次工具调用 |
| 实际交付 | 未写入，工作流失败 | 同一写入节点完成三轮，文件内容与校验码一致 |
| 后继 | 未触发 | success 边触发独立命令并校验通过 |
| 节点尝试 | 写入 1 次 | 写入 1 次，检查 1 次 |
| 用量 | 线程累计 13,610 | 线程累计 134,274，Goal 用量 15,447，两种口径不可相加 |

两组相同任务均明确要求延迟到第二轮才开始工具工作，Goal 组额外在目标说明里强调分轮要求。早期两次没有强化分轮约束时，任务均完成且下游核对通过，但第一条消息没有出现要求的标记。这两次未作为早停复现通过证据。单独试跑也出现过文件正确、目标仍活跃而触达轮数上限的情形，按未完成处理。不能由这些样本推断真实成功率或节约成本。

## rv-2 · 未交付、停止和用量

受控 CLI 测试只将 PATH 中的外部 Codex 换成受控 stdio 协议进程，使用真实配置校验、执行器、进程监督、SQLite 和工作树。每例都只有一次节点尝试，没有手工补发 turn/start。

| 模拟情形 | 重新读取的结果 |
| --- | --- |
| 自报完成但旧文件没变 | 在原线程追加一次补做，仍缺件，missing_outputs |
| 用量已耗尽，文件已写入 | budgetLimited，未放行 |
| 补做后文件内容发生变化 | complete，成功 |
| 执行超时 | 先发暂停请求，再中断活跃轮次 |
| 写入后断连 | 保留 partial，进入 needs_reconciliation，没有重放 |

在原服务上实测了正常多轮目标。额外补做、限额及故障分支采用受控协议回放，未在真实外部 Issue 上验证提交、取消或恢复。不能保证外部写操作只执行一次。已核对 WORKFLOW-001、RECOVERY-001、002、003、004 和 009，既有共享检查覆盖风险，未产生新的通用条目。

## 本地检查

- `uv run pytest --no-testmon -q tests/test_workflow_goal.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py tests/test_kedacode_operator_skill.py` 通过 125 项，记录见 rv-2-tests.txt。
- `uv run pytest --no-testmon -q tests/test_agent_runner_check_progress.py` 通过 25 项。
- `just test` 本地核心档通过 317 项，最后一次命中仓库缓存。专项与核心档可能重叠。
- `just lint --reuse`、`just lint --full`、`git diff --check` 和 MkDocs 构建通过。指南样例由真实定义校验器读取通过。
- 首次回归暴露了线程累计用量遗漏和随包技能主文件超出预算 3 个 token，均已修正并复测。第一次重复检测与编辑并行造成工作树差异，静止后重新运行通过。

## 最终源码指纹

在工作树根目录用 `shasum -a 256 -c tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/source.sha256` 复核。摘要针对本地源码和测试，不代表已经提交或独立验收。

```text
7366ebd3c934cdb115f2773ef430336b90ab0efa26e3d780d9bbd621b02feadc  src/backend/core/shared/models/workflow_goal.py
bce3175aed04c720399a0fba750297a75d9d8b36178b666b826a8f42a9e849bc  src/backend/core/use_cases/workflow_definitions.py
1ba0c328a71db73454443a919301e6dbf50985473c709b09e47e906cd595097c  src/backend/core/use_cases/workflow_execution.py
4baa9b38dc6f91944addf05652fef7fda7e3ba90d0d1db83b94f67fecf795890  src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md
531a84b700895c486490b145b7ff26424325562d72422db1d2d56e79a7ed5534  src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md
531b67234c44f4e68ad2becd4f7cda26e5b7979a36b37bc2fd305de59f6f8837  src/backend/engines/agent_runner/workflow_capabilities.py
afe014d79bc064c6b359164406fa3f5b7bce7e037027912f7f4ceb877ac60add  src/backend/engines/agent_runner/workflow_capability_executors.py
984e2a5146cee18d3b943164d7fccb2e41b022502f8bab3a0d7fce79b0a58a1c  src/backend/engines/agent_runner/workflow_goal.py
65a92f6b956e68d7cee58d6733fb3564f200e4b27f7d5931eb84bcaf52c18dac  src/backend/infrastructure/codex_goal.py
bc159b80cc46d5f8012f1238f75e799bea1c94943546f9d47a912c8cf8647cb1  tests/test_workflow_goal.py
```
