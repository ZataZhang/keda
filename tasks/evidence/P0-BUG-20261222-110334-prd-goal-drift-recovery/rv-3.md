# rv-3 进展、预算与中断

纯文档认领时有 README 执行空框，核实文档后一次完成。无文件的新结论“接口已核实”进入第三轮并成功。重复证据在第二轮后转诊断。外部接管改成 blocked 后仅一次调用。发布查询断连后记录 waiting，原进程退出，替身将租约时间提前到已过期，kc recover 重新排队，再次 kc run 复用提交。仅一次执行器调用和一个模拟 PR。

`uv run python tests/support/workflow_delivery/goal_replay.py doc investigate stall takeover resume`

以下为受控执行器收到的实现或修复请求。预算列列出每次恢复收到的序号与上限，首次不占恢复次数。只读核实与收尾另计。

| 场景 | 执行次数 | 恢复序号 / 上限 | 其他调用 | 模拟仓库 HEAD |
|---|---:|---|---:|---|
| doc | 1 | 无 | 1 | `03082896b07c` |
| investigate | 3 | 1/2, 2/2 | 0 | `21e48b861b31` |
| stall | 2 | 1/2 | 1 | `ee7eb153341c` |
| takeover | 1 | 无 | 0 | `d72a3f1d7147` |
| resume | 1 | 无 | 0 | `3b7c923fb376` |

对应的 `rv-3-<场景>.txt` 为脱敏 JSON，含逐轮请求、CLI 原始输出、交接与 Git 标识。原始文件在本地证据目录，发布由 Runner 管理。

## 持久状态复查

2026-12-26 在原 CLI 退出后，从独立 Python 进程只读打开各场景的 console.db。逐项比对原始日志中的提交、恢复序号、实现次数和终态。下表为隔离场景的 Issue 标签，与项目实际工单分开记录。

| 场景 | delivery 运行编号 | 已用恢复次数 / 配置上限 | 工作流终态 | 模拟 Issue | 分支 HEAD |
|---|---|---|---|---|---|
| investigate | `ca666711-dab0-4837-87a9-ec50307f7ccd` | 2/2 | succeeded | agent/automated-review-passed | `21e48b861b31` |
| stall | `0f3cda19-be9b-4d2e-bf9d-8edd1b384a7f` | 1/2 | failed | agent/failed | `ee7eb153341c` |
| resume | `108e2762-8dd2-4a3a-a4c0-973a67c04073` | 0/2 | succeeded | agent/automated-review-passed | `3b7c923fb376` |
| doc | `cf4c8595-f5f5-406a-b224-08b54481898e` | 0/2 | succeeded | agent/automated-review-passed | `03082896b07c` |
| takeover | `2bf63684-68f0-4a81-9720-0a462db19f78` | 0/2 | failed | agent/blocked | `d72a3f1d7147` |

上限取自场景 repository/.kedacode.toml 的 max_recovery_attempts。按 attempt_records 中不同的 attempt_number 计数并扣除首次执行。stall 的重复失败行只计一次。resume 从 runner_recovery_runs 读到 recovery_attempts 为 0、recovery_state 为 completed，保留一次实现和一个 PR。工作流终态来自 workflow_runs 中 workflow_id 为 delivery 的行。接管场景的自动流程失败，forge-state.json 保留外部写入的 blocked。以上五行分别与 rv-3 对应的原始 JSON 及独立 git rev-parse HEAD 相符。
