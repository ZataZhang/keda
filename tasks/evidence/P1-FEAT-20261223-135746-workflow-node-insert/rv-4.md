# rv-4 人工确认、返工与冻结运行

- 真实入口：安装最终树 wheel 后的 `kc workflow node insert`、`kc workflow run`、`kc workflow respond`、`kc workflow resume`
- Git 树：`764b6d8114cf9e44a54a3ba8e8b7ef0a479c37f9+worktree:e36278bfbd7f5ed1c066a21cc38abaefe6abfbd2ffc532a4d398663be94f131e`
- wheel：`/tmp/kc-744-wheels/new/kedacode-0.13.0-py3-none-any.whl`
- wheel SHA-256：`6c2b784907ae9c255af20be3cab263cafa7bd5e6d1a559ed49f5d08e94102eed`
- kc 路径：`/tmp/kc-744-new-venv/bin/kc`
- PYTHONPATH：未设置
- 复现：`python3 tasks/evidence/P1-FEAT-20261223-135746-workflow-node-insert/scripts/rv4_human_review.py`

## 反例：未批准不得交付

插入 `--before deliver --id approve --type human-review` 后，`kc workflow run local` 退出 5，运行状态 `waiting`。新进程 `run-show` 节点为 `produce`、`approve`，`approve` 结果为 `waiting`。`delivered.txt` 不存在。

随后只执行 `kc workflow resume --run <id>`，退出仍为 5，节点仍为 `produce`、`approve`，没有 `deliver` 激活，也没有交付产物。

## 反例：要求返工不交付

另一次同配置运行在等待后执行 `kc workflow respond <id> --decision rework --feedback "need changes"`，退出 0。新进程读取到 `approve.result=rework`，`outputs.decision=rework`，`outputs.feedback=need changes`。节点只有 `produce`、`approve`，没有 `deliver`，也没有交付产物。未配置返工路径时，该决定没有被解释成批准。

## 正例：批准后交付，旧运行走原图

编辑前先 `kc workflow run local --detach`，得到旧运行 `369df922-c611-4c65-84e8-e704fda1bcfd`，冻结 revision `9128c8c7c4f29817ee5c28e429b8a700a85e0aa71db6df5c546f63ede1dd7a6b`，冻结节点为 `produce`、`deliver`。

插入后新图 revision 为 `868899f83bccb82ae24691da60c3fc17fe355d6224dec187ef69d400b5e93d4b`。新运行 `1893d42f-5160-4b93-880a-0641fc87f718` 退出 5，等待时节点为 `produce`、`approve`。`respond --decision approved` 后退出 0，新进程 `run-show` 节点顺序为 `produce`、`approve`、`deliver`，交付 token `1accb00c83a547fabaf20841e02703a9` 与本次 produce 输出一致。

接续旧运行后退出 0。新进程 `run-show` 节点为 `produce`、`deliver`，冻结节点不含 `approve`，revision 仍为 `9128c8c7c4f29817ee5c28e429b8a700a85e0aa71db6df5c546f63ede1dd7a6b`。旧运行交付 token `3c2d2be664294d5f95ae14ba8065be6c`。

## 结论

新运行在确认处等待，批准后才交付，要求返工不交付。旧运行继续原路线，冻结图不含新节点。
