## 人审导航 / Human Review Navigation

| 项目 | 本地呈递物 | 打开 | 当前核对状态 |
|---|---|---|---|
| rv-1 隔离 PR 的真实评论 | [rv-1-comment.txt](rv-1-comment.txt) | `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-comment.txt` | 真实 KedaCode daemon 经受控 forge shim 生成评论；评论指向远端 B 和本轮材料。该仓库/PR 是隔离 fixture，不是真实 GitHub PR。 |
| rv-1 daemon 与远端读回 | [rv-1-real-daemon.txt](rv-1-real-daemon.txt) | `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-real-daemon.txt` | A→B；B 证据评论 1 条；B 推送后证据分支 push 1 次；daemon 退出后新 gh 进程及裸远端读回材料。 |

尚无交付 PR 或 CI 链接。本次未录制 MP4：没有可安全展示的真实 GitHub 帐户 PR，隔离评论和远端读回文本是可直接检查的呈递物。Human-Confirmed 仍由用户核对。

## 执行者核对

- RV-1 定向日志：[rv-1-repair-sha.txt](rv-1-repair-sha.txt)（5 passed）。新增对抗回归将 `old-value` 替换为同长度 `new-value` 并恢复原 mtime，仍观察到一次发布调用。负控：[rv-1-negative-control-same-metadata.txt](rv-1-negative-control-same-metadata.txt) 在临时 backend 副本把内容摘要固定后按预期变红。
- RV-2 定向日志：[rv-2-rework-once.txt](rv-2-rework-once.txt)（2 passed）；[rv-2-real-daemon.txt](rv-2-real-daemon.txt) 从 daemon 后新进程读回一次 B 评论、一次证据分支 push 和完成记录。重复外层发布负控：[rv-2-negative-control.txt](rv-2-negative-control.txt) 按预期变红。
- RV-3 定向日志：[rv-3-failure-paths.txt](rv-3-failure-paths.txt)（3 passed）；[rv-3-real-daemon.txt](rv-3-real-daemon.txt) 覆盖另一 writer 推进到 C 后不发错版证据。移除上传后 head 检查负控：[rv-3-negative-control.txt](rv-3-negative-control.txt) 按预期变红。
- 三条 daemon 结果均记录修复源代码差异 SHA-256：`7e767aa912b7468e287855684b71d72de6a6cd0a7f8515ff8bb4c6c1604d3626`，基准提交为 `6c000b278740fc0d6e106c6c285097dcfc58a7b2`。
- `just test`：206 passed、316 deselected；`uv run mkdocs build --strict` 成功。`just lint --full` 的 lint、format 与 PRD 一致性 hooks 通过；初次运行仅因测试标记对应旧提交而未通过，随后 `just test` 已更新标记。

## 独立 verifier 后续

此前独立 verifier 对提交 `6c000b278740fc0d6e106c6c285097dcfc58a7b2` 返回 RED，发现同尺寸且恢复 mtime 的证据内容替换会漏刷新。已改为比较每个证据文件的路径与 SHA-256 内容摘要，并新增可使该回归变红的临时副本控制。修复后的 targeted tests 与 rv-1 至 rv-3 daemon 场景通过；最终树仍需独立 verifier 重新裁决。原始诊断保留于 `verifier-response.txt`，不把它表示为 PASS。
