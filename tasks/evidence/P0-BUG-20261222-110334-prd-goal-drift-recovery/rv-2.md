# rv-2 清单责任与授权来源

删除及后置十项均在三次执行后停止，未转入收尾或归档。原有后置项正常交付。approved 的 main 仍有十项空框，隔离远端发布了不同的授权版本，Issue 指向新 SHA，最终归档保留授权后置项。仅改 PRD 或再改 README 均不能阻塞归档。只读监督器核实实际导出路径后，blocked 保留十项空框及补验动作。

`uv run python tests/support/workflow_delivery/goal_replay.py delete defer legal approved empty notes blocked`

以下为受控执行器收到的实现或修复请求。预算列列出每次恢复收到的序号与上限，首次不占恢复次数。只读核实与收尾另计。

| 场景 | 执行次数 | 恢复序号 / 上限 | 其他调用 | 模拟仓库 HEAD |
|---|---:|---|---:|---|
| delete | 3 | 1/2, 2/2 | 1 | `32b17fb227b7` |
| defer | 3 | 1/2, 2/2 | 1 | `2ab1a8c9eff2` |
| legal | 1 | 无 | 0 | `3a983d7d315e` |
| approved | 1 | 无 | 0 | `87ed40dbdb7f` |
| empty | 3 | 1/2, 2/2 | 1 | `23401664d9c6` |
| notes | 3 | 1/2, 2/2 | 4 | `31af3b9ca3f2` |
| blocked | 1 | 无 | 1 | `f208e98191af` |

对应的 `rv-2-<场景>.txt` 为脱敏 JSON，含逐轮请求、CLI 原始输出、交接与 Git 标识。原始文件在本地证据目录，发布由 Runner 管理。
