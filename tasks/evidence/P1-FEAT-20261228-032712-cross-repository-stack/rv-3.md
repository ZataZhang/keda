# rv-3 · 取消候选后的租约恢复与自有资源清理（verifier 项）

验证层级：真实入口 e2e（多进程独立 `kc run --repo-id beta --issue 25` 崩溃、取消后恢复）。

替身边界：托管传输（`gh`）与编程 Agent；git、候选环境、回环服务进程、进程清理与依赖/交付门禁均真实运行。

- 崩溃后现场（未提交文件 + 存活自有服务）: `{'kc_run_exit': 1, 'owned_service_pid': 45712, 'owned_service_alive': True, 'unrelated_pid': 45596, 'unrelated_alive': True, 'wip_preserved': True, 'lease_state': 'active'}`
- 负控（同名无关进程 + 替换旧租约）：误杀/丢失/继续任一发生即失败 `EXPECTED_FAIL_VERIFIED (同名无关进程存活、改动保留、未继续、交付复核为红)`
- 正例（恢复自有租约清理后只停自有服务、保持暂停）: `GREEN_CONFIRMED (仅清理自有服务、保留未提交、恢复后仍暂停交付)`

原始记录：[rv-3-recovery.txt](rv-3-recovery.txt) · [rv-3-probe.json](rv-3-probe.json)
