# Issue #708 真实入口证据报告

在相同的六次恢复预算下，旧版执行七次仍缺交付物。修复版第二次执行完成导出，真实子进程读回两行，在线投递仍未验证。四组共 19 个受控场景通过断言。执行器及 GitHub 为本地替身，结果不能用于估计真实模型的成功率。

| 入口 | 核对重点 |
|---|---|
| [rv-1](rv-1.md) | 首次纠偏、导出结果和外部契约 |
| [rv-2](rv-2.md) | 删除、后置、授权版本、仅说明、全勾选、缺日志、真实实现与验证阻塞 |
| [rv-3](rv-3.md) | 预算、第三轮成功、停滞、人工接管和恢复 |
| [rv-4](rv-4.md) | 历史、摘要、脱敏与未知基线 |

## Console 真实入口

2026-12-26 在 57290d1d 构建并启动隔离 Console。真实浏览器从 Dashboard 打开本轮 handoff 运行的详情，隐藏执行机器列后复核缺口、授权动作、错误和脱敏结果。验证层级为本地真实入口，远端服务与 Agent 为夹具。

真实 kc Console 使用隔离运行的 SQLite 历史。通过 Dashboard 点击 demo#1 打开详情，滚至「需要关注」。列表通过「显示内容」隐藏执行机器列，使用 2048 像素宽视口。未注入页面状态。截图展示的是本轮本地回放结果。

![任务列表在截断前显示账号缺口](rv-4-list.png)

![详情显示授权缺口、证据、责任人、最近提交错误和脱敏标记](rv-4-detail.png)

Issue 替身记录了交接与历史。模拟 Draft PR 反向链接的写入未确认，Runner 未重发。该观察不证明外部发布成功。

## 复验

环境为 kc 0.13.0、Python 3.13.13、Git 2.54.0。命令与负控见同目录 verification-plan，原始证据和散列见本地 evidence.json 与 tree-binding.json。逐轮导出已去除私有路径、主机和模拟凭据。候选树由 HEAD 树和此次全部变更按 Git 对象格式只读计算，提交后由 Runner 对照实际树。

- 在仓库根执行 `uv run pytest --no-testmon -q tests/test_agent_recovery_diagnosis.py tests/test_agent_runner_closeout.py tests/test_agent_runner_prd_delivery.py tests/test_agent_runner_check_progress.py tests/test_agent_runner_recovery.py tests/test_agent_runner_resume_flow.py tests/test_agent_runner_stall_recovery.py tests/test_agent_runner_run_once.py`，161 项通过。
- 仓库检查使用 `just lint --repo`，含全文件检查、复用检查、`just test` 与严格文档构建。原始输出见本地 checks-lintfinal.txt。

## 本轮对账

独立行为复核覆盖 19 个场景。自动重放中第 1、3、4 组通过，第 2 组超过 300 秒，随后在 57290d1d 单独执行全部 9 个场景并通过。本轮另复跑 handoff 并重新采集 Console 列表和详情。此前报告的树绑定和旧截图已更新，仍待最终签核。

- RECOVERY-001 / RETRY-001 · 受控入口核对恢复次数、停滞与第三轮成功，详见 rv-3。
- RECOVERY-005 · 追加轮的最近错误与上次判断分别展示，详见 rv-4。
- 交付门禁 · checked 有完整日志，closeout 缺日志。二者均保留十条已勾选文字和人工空框，但只有 README，核实未通过，回到实现轮并保留 WIP。doc 从未完成的文档责任开始，交付 README 后成功归档。详见 rv-2、rv-3。
- 效果记录 · #708 | Codex | 手动选条 | 已知的正常归档与收尾绕过可复现 | 无对照 | kc 隔离回放 | 未计量。
- 实现基线为 57290d1d。下表为本轮本地证据指纹，正式发布、提交树复验与独立签核由 Runner 完成。

| 证据 | SHA-256 |
|---|---|
| `evidence.json` | `b5efd4009fc46e571281d8ac28364a5e207499ef354bb8ff7671ef6c658b0d09` |
| `rv-1-old.txt` | `0bc753f2ec9c43148ff933cfa420e132fb5e78d97456aa27bacf76150438b694` |
| `rv-1-export.txt` | `f93cfd44d33798f268e39cab3c16060c23e3a447145c231d8f3c346fada44026` |
| `rv-1-contract.txt` | `c2d025e4bd0fd0bbf04d0293ec3ed35426a89da1222b3879b1e9ea9568390994` |
| `rv-2-delete.txt` | `3dc45849745b6acd03854ef31e889bbe0ebe9cd198f1976f7541047b049ffbe6` |
| `rv-2-defer.txt` | `138a00a844fada6214f7217df72de6de7754a129752fbf0008f1782cfee75406` |
| `rv-2-legal.txt` | `d4f31173143d21346e20c24fb65ab17e62cd77a22d1f2fc29adc087b96614688` |
| `rv-2-approved.txt` | `7b2bc9924a7843a713709a7fb256efb20adf3ce01ee0613e2ca62d7f5705b8d0` |
| `rv-2-empty.txt` | `0296ac6db40ed4a835435c8706768ed59e411cf05a5b2dd38fac8c087672e66b` |
| `rv-2-notes.txt` | `ac398b84da22b36e2fafada51967bc5c2c957c4dc6185ce90b6162dc3bc58bf1` |
| `rv-2-checked.txt` | `c14371010b25f7cda28112ac92cc07a6659b9282e5dc52acb9cd7778a34629cb` |
| `rv-2-closeout.txt` | `8352737027f37c50b8f1cf78cd25d453f41a744c61b96c0100f148409e695550` |
| `rv-2-blocked.txt` | `9b118d6da439191f932dd9ca81c0d3f4adeac988f8b1bc2927805d1858287b00` |
| `rv-3-doc.txt` | `b599fa07b84be0ca2c102c6593e847f986497a71127d8b73b5a72c58f795c849` |
| `rv-3-investigate.txt` | `a745d61f3325c54cf4638800b8ac9b45721ec75861bf03495f61caec9b6e4902` |
| `rv-3-stall.txt` | `e9c420abfb8035928a232f8d58f2246553b624d56b810c91c63f7fd22f34ca11` |
| `rv-3-takeover.txt` | `675096d013abe9f83a50bfe407adb6578fec27867a62d77d0304c704bf26a81a` |
| `rv-3-resume.txt` | `dbe56ae6b83ab77f529e1665857b516ca2ffd786a4928e7fe5674a310fc10d14` |
| `rv-4-handoff.txt` | `152f4e788f41c27e2c7d104a43880680f479305695fea292a28fd061180e6710` |
| `rv-4-unknown.txt` | `756c851233d5adf8afb7e00c4b62e115d372b500423615fa13dfc977008cf565` |
| `rv-4-list.png` | `26c6b117e5c9ca8cf20469ab9e5b29ca411a4e844893eacac5e742f87a448436` |
| `rv-4-detail.png` | `60896450bbf8f1c9c0610733954c14572288a6465d9787edc4e473e652e5eb71` |
