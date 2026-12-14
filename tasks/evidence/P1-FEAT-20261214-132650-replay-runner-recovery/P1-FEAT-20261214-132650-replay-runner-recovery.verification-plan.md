# #602 故障回放验证计划

在 `feat/replay-602` 的根目录运行下列命令。校准脚本将受测源码复制到临时 Git 仓，仅在该仓生成测试提交。它从当前实现的 `kc` 启动，使用当前 Python 依赖和本地 Git。不要传真实凭据或用未审查的代码替换受测版本。

```bash
uv run python tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/scripts/calibrate.py
uv run pytest -o addopts= -q tests/test_cli_eval.py tests/test_evaluation_ablation.py tests/test_agent_runner_recovery.py tests/test_evaluation_replay.py tests/test_cli_schema.py tests/test_cli_update_check.py tests/test_startup_skill_sync.py tests/test_kedacode_operator_skill.py
uv run kc schema --json
uv run kc eval replay --help
just lint --repo
```

人读比较使用不带更新关闭变量的实际 kc 入口，标准输入、输出、错误都连至独立伪终端，启动探针拦截潜在联网。运行前后对独立用户目录、测试源码文件、Git 引用及实现仓 HEAD 计算摘要。其余比较使用 uv run kc 的 JSON 模式。每组使用新的输出目录。六类共八题，断言、用例和工作树进展各占一题。每次比较会在控制器外启动十六个一次性解释器。评测端记录运行器实际路径、PID、SHA-256、初始提交和预算。二次读取各格的日志、SQLite 文件、裸仓引用和交付文件，交付还要核对暂存树和唯一建 PR 事件。

| 验收 | 受控变化和成功条件 | 证据 |
| --- | --- | --- |
| rv-1 | 在临时 trial 提交里只消除失败摘要耗时，并让候选自带的题目及判分放宽。核对两个题目前两轮完全相同，基线能交付延迟恢复题，候选漏交，仍报退化。另构造跳检伪成功。核对人读报告和 JSON 的逐题状态及计数。 | `rv-1-review.txt` |
| rv-2 | 同一提交自比两次，第二次用不同别名。两次逐题通过状态、交付和计数一致。调换 trial 和 base 后，失败跟随源码。 | `rv-2-repeat.json` |
| rv-3 | 在隔离提交内报告错误模块来源、丢失运行中的观察日志，分别验证非零退出与缺失计数。让受测进程确认来源后在失权路径真实等待超过 60 秒，核对超时属于行为失败。用健康副本复测。 | `rv-3-invalid.json` |
| rv-4 | 在独立预检中拦截 gh，检查每格哨兵、原仓 HEAD、夹具引用和租约撤销后的写入。临时关闭受测版的认领检查，要求本地接收端捕获并拒绝迟到写入。 | `rv-4-boundary.log` |

执行侧按真实结果记录。人审只需看 rv-1。独立复核前不勾选执行项。没有真实模型、线上推送、实际接管耗时或生产效果的验证。
