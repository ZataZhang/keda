# rv-5 来源保护与非法整图更新

- 真实入口：安装最终树 wheel 后的 `kc workflow node insert`、`kc workflow apply`、`kc workflow validate`、`kc workflow run`
- Git 树：`764b6d8114cf9e44a54a3ba8e8b7ef0a479c37f9+worktree:3d8648b35942a7f772326b74093f811170d07e6e0d748137b3f43f5c520a0448`
- wheel：`/tmp/kc-744-wheels/new/kedacode-0.13.0-py3-none-any.whl`
- wheel SHA-256：`6c2b784907ae9c255af20be3cab263cafa7bd5e6d1a559ed49f5d08e94102eed`
- kc 路径：`/tmp/kc-744-new-venv/bin/kc`
- PYTHONPATH：未设置
- 复现：`python3 tasks/evidence/P1-FEAT-20261223-135746-workflow-node-insert/scripts/rv5_sources.py`

## 基线

`kc workflow create secure --from delivery` 后插入安全评审。`check.inputs.builder` 仍为 `{"node":"implement","output":"effective_agent"}`。revision `8639049ce7a215088306d9fb2ced6e59de92a21144922519366cb14f08d484ef`，文件摘要 `e04e54e6d9c59c071fd380d7bdb39eaba206115c35d143351d2a2d8cd5ea4c3a`。

## 反例：替换 previous 连线

```bash
kc workflow node insert secure --after supervisor --on repair_ci --spec lint.json --continue-on succeeded --repo . --json
```

退出 2。错误：`节点 repair_pr 的输入 builder_agent、external_id、findings、head_sha、pr_branch、repair_action、repair_scope、summary 依赖直接上一步 supervisor，插入会更换该来源。`

## 反例：绕过实现者直达检查

从已插入评审的图生成 `bypass.json`，增加可独立启动并直达 `check` 的命令节点后：

```bash
kc workflow apply --file bypass.json --expected-revision <rev> --repo . --json
```

退出 2。错误：`节点 check 的输入 builder 引用了 implement 的 effective_agent，但存在绕过该来源到达目标的路径。`

## 其他拒绝

- 能力 `delivery.check`：退出 2，`节点 private-check 引用了未知能力：delivery.check。`
- 无界环：退出 2，`循环节点 loop 必须声明正数 max_activations。`
- 缺失输出：退出 2，`节点 check 的输入 builder 引用了节点 implement 未声明的输出 missing_output。`

以上拒绝后，新进程 `validate` 仍为 valid，revision 与文件摘要不变。

## 正例：合法修复回路与本次生产者

带 `max_activations: 4` 的规格可插入 `check --passed` 回路，`validate` 退出 0。

另建本地图 `produce → consume`，`consume` 引用 `produce.stdout_tail`。插入 `inspect` 后两次运行：

- 第一次 consume 输入 token `61fb0ff3e6ea4b7983118614f7157074`
- 第二次 consume 输入 token `9f261844762d4ede840516fc45cc533d`

两次值不同，且都来自当次 produce 输出。

## 结论

不安全的插入或整图更新被拒绝，并指出受影响的输入和来源。原版本仍可使用。合法回路可保存；跨步具名引用使用本次生产者。
