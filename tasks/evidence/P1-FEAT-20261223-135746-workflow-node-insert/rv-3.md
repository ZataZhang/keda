# rv-3 命令参数与失败分流

命令失败时只运行到 inspect，未交付。成功路径的产出和交付标记相同。带空格和分号的参数均作为单个参数传递。运行环境为 macOS，Windows 尚待核对。

真实入口为隔离仓库中安装的 kc wheel。下列摘录来自本次 CLI 回放。

```text
git_tree=6b99f6d981ec036f62aa7bfc48b027c24fc43599+worktree:ae09b8a8c4207fce75a5947cdce1cb6f4d8c7b5dcf2bd57c9fe0ef5370764a1f
wheel_sha256=931eb9e2ca5c7f5e85d7834f207d91ae844cca6223c433db3e792a253a2bbaee
NEGATIVE_RUN_EXIT 1
NEGATIVE_NODES {"inspect": "failed", "produce": "succeeded"}
NODE_ORDER ['produce', 'inspect', 'deliver']
INVOCATIONS [{"argv": ["two words"], "cwd": "<isolated-repo>"}]
BAD_QUOTES_EXIT 2
EXTRA_RUN_EXIT 0
ALL_INVOCATIONS [{"argv": ["two words"], "cwd": "<isolated-repo>"}, {"argv": ["two words"], "cwd": "<isolated-repo>"}, {"argv": ["a;b"], "cwd": "<isolated-repo>"}, {"argv": ["two words"], "cwd": "<isolated-repo>"}]
RV3_OK
```

原始本地日志 SHA-256 为 `3993102bd5fbc8a9ab2d211508e432c7e82787d15b5c18b5258762f8c7a6a469`。
