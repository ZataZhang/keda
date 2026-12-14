## 人审导航 / Human Review Navigation

| 项目 | 本地呈递物 | 打开 | 当前核对状态 |
|---|---|---|---|
| rv-1 原 PR 证据评论 | [rv-1-comment.txt](rv-1-comment.txt) | `cat tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/rv-1-comment.txt` | 未取得隔离 daemon 的真实 PR 评论；文件明确记录此阻塞，不是伪造评论。 |

尚无交付 PR 或 CI 链接。本轮没有录制 demo：没有可安全展示的真实 PR 发布场景。Human-Confirmed 项目仍由用户核对。

## 执行者核对

- RV-1 定向测试日志：[rv-1-repair-sha.txt](rv-1-repair-sha.txt)。检查 `desired_sha` 同步传给远端引用修改及发布器，并覆盖 PR head 匹配与错版预检。
- RV-2 定向测试日志：[rv-2-rework-once.txt](rv-2-rework-once.txt)。普通 running repair 不再从外层重复刷新，rebase 外层刷新仍保留。
- RV-3 定向测试日志：[rv-3-failure-paths.txt](rv-3-failure-paths.txt)。覆盖上传期间 PR 前进、评论写入失败和旧 head 返工拒绝。
- 定向回归：173 passed。`just test all` 最终树通过，lint 成功，6258 passed、3 skipped。`uv run mkdocs build --strict`：构建完成。
- 此前全量运行中两个打包模板权限用例失败；本次最终树全量复跑通过，受影响用例也已通过。`uv run mkdocs build --strict` 成功。

## 未完成的高保真验收

PRD 的 RV-1、RV-2、RV-3 都要求通过真实 `kc daemon run` 走完隔离 forge、Git、SQLite 与新进程读回。本轮在临时 backend 副本中执行了每项单元/处理器级回归负控并观察到 exit 1，再运行正向测试通过；但没有完成 daemon 场景，也没有实际 PR 评论或证据分支的读回。局部测试不能勾选对应验收项，`evidence.json` 的风险字段保留此限制。
