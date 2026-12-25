# rv-2 并发保存与分支选择

- 真实入口：安装最终树 wheel 后的 `kc workflow show`、`kc workflow node insert`、`kc workflow validate`
- Git 树：`764b6d8114cf9e44a54a3ba8e8b7ef0a479c37f9+worktree:9a9d07106f1f6e6dd67ae88fb5937978093a7d0e1213dc8e547d9b56c7bab2af`
- wheel：`/tmp/kc-744-wheels/new/kedacode-0.13.0-py3-none-any.whl`
- wheel SHA-256：`6c2b784907ae9c255af20be3cab263cafa7bd5e6d1a559ed49f5d08e94102eed`
- kc 路径：`/tmp/kc-744-new-venv/bin/kc`
- PYTHONPATH：未设置
- 复现：`python3 tasks/evidence/P1-FEAT-20261223-135746-workflow-node-insert/scripts/rv2_concurrency.py`

## 并发：同一版本只能保存一次

从 `kc workflow show secure --json` 读到 revision `b35731caff22d2bb34010dda4e6f9744312d3a2ba8814df223e94edeed232ad6`。两个独立进程同时执行：

```bash
kc workflow node insert secure --after claim --id first --command "git --version" --expected-revision <rev> --repo . --json
kc workflow node insert secure --after claim --id second --command "git --version" --expected-revision <rev> --repo . --json
```

结果：`first` 退出 5，`second` 退出 0。冲突信封：

```json
{
  "error": "conflict",
  "message": "工作流 secure 版本已变化：期望 b35731caff22d2bb34010dda4e6f9744312d3a2ba8814df223e94edeed232ad6，当前为 0b8a31a146204a8bff688f3371ca25ed2c17969df4151d506ac122385c1a1a83。",
  "suggestion": "kc workflow show secure --repo <isolated-repo>",
  "retryable": true,
  "exit_code": 5
}
```

新进程 `show` 只看到胜者节点 `second`，没有 `first`。

## 反例：保存成功后再次提交原版本

即使 `claim` 出边仍可匹配，用原 revision 再插入 `stale` 仍退出 5，定义中没有 `stale`。

## 反例：省略分支选择

`kc workflow node insert secure --after check --id lint --command "git --version"` 退出 2。错误列出候选：

`check --passed--> verifier；check --failed--> fix`

定义文件摘要保持 `8038a355abd642226db133714b9fee61fb7fd9235d37a6c80cbfb15d0eb039f3`。

补上 `--on passed` 后，快捷命令节点仍退出 2：`循环节点 lint 必须声明正数 max_activations。` 文件仍未改动。

## 正例：只改 passed 分支

使用带 `max_activations: 4` 的 `lint.json`：

```bash
kc workflow node insert secure --after check --on passed --spec lint.json --continue-on succeeded --repo . --json
```

替换边为 `check --passed--> verifier`，新边为 `check --passed--> lint` 与 `lint --succeeded--> verifier`。新进程读取的 check 出边为 `passed -> lint`、`failed -> fix`。`validate` 退出 0。

同一规格在另一个独立图 `other` 上再插入一次。随后改写规格文件中的显示名，已保存图中的 `lint` 仍为 `环境检查`。

## 结论

两个终端只有一次写入成功，冲突方看到重读提示。分支不明确时列出候选，文件保持原样。明确选择后只改变 passed 路径，failed 分支保持原样。
