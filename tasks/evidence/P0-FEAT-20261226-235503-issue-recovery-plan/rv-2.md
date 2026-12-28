# 监督额度与版本漂移

运行 `uv run pytest -o addopts='' -q -s tests/test_recovery_selection.py -k supervision`。在单独临时仓库调用发布交接入口，受控 gh 在监督读取评论时拒绝请求。SQLite 中交接成功、监督失败，修复次数来自两条不同提交上的远端返工事件。诊断后创建并推送新提交至本地裸仓，更新 gh 返回的 head，再由新进程预览和确认。测试比较实际 Git SHA、回执、工作流及 POST 次数。

```text
supervision 监督修复额度已耗尽（2/2）；不会重新调用监督或修复执行器；记录提交 73256512bae14c381415a606a4f716b417273c93，当前提交 db1b86f94f50fbbd7554bdbdae30a03073e586b9，旧结果失效 {'used': 2, 'limit': 2, 'remaining': 0}
```

确认退出 4，数据库中的监督运行未变化，POST 为零。此处使用隔离的远端事件，未实际付费调用两轮修复模型。首轮曾与未结束的交付图共用同一 Issue，工作流正确拒绝重复启动，随后隔离场景重测。
