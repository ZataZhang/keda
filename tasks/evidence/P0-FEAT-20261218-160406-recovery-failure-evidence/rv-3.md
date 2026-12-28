# RV-3 换版本和人工接管

隔离验证脚本在两个实际 Git 提交 `79a2409a286909d51a54d2b163e7d39a32080655` 和 `8b25cb38388654dff7ea880f5b26895333110cce` 上分别产生不同断言。第一次返工收到 `first_version_marker`，第二次收到 `second_version_marker`，未混入首轮标记。第二次返工中夹具设置 `human/taken-over`，预算上限为四次。结束后读回共 3 次调用，其中 2 次返工。另见本地 `heads` 和调用记录。

在隔离仓库执行 `kc run --repo-id demo --issue 1`，使用真实 Git、Runner 和验证脚本。本地 GitHub 夹具与接收提示词的子进程替代外部服务。检查的是失败信息传递，未测量模型修复率。

基于 `62320917` 的未提交工作树。按路径排序拼接变更的源码和测试文件，SHA-256 为 `d78effa68d440319654cc2662d75e0dd259fad958c62015aec101d69faa9d48b`。本地原始记录位于 `.agent-runner/rv/kc-rv-versions-i48aq4jg/` 下的 `received.jsonl`、`raw.log` 和 `forge-state.json`，未随文档发布。

Runner 记录“已由人工接管”并以 1 退出。剩余两次返工机会未使用。
