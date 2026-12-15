# Checks 效果与试用记录

下列结果只适用于记录中的版本和范围。新改动需要重新取证。

## S3-001

源于本地 MinIO 与生产 OSS 配置差异的跨项目复盘。端点、代理、SDK 版本或部署配置变化后重新核对。

**首次试用 · UNKNOWN**　KedaCode `afc04b80` 的 `scripts/backup_service/config.py` 读取端点与桶，`scripts/backup_service/s3_client.py` 的 `S3Client.upload_json` 调用 `put_object`。使用 boto3 1.43.9、空白 AWS 配置、假凭据和默认区域 `us-east-1`，在 `before-send.s3.PutObject` 捕获请求并抛出本地异常终止发送。对 `http://127.0.0.1:9000` 和 `https://oss.example.invalid`，路径均为 `/check-bucket/daily/test.json`。未连接真实服务。下一步需要目标端点的寻址约定及隔离桶验证，不能据此认定现有备份失败。

## HANDOFF-001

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

**效果记录**　各模型都看到了同一份变更摘要和人工补充的调用关系。选条单独测量，审查组直接提供检查正文。每个模型每组一次有效回答。

| 模型 | 选条 | 加入检查后的发现 | 无检查对照 | 额外 Token | 请求耗时差（秒） |
|---|---|---|---|---:|---:|
| qwen-plus | 选中 | 漏检 | 漏检 | +144 | -0.94 |
| qwen4-max | 选中 | 确认发现 | 漏检 | +209 | +0.34 |
| deepseek-v4.1-flash | 选中 | 漏检 | 漏检 | +169 | -2.29 |
| glm-5.1 | 选中 | 漏检 | 漏检 | +160 | -0.32 |
| kimi-k2.6 | 选中 | 确认发现 | 漏检 | +211 | +1.11 |

同一故障的五组配对中，加入检查后 2 组指出了缺口，无检查时 0 组指出。差值取带检查的审查请求减去无检查请求，只统计有效回答，不含路由、重试、人工整理或探针执行。单次耗时受波动影响。案例已用于调整检查措辞，不能用来估算未来检出率或节省的成本。
