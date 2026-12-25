# rv-2 清单责任与授权来源

删除及后置十项均在三次执行后停止，未转入收尾或归档。原有后置项正常交付。approved 的 main 仍有十项空框，隔离远端发布了不同的授权版本，Issue 指向新 SHA，最终归档保留授权后置项。仅改 PRD 或再改 README 均不能阻塞归档。checked 和 closeout 只写说明、勾满十项并保留待人审横幅，分别有完整日志和缺日志。两者均退回实现轮，未调用收尾，未归档，保留 WIP。只读监督器核实实际导出路径后，blocked 保留十项空框及补验动作。

`uv run python tests/support/workflow_delivery/goal_replay.py delete defer legal approved empty notes checked closeout blocked`

以下为受控执行器收到的实现或修复请求。预算列列出每次恢复收到的序号与上限，首次不占恢复次数。只读核实与收尾另计。

| 场景 | 执行次数 | 恢复序号 / 上限 | 其他调用 | 模拟仓库 HEAD |
|---|---:|---|---:|---|
| delete | 3 | 1/2, 2/2 | 1 | `f2d0c05559bc` |
| defer | 3 | 1/2, 2/2 | 1 | `3e8dad5efe69` |
| legal | 1 | 无 | 0 | `11f8832e30c9` |
| approved | 1 | 无 | 0 | `7fe5cb1cb9c9` |
| empty | 3 | 1/2, 2/2 | 1 | `4540b84f0659` |
| notes | 3 | 1/2, 2/2 | 4 | `ce2c348bbf93` |
| checked | 3 | 1/2, 2/2 | 4 | `63eaa39c2b34` |
| closeout | 3 | 1/2, 2/2 | 4 | `d3ced07b2ed3` |
| blocked | 1 | 无 | 1 | `bd91a5407c5a` |

对应的 `rv-2-<场景>.txt` 为脱敏 JSON，含逐轮请求、CLI 原始输出、交接与 Git 标识。原始文件在本地证据目录，发布由 Runner 管理。
