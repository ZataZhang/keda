# rv-5 来源校验和重新激活

隔离 wheel CLI 回放拒绝非法来源或无界循环时文件摘要不变。两次独立运行分别消费自己的生产者输出。专项 pytest 另覆盖同一运行内已保存输入的空值与缺字段解析；同一运行内第二次激活的独立验证见下节。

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

## 同一运行的第二次激活

在 macOS 从 cc73f636d524395542eb24da1f7929c25058282c 构建 wheel 并安装到独立环境，SHA-256 为 `bb85850f7aac9c1a2776a8dadce4e56300fe58fadbbdab37b56a27dc66ce2a33`。每组用独立仓库，执行 workflow apply --create，再执行 workflow node insert repeat --after produce --on succeeded --spec inspect-node.json --continue-on succeeded。通过 workflow run repeat 启动，每次从新 CLI 进程执行 workflow run-show 回读。

图从 start 进入 produce，经 inspect 到 consume，再返回 produce。循环节点激活上限均为 3。以下为故意停止循环及制造错误的反例，三个运行的最终状态均为 failed。

- `3f3b8b8a-2fdd-45a2-bdc3-7215a79a223e` 两轮读取的 operation_id 分别是 9de7342e-c7e8-4449-97e1-a89dbf4fa76c:produce 与 28636233-9223-43a1-b78f-bb447cfa1ade:produce，均等于当轮生产者输出。第二轮消费脚本记录后故意退出 1 以停止循环。
- `f6bb3b24-2230-49ca-84db-50b88a3f0259` 第一轮消费 exit_code 为 0。第二轮执行器先写操作回执再退出 1，回执查询确认 committed，输出未包含 exit_code。插入节点执行后提示缺少 exit_code，未创建第二次消费。
- `edf31d34-fc34-4886-a8b0-73dd914f7fdc` 第一轮消费 exit_code 为 0。第二轮命令超时，exit_code 显式为 null。失败边的第二次消费收到 null，标量占位符拒绝该值，没有回退到 0。
