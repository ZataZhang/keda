# rv-2 · 候选漂移与正式来源复验

验证层级：真实入口 e2e（多次独立 `kc run --repo-id beta --issue 24` 子进程 + 新进程 fresh-state 核对）。

替身边界：托管传输（`gh` → 本地状态 JSON）与编程 Agent（本机探针脚本）；git fetch/checkout、离线 wheel/npm 构建、四类消费者和业务验证脚本均为真实执行。

- 候选 A 阶段交付拦截: `{'kc_run_exit': 0, 'report_status': 'ready', 'head_sha': 'c415c63b9a91f4a9b05c61ca5c37da36af4aec85', 'merge_sha': '', 'consumer_markers': ['A'], 'recheck_passed': False, 'created_at': '2026-12-30T16:34:37.470256+00:00'}`
- 漂移 A→B 后旧报告冻结与 B 重备: `{'new_head_sha': 'ba4f6c27cdd4586f12a2e4e25f72de3ee978b0f1', 'generation': 2, 'consumer_markers': ['B'], 'frozen_reports_for_A': 1, 'old_service_stopped': True, 'created_at': '2026-12-30T16:34:46.155954+00:00'}`
- 负控（合入行为变化首次正式验证失败、不继承候选绿灯）: `RED_CONFIRMED (M 首次正式验证失败，未继承 B 绿灯)`
- 正例（正式 M 重验通过后恢复交付资格）: `GREEN_CONFIRMED (正式 M 重验通过后恢复交付资格)`

原始记录：[rv-2-revalidation.txt](rv-2-revalidation.txt) · [rv-2-probe.json](rv-2-probe.json)
