# rv-1 安全评审和实现者身份

插入前 implement 成功后直接进入 check。插入后先由 audit 评审，批准后才进入 check。拒绝场景停在 security-review，未创建 check。通过场景中 check 和 verifier 收到的 builder 均为 implementer。三个执行器来自独立本地进程夹具，GitHub 使用隔离服务。

真实入口为隔离仓库中安装的 kc wheel。下列摘录来自本次 CLI 回放。

```text
git_tree=6b99f6d981ec036f62aa7bfc48b027c24fc43599+worktree:ae09b8a8c4207fce75a5947cdce1cb6f4d8c7b5dcf2bd57c9fe0ef5370764a1f
new_wheel_sha256=931eb9e2ca5c7f5e85d7834f207d91ae844cca6223c433db3e792a253a2bbaee
OLD_APPLY_EXIT 2
CORRECTED_APPLY_EXIT 0
INSERT_EDGES [('closeout', 'ready', 'check'), ('fix', 'success', 'check'), ('gate', 'changed', 'check'), ('implement', 'success', 'security-review'), ('repair_evidence', 'success', 'check'), ('review', 'changed', 'check'), ('security-review', 'approved', 'check')]
FAIL_RUN_ID df100386-48ef-4a8f-bc05-b5f26f65553a
FAIL_NODES ['claim', 'implement', 'security-review']
PASS_RUN_ID 6017fa71-595e-4c10-948d-ec1c0ffee0d1
PASS_NODES ['claim', 'implement', 'security-review', 'check', 'verifier', 'gate', 'review', 'publish', 'wait_for_ci', 'supervisor']
AGENT_EXECUTORS ['implementer', 'audit', 'verifier']
AGENT_ROLES ['implementation', 'security_review', 'verifier']
RV1_OK
```

原始本地日志 SHA-256 为 `9ff82e9eaeed71b9a6b56bb86fe232364ad8f5687f3f26607a22dc1b8b0b62e8`。
