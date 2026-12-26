# rv-2 并发保存与分支选择

两个进程使用同一版本。只有一个保存成功，另一个收到冲突。连续读取只观察到完整旧文件和完整新文件。选择 passed 后保留 failed 到 fix 的连线。

真实入口为隔离仓库中安装的 kc wheel。下列摘录来自本次 CLI 回放。

```text
git_tree=6b99f6d981ec036f62aa7bfc48b027c24fc43599+worktree:ae09b8a8c4207fce75a5947cdce1cb6f4d8c7b5dcf2bd57c9fe0ef5370764a1f
wheel_sha256=931eb9e2ca5c7f5e85d7834f207d91ae844cca6223c433db3e792a253a2bbaee
SHOW_REVISION 675c6498b5b5156557e5733f4ceca86723056a04da098706fc5b889b33df16ff
ORIGINAL_CHECK_EDGES [('check', 'passed', 'verifier'), ('check', 'failed', 'fix')]
ORIGINAL_DIGEST f32b24f5992123d7466ab50dbad17dfb9e5ca6deac413b6e2065213ea6de2ec5
FIRST_EXIT 0
SECOND_EXIT 5
CONCURRENT_READS 678 ['cb3f670bade7fab4bf490dcaa88b12bbc74a26254de4be47c54960f3f8589d9c', 'f32b24f5992123d7466ab50dbad17dfb9e5ca6deac413b6e2065213ea6de2ec5']
STALE_EXIT 5
AMBIGUOUS_EXIT 2
UNBOUNDED_EXIT 2
SELECTED_INSERTED [{'source': 'check', 'on_result': 'passed', 'target': 'lint'}, {'source': 'lint', 'on_result': 'succeeded', 'target': 'verifier'}]
FRESH_CHECK_EDGES [('check', 'passed', 'lint'), ('check', 'failed', 'fix')]
VALIDATE_EXIT 0
REREAD_LINT_NAME 环境检查
RV2_OK
```

原始本地日志 SHA-256 为 `8dcbbf69e3ac398ce5808462fdaf4b0dd79b9b52422f942dec9ef6463926d51b`。
