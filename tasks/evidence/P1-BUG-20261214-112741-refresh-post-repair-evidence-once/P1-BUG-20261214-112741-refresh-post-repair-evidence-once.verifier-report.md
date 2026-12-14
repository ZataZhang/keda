# 独立验证报告

**最新独立 verdict：尚未重审 / INCONCLUSIVE。** 之前对基线提交 `6c000b278740fc0d6e106c6c285097dcfc58a7b2` 的 RED 原文保留在 `verifier-response.txt`，指出相同大小且恢复 mtime 的内容替换使证据刷新漏跑。

## Findings 处置

- 源码将证据变化识别从 `(mtime_ns, size)` 改为相对路径与 SHA-256 内容摘要；流式读取文件，避免将大证据文件整体载入内存。
- 新增真实 `execute_repair` 用例：写入同长度新内容并还原 mtime，断言成功 push 后 publisher 调用一次。
- `negative_control.py --item 1 --fault metadata_only` 在临时 backend 副本固定摘要后运行该用例，观察到 pytest exit 1，实际发布次数 0 而期望 1。
- 修复后的 RV-1/2/3 定向及 daemon 验证结果见 `evidence.json` 和三份 `rv-*-real-daemon.txt`。三条 daemon 输出都绑定基准提交与修复源码 diff SHA-256。
- ROADMAP 中该 PRD 的链接已从 pending 更新到 archive 路径；PRD 追加了 finding 处置 Change Log，保留验证阻塞 banner 和 Human-Confirmed 空框。

## 待办

该报告不是独立 verifier 的 PASS。需由 runner 对本次最终源码、PRD 与证据树重新执行独立审查。若 verdict 仍 RED，按新的具体 finding 修复；不得把本报告或旧 daemon 结果视作最终裁决。
