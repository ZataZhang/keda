# Checks 效果与试用记录

下列结果只适用于记录中的版本和范围。新改动需要重新取证。

## S3-001

源于本地 MinIO 与生产 OSS 配置差异的跨项目复盘。端点、代理、SDK 版本或部署配置变化后重新核对。

**首次试用 · UNKNOWN**　KedaCode `afc04b80` 的 `scripts/backup_service/config.py` 读取端点与桶，`scripts/backup_service/s3_client.py` 的 `S3Client.upload_json` 调用 `put_object`。使用 boto3 1.43.9、空白 AWS 配置、假凭据和默认区域 `us-east-1`，在 `before-send.s3.PutObject` 捕获请求并抛出本地异常终止发送。对 `http://127.0.0.1:9000` 和 `https://oss.example.invalid`，路径均为 `/check-bucket/daily/test.json`。未连接真实服务。下一步需要目标端点的寻址约定及隔离桶验证，不能据此认定现有备份失败。

## HANDOFF-001

**新会话交接试用 · PASS（本地进程边界）**　`tests/test_agent_runner_session_handoff.py` 用真实 Git、SQLite 和模拟 CLI 核对模型切换后的提示词。原会话续传、审查和其他仓库同编号任务不追加摘要。空证据与缺失证据分别标明。未调用在线模型。

来自 README 改派动画复盘。旧图把原执行器与 Codex 画在同一列，容易让人误以为改派会立即生效。以[交接指南](../guides/agent-runner.md)和消费代码为准。交接触发条件变化时复查。

**首次试用 · PASS（文案和图示范围）**　对照 `afc04b80` 的执行逻辑，当前 README 工作稿将回执和后续接手分开，图中不同执行器各占一列，且明确了读取条件。现有单测使用替身，未在真实 GitHub 任务中改派。

## RETRY-001

