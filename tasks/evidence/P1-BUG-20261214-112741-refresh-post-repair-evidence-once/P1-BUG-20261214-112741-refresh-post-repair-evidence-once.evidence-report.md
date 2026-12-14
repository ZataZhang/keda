## 人审导航 / Human Review Navigation

| 项目 | 本地呈递物 | 打开 | 当前核对状态 |
|---|---|---|---|
| rv-1 隔离 PR 的真实评论 | [rv-1-comment.txt](rv-1-comment.txt) | `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-comment.txt` | 真实 KedaCode daemon 经受控 forge shim 生成评论；评论指向远端 B 和本轮材料。该仓库/PR 是隔离 fixture，不是真实 GitHub PR。 |
| rv-1 daemon 与远端读回 | [rv-1-real-daemon.txt](rv-1-real-daemon.txt) | `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-real-daemon.txt` | A→B；B 证据评论 1 条；B 推送后证据分支 push 1 次；daemon 退出后新 gh 进程及裸远端读回材料。 |

尚无交付 PR 或 CI 链接。本次未录制 MP4：没有可安全展示的真实 GitHub 帐户 PR，隔离评论和远端读回文本是可直接检查的呈递物。Human-Confirmed 仍由用户核对。

## 执行者核对

- RV-1 定向日志：[rv-1-repair-sha.txt](rv-1-repair-sha.txt)（7 passed）。新增对抗回归将 `old-value` 替换为同长度 `new-value` 并恢复原 mtime，仍观察到一次发布调用。负控：[rv-1-negative-control-same-metadata.txt](rv-1-negative-control-same-metadata.txt) 在临时 backend 副本把内容摘要固定后按预期变红。
- RV-2 定向日志：[rv-2-rework-once.txt](rv-2-rework-once.txt)（2 passed）；[rv-2-real-daemon.txt](rv-2-real-daemon.txt) 从 daemon 后新进程读回一次 B 评论、一次证据分支 push 和完成记录。重复外层发布负控：[rv-2-negative-control.txt](rv-2-negative-control.txt) 按预期变红。
- RV-3 定向日志：[rv-3-failure-paths.txt](rv-3-failure-paths.txt)（3 passed）；[rv-3-real-daemon.txt](rv-3-real-daemon.txt) 覆盖另一 writer 推进到 C 后不发错版证据。移除上传后 head 检查负控：[rv-3-negative-control.txt](rv-3-negative-control.txt) 按预期变红。
- RV-3 拒收及成功对照见 [rv-3-upload.txt](rv-3-upload.txt)，复跑脚本见 [rv3-upload.py](scripts/rv3-upload.py)。在两套独立仓库上运行真实 daemon，仅拒收组的裸远端 update hook 拒绝 refs/heads/kc-evidence/issue-73。用 Git Trace2 按同一进程的 start 和 exit 事件读取退出码。

| 新进程读回 | 拒收 | 正常对照 |
|---|---|---|
| 远端修复 B，父提交均为各自的 A | caabe13c33ec0197c82316c8c25ac15bf514ef98 | 101b3ca5232f36461da9227c45de911cc36004ce |
| 证据推送次数、退出码、远端证据引用 | 1、1、不存在 | 1、0、存在 |
| 证据评论、绑定 B 的完成评论 | 0、1 | 1、1 |
| daemon 发布告警 | 只读对账后结果未知，未重发 | 无 |

两组 Issue 标签均为 agent/automated-review-passed 和 human/awaiting-review，PR 保持开放、未合并、无标签，审查正文未改，受控 gh 返回零项检查。拒收没有额外批准。rv-3 竞态组另核实 C 的父提交是 B，告警同时包含 B 与 C。rv-2 在完成后又观察一轮空闲队列，执行器总计运行一次。

## 最终实现与独立复核

基准 d3ef29b56c7aa8ddabcf6982acbbb998fd626d8f，三份 daemon 记录和拒收对照的实现差异 SHA-256 均为 de362e14d2d5515a2f89147ce3a3853e46fd9abdaa982cf95677b9373b03d9e7。复算命令如下。

    git diff --binary d3ef29b56c7aa8ddabcf6982acbbb998fd626d8f -- src/backend/core/use_cases/pr_supervisor_repair.py src/backend/core/use_cases/pr_supervision_nodes.py tests/test_pr_supervisor_repair.py | shasum -a 256

176 项定向测试通过，覆盖同分支同 HEAD 替代 PR、仅删除后仍有旧材料、等长改写并恢复时间戳。五组变异负控均按预期失败。严格文档构建通过。独立复核为 INCONCLUSIVE，待 runner 提交后复跑并发布证据。
