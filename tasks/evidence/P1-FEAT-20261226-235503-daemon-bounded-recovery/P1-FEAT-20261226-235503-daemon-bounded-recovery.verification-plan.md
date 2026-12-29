# #786 守护进程安全接续验证计划

以下为早期计划。最终候选 2540ce05 三项均已独立验证通过，以同目录 evidence-report 和 rv-1 至 rv-3 为准。

发布基线为 455a7d49。检查点 09fe7d74 只记录依赖探测。三项均未执行，已有探测结果不能作为产品验收。先运行 `git merge-base --is-ancestor cded8591 HEAD` 确认包含 #788，再核对 PRD §8 与实际恢复计划接口。

## 隔离与采证

使用临时 HOME、KEDACODE_CONFIG、独立 SQLite、demo 仓库和本地 bare 远端。用 `uv run kc registry list --json` 确认只注册 demo，核实 Git 远端和数据库路径均在隔离目录。仅替换 gh 与模型进程，保留真实 Git、认领、调度及持久化。每例用独立初态，记录 `git rev-parse HEAD^{tree}`、事件序号、检查点、预算、派发次数及写入记录。先采集负例，再在最终树复验。

## 真实入口用例

1. rv-1 人工审阅。先以 observe 配置运行 `uv run kc daemon run --interval 1`，资源从忙变为可用，断言零派发。切换 safe 后用相同入口连续读取三次就绪通知。核对只有一次本地检查，无越权发布。将前后对照存入 rv-1.md 和标有「mock，未验证」的 demo.mp4，保留人工签核。
2. rv-2 独立验证。将剩余机会设为一次，以 safe 运行 `uv run kc daemon run --interval 1`，触发一次真实检查失败。重启同一隔离实例，由第二个 Git 客户端推送新提交。观察两轮，查询持久化事件和执行器调用记录，在 rv-2.md 核对失败只记一次、额度仍为零、旧签核未复用、没有新增执行。
3. rv-3 独立验证。以 `uv run kc daemon run --interval 1` 处理两个等待任务，上游按未满足、未满足、满足返回。第二轮结束由另一个客户端接管其中一项。前两轮无派发，第三轮只有未接管项继续。核对接管后零写入，固定输入回放并在 rv-3.md 比较两次停止原因和顺序。

每例结束只关闭本例临时进程。材料缺失或断言失败时记录阻塞并保留未勾选状态。

## 2026-12-28 隔离准备记录

在 09fe7d74 与 cded8591 的隔离合并候选中，以临时 HOME 和 KEDACODE_CONFIG 执行 `kc registry list --json`，仅返回 demo。demo 的 HEAD 与本地 bare 远端 main 均为 73d9889b。用产品 SqliteConsoleStore 初始化隔离 console.db，独立只读查询得到 27 张表，`PRAGMA integrity_check` 返回 ok。该候选的 DaemonConfig 仍无 recovery_mode。此次只验证场景准备，未启动守护进程，未验证派发、授权和预算。
