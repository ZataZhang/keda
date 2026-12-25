# rv-3 本地命令参数与失败分流

- 真实入口：安装最终树 wheel 后的 `kc workflow node insert` 与 `kc workflow run`
- Git 树：`764b6d8114cf9e44a54a3ba8e8b7ef0a479c37f9+worktree:332a95d092c13486bd9819c965e98059edd2961616caea63af52a3218a909fc4`
- wheel：`/tmp/kc-744-wheels/new/kedacode-0.13.0-py3-none-any.whl`
- wheel SHA-256：`6c2b784907ae9c255af20be3cab263cafa7bd5e6d1a559ed49f5d08e94102eed`
- kc 路径：`/tmp/kc-744-new-venv/bin/kc`
- PYTHONPATH：未设置
- 复现：`python3 tasks/evidence/P1-FEAT-20261223-135746-workflow-node-insert/scripts/rv3_command.py`

## 反例：命令退出 1

插入 `python check.py "two words"` 时退出 0，仓库中尚无 `check-invocations.jsonl`，说明保存没有执行命令。

随后 `kc workflow run local --repo . --json` 退出 1。新进程 `run-show` 只看到 `produce=succeeded`、`inspect=failed`，没有 `deliver` 激活。`delivered.txt` 不存在。检查脚本记录：

```json
[{"argv": ["two words"], "cwd": "<isolated-repo>"}]
```

## 正例：命令成功

插入后的连线：

- replaced: `produce --succeeded--> deliver`
- inserted: `produce --succeeded--> inspect`、`inspect --succeeded--> deliver`

`kc workflow run local` 退出 0。新进程 `run-show` 节点顺序为 `produce`、`inspect`、`deliver`。检查脚本只收到一次参数 `two words`，工作目录是仓库根。`produce-token.txt` 与 `delivered.txt` 同为本次运行生成的 token。

补测：

- `--command 'python check.py "a;b"'` 保存成功，运行后 argv 为 `["a;b"]`
- `--command 'python "dir with space/check.py" "two words"'` 保存成功
- 无效引号 `--command 'python check.py "two words'` 退出 2，错误信封 `usage_error` / `命令引号无效：No closing quotation`，定义文件摘要不变

## 结论

保存时没有执行命令。运行时带空格参数原样传递一次。命令成功才进入 deliver，失败不触发后续步骤。
