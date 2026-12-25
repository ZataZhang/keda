# rv-3 进展、预算与中断

纯文档认领时有 README 执行空框，核实文档后一次完成。无文件的新结论“接口已核实”进入第三轮并成功。重复证据在第二轮后转诊断。外部接管改成 blocked 后仅一次调用。发布查询断连后记录 waiting，原进程退出，替身将租约时间提前到已过期，kc recover 重新排队，再次 kc run 复用提交。仅一次执行器调用和一个模拟 PR。

`uv run python tests/support/workflow_delivery/goal_replay.py doc investigate stall takeover resume`

以下为受控执行器收到的实现或修复请求。预算列列出每次恢复收到的序号与上限，首次不占恢复次数。只读核实与收尾另计。

| 场景 | 执行次数 | 恢复序号 / 上限 | 其他调用 | 模拟仓库 HEAD |
|---|---:|---|---:|---|
| doc | 1 | 无 | 1 | `c63d714d4604` |
| investigate | 3 | 1/2, 2/2 | 0 | `21c8f15b8600` |
| stall | 2 | 1/2 | 1 | `e0792fd3916d` |
| takeover | 1 | 无 | 0 | `cf0c3bb8f2c8` |
| resume | 1 | 无 | 0 | `3d1722ec81ef` |

对应的 `rv-3-<场景>.txt` 为脱敏 JSON，含逐轮请求、CLI 原始输出、交接与 Git 标识。原始文件在本地证据目录，发布由 Runner 管理。
