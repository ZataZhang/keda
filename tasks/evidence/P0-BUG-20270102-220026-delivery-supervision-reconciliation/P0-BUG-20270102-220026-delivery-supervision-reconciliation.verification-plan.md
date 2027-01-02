# 验证方法

在代码树根目录用工作树虚拟环境和 tests/support/workflow_delivery/replay.py 提供的隔离现场。临时脚本位于本地证据目录 scripts，原始记录留存本机。导出 T 为该脚本目录，并将工作树 .venv/bin 放在 PATH 首位。

```sh
python "$T/runrv.py" receipt-current > "$T/end-current"
python "$T/runrv.py" receipt-moved > "$T/end-moved"
python "$T/lease2.py" receipt-lease > "$T/lease2-log"
python "$T/mergerv.py" merge-journal > "$T/m-journal"
python "$T/readprobe.py"
python "$T/lease3.py" receipt-lease-resume > "$T/lease3-log"
python "$T/probe3.py"
```

独立进程只读查询 workflow_runs、workflow_node_attempts 和 runner_external_operations。对比远端分支、工作树状态和外部调用次数。要求原提交成功且移动提交停止，旧客户端零推送，新客户端单次推送，合并只发一次且最终确认。没有真实托管端读回前不认定外部写入验证完成。
