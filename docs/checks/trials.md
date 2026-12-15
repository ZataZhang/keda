# Checks 试用记录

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
