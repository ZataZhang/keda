# 重复反馈与预算

基线 3214f917，2026-12-30 本地验证。变更代码与测试路径及内容的 SHA-256 为 `67c19ba9ca7641523d73db3ace901788c73c056abb6f404bc4f716314b23e518`。

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python tests/support/workflow_delivery/goal_replay.py repeated
```

真实运行进程按预期返回 1。独立读回 3 个不同标识，7 次观测中有 4 次重复，未记录已消除项。此前两项反例均进入后续复查。

旧协议只允许一次追加。随后出现第三个反例，未突破授权，仍是未合并草稿。冻结图 1/3 轮和换人额度另由 tests/test_delivery_diagnosis.py 对照。

模型及代码托管服务使用隔离替身。以上为实施侧记录，独立验证和人审仍待完成。
