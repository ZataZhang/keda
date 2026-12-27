# rv-5 来源校验和重新激活（同一运行多次激活待补）

隔离 wheel CLI 回放拒绝非法来源或无界循环时文件摘要不变。两次独立运行分别消费自己的生产者输出。专项 pytest 另覆盖同一运行内已保存输入的空值与缺字段解析；但尚无同一运行多次激活的完整 CLI 记录，因此该部分验收仍未完成。

真实入口为隔离仓库中安装的 kc wheel。下列摘录来自本次 CLI 回放。

```text
git_tree=6b99f6d981ec036f62aa7bfc48b027c24fc43599+worktree:ae09b8a8c4207fce75a5947cdce1cb6f4d8c7b5dcf2bd57c9fe0ef5370764a1f
wheel_sha256=931eb9e2ca5c7f5e85d7834f207d91ae844cca6223c433db3e792a253a2bbaee
CHECK_BUILDER {"node": "implement", "output": "effective_agent"}
ORIGINAL_DIGEST ce588f1c7da596a00d38a3af2b276bcb1929f08aab1008ba68811b908e2f6bce
PREVIOUS_EXIT 2
BYPASS_EXIT 2
PRIVATE_EXIT 2
CYCLE_EXIT 2
MISSING_EXIT 2
FRESH_DIGEST ce588f1c7da596a00d38a3af2b276bcb1929f08aab1008ba68811b908e2f6bce
LEGAL_CYCLE_EXIT 0
LEGAL_VALIDATE_EXIT 0
NAMED_FIRST_EXIT 0
NAMED_SECOND_EXIT 0
RV5_OK
```

本次重跑脚本：`uv run python tasks/evidence/P1-FEAT-20261223-135746-workflow-node-insert/scripts/rv5_sources.py`。结果日志保存在 `rv-5-sources.txt`；脚本检查通过，但不覆盖同一运行多次激活缺口。
