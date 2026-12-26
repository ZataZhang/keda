# 真实入口验证计划

在仓库根目录使用 uv 已同步的环境。每例由独立 HOME、临时仓库、bare 远端与本地 HTTPS GitHub 替身启动。运行 `kc run --issue 1 --repo-id demo --progress`。控制执行器按收到的纠偏内容、已有文件和验证结果响应。旧版从 39506e0b 读取源码。所有模拟发布只在本机完成。

前置工具包括 Python、Git、gh、jq、OpenSSL 和 PRD skill。Console 需先运行 `just console-sync`，再以 `RV_CONSOLE=18679` 运行 handoff 用例，从 Dashboard 打开 demo#1，滚到「需要关注」。

## rv-1 离线导出与契约阻塞

旧版本六次恢复仍无导出；缺接口契约时禁止继续。

`uv run python tests/support/workflow_delivery/goal_replay.py old export contract`

## rv-2 清单责任与授权来源

未批准移交、删除、仅 PRD 及说明文件不能作为交付凭证。

`uv run python tests/support/workflow_delivery/goal_replay.py delete defer legal approved empty notes checked closeout blocked`

## rv-3 进展、预算与中断

依据归档 PRD 版本 7b49cf01 的 rv-3 补验。无新调查结果应停滞，接管和重连都不能重复派发。沿用真实 kc、隔离 HOME 和本地 GitHub、执行器替身。每个场景结束后由 goal_readback.py 在新进程读取持久预算与运行记录，对照逐轮请求和 CLI 终态，将 readback 写入 rv-3-<场景>.txt。实际重试上限固定为 2，读回回退值设为 0 以暴露缺失记录。

| 场景 | 已用 / 剩余 | 预期任务状态 |
|---|---|---|
| doc | 0 / 2 | completed |
| investigate | 2 / 0 | completed |
| stall | 1 / 1 | failed |
| takeover | 0 / 2 | blocked |
| resume | 0 / 2 | deferred → completed |

`uv run python tests/support/workflow_delivery/goal_replay.py doc investigate stall takeover resume`

## rv-4 交接摘要和脱敏

缺失基线不能推断已完成，模拟凭据不得出现在公开摘要中。

`uv run python tests/support/workflow_delivery/goal_replay.py handoff unknown`
