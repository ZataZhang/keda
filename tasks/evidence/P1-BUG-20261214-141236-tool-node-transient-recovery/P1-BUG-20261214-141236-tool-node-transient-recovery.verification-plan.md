# 验证计划

## 状态

⏸️ 验证阻塞。PRD §7.6 的三个真实入口 oracle 均要求负控和绿态；rv-1 仅完成分类子行为的红/绿，rv-1 跨重启交接仍阻塞。rv-2/rv-3 的核心行为缺口由真实隔离命令非零复现。

| Item | 必需入口 | 本轮状态 | 已有证据 | 未完成内容 |
|---|---|---|---|---|
| rv-1 | `kc daemon run`、外部 gh/Agent 边界、进程重启及新进程 SQLite 读回 | BLOCKED | `rv-1-handoff.txt`：真实隔离 `kc run --direct-pr` 创建一个 PR；旧分类负控失败；当前树记录瞬时网络故障及延期时间 | daemon 重启、同轮 handoff 续跑、A/B 对照、原 PR/提交和实现/创建/留言各一次，以及错误 head 负控 |
| rv-2 | 隔离 `kc run --workflow` 与 daemon 到期续跑 | BLOCKED | `rv-2-workflow.txt`：当前树真实 CLI 入口失败地探测了未配置 workflow | workflow retry_budget 1/0、自身激活与事务身份、提前唤醒、重复激活和上游调用计数 |
| rv-3 | 隔离 `kc run --workflow`、外部请求历史及新进程读取 | BLOCKED | `rv-3-reconcile.txt`：写超时被分类为 `outcome_unknown/reconcile`，不会按读取重放 | 匹配/冲突/持续不可读、权限拒绝、认领丢失、创建请求数与 SQLite 新进程回读 |

验证命令：`just lint --reuse`、`just lint --full`、`just test`、定向 `pytest`、`just ci-local`、`uv run mkdocs build --strict`。代码门禁通过；Realistic Validation 仍为阻塞。不得用单元测试替代 PRD 真实入口 oracle。