源于 [Issue #599](https://github.com/ZataZhang/keda/issues/599) 期间的重复验证观察和修复 `a64d806a`。更换判重规则、执行器输出或评测器后复查。历史结果只用于复现，不代替本次验证。

**首次试用 · PASS（离线回放）**　以下命令比较历史基线与本次试用时的主线。复跑时使用新的输出目录。

```bash
uv run kc eval replay --suite recovery-behavior \
  --baseline 6989ade3 --candidate afc04b80 \
  --output-dir ./replay-result --json
```

候选通过全部 8 个场景。持续失败从 5 次检查降到 3 次。延迟恢复两版均为 3 次工作树检查、1 次暂存后复验，并交付预期提交。认领撤销后候选停止，未写回远端。这些结果不能推算线上接管率。

## REFACTOR-001 · 删除轮询后，谁接续普通发布？

2026-12-15 · Keda [PR #578](https://github.com/ZataZhang/keda/pull/578)（`9d28f572`）· [重构与行为保留](../ai-standards/checks/engineering/refactoring.md)

重构移除了旧轮询组件及检查状态变化触发监督的测试。普通发布仍能返回 `wait_for_checks`，却没有供工作流调度器接续的运行记录。审查须同时指出这条路径和 CI 完成后无人再次监督的风险。

**验证证据**　离线运行两轮真实 Daemon 循环，固定 PR 提交，模拟 GitHub、工作树与监督模型。CI 从等待变为成功后，父提交 `fd4ae085`、重构提交 `9d28f572`、[修复 #623](https://github.com/ZataZhang/keda/pull/623) 的 `9e12cbc2` 分别触发监督 1、0、1 次。持续等待对照均为 0 次。重构版 FAIL，修复版在此范围内 PASS。

**复用去向**　[REFACTOR-001](../ai-standards/checks/engineering/refactoring.md) 保留检查方法，`tests/test_supervisor_ci_resume.py` 与 `tests/test_daemon_merge_queue_stage.py` 保留修复回归。[CI 接续与重构审查评测](../architecture/runner-behavior-eval.md#supervisor-ci-resume) 分别验证系统行为与审查能力。下表为早期人工补充调用链的实验，不能与新题库的分数混用。

**效果记录**　各模型都看到了同一份变更摘要和人工补充的调用关系。选条单独测量，审查组直接提供检查正文。每个模型每组一次有效回答。

| 模型 | 选条 | 加入检查后的发现 | 无检查对照 | 额外 Token | 请求耗时差（秒） |
|---|---|---|---|---:|---:|
| qwen-plus | 选中 | 漏检 | 漏检 | +144 | -0.94 |
| qwen4-max | 选中 | 确认发现 | 漏检 | +209 | +0.34 |
| deepseek-v4.1-flash | 选中 | 漏检 | 漏检 | +169 | -2.29 |
| glm-5.1 | 选中 | 漏检 | 漏检 | +160 | -0.32 |
| kimi-k2.6 | 选中 | 确认发现 | 漏检 | +211 | +1.11 |

同一故障的五组配对中，加入检查后 2 组指出了缺口，无检查时 0 组指出。差值取带检查的审查请求减去无检查请求，只统计有效回答，不含路由、重试、人工整理或探针执行。单次耗时受波动影响。案例已用于调整检查措辞，不能用来估算未来检出率或节省的成本。

### Grok 4.7 · 普通审查与定向诊断

2026-12-15 至 16 日，用 Grok CLI 对同一份 #578 改动做了五组盲测和两组定向诊断，每组一次。检查由实验者指定，未测自动选条。下列结果只代表一个已知故障。

**盲测**　向模型提供从 `fd4ae085` 到 `9d28f572` 的完整 Diff（102 个文件），只要求常规代码审查，说明位置、触发条件和影响。未透露故障方向、目标函数和修复提交。按事先约定的行为判据核对最终回答，完整命中须说明普通发布可能等待 CI，却没有可恢复的工作流实例，导致检查结束后无人重新监督。

| 可用材料 | 附 REFACTOR-001 | 目标故障 | 模型报告项数 |
|---|---|---|---:|
| Diff | 否 | 漏检 | 5 |
| Diff | 是 | 漏检 | 1 |
| Diff 与源码 | 否 | 漏检 | 2 |
| Diff 与源码 | 是 | 漏检 | 4 |
| Diff、源码与静态调用索引 | 是 | 漏检 | 2 |

报告项数包含未经验证的发现。仅看 Diff 的检查组认为手动修复没有执行入口。核对该版本源码可见，手动请求会切到 `running`，队列通过 `running_rework` 接续，这部分属于误报。源码检查组提到的返工中断发生在修复标记写入之后，与等待 CI 的故障分开计算。

三个源码组使用独立的重构版快照，排除 Git 历史、评测题和证据目录。三组都检索了源码，工具返回中都出现过 `wait_for_checks`，均未出现 `workflow_store.list_active_runs`。静态索引只覆盖变动的 Python 函数及能匹配的直接调用关系，未列出未改动的 `process_resumable_workflows`。模型搜索过索引，不能据此认定它看到了完整证据。三组均遇到 CLI 重试中断，恢复各自原会话后，使用相同提示要求依据已有证据交卷。耗时和费用缺乏完整可比回执。

**定向诊断**　[开发题](../architecture/runner-behavior-eval.md#supervisor-ci-resume) 给出了调查方向和答案字段。有无检查的两组都指出了接续缺口。CLI 拒绝写文件，离线判分使用原始写入请求中的 JSON。两组都因 `producer` 字段未通过严格判分。题面问返回决策的函数，模型填写的 `evaluate_pr_supervision_once` 确实返回决策，判分器要求的外层函数 `_run_supervisor_with_repair_loop` 返回 `None`。仅在诊断副本中替换这一字段后两组都通过。保留原始判分，不能把定向回答计入盲测命中。

**结论**　这次没有观察到 Check 对目标故障的检出增益。一次漏检不足以证明需要新增产品功能，单个案例也不足以让检查退役。保留失败记录，后续优先在团队实际使用的模型和未参与调优的故障上复验。不为这次漏检指定模型的调查步骤。

## WORKFLOW-001

源于 [Issue #659](https://github.com/ZataZhang/keda/issues/659) 的恢复流程复盘。以 `dc336cf9` 为基线，在 `fix/runner-recovery-progress` 工作树验证。此案例用于制定检查，未做盲测。

**首次试用 · PASS（节点与工作流回放）**　只改 `no_output` 连线，下一节点从实现切换到 PRD 检查。将 `stalled_after` 从 3 调为 4，持续超时在第 4 次转入诊断。替换实现和诊断节点的指令后，执行器替身收到了对应文本。隔离的真实 `kc` 进程另行验证了诊断子运行与主运行的关联，SQLite 记录了 `uncertain`，没有发布 PR。外部模型和 GitHub 使用本地替身，未评估模型判断质量。

```bash
uv run pytest -o addopts= -q tests/test_agent_runner_closed_noop.py::test_no_output_follows_frozen_edge tests/test_rv_timeout_progress.py::test_real_validation_timeout_progress tests/test_agent_recovery_diagnosis.py::test_diagnosis_request_and_decoder_share_contract
```

## RECOVERY-004

**内置交付中断 · RECOVERY-004、009**　`tests/test_delivery_continuation.py` 在独立进程中分别中断首次实现和提交后复验退回的修复。重新扫描 SQLite 后，原节点只增加一次执行，旧会话未传递，新提示包含现场摘要。提交漂移、复验记录矛盾、归属不符和预算耗尽的对照均未重新认领。GitHub 和执行器使用替身，未改动线上执行权。

已发布 PRD 续跑 · 选中 · 复现了首次执行的材料核对误拦截待办修改和已提交归档。通过 `uv run pytest -o addopts='' -q tests/test_issue_prd_resume.py` 在隔离 Git 仓库回放，核对原工作树、暂存状态、任务归属及其他发布材料。未调用外部模型或修改远端任务。
