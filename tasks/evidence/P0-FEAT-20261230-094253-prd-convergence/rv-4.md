# 接续时重新核对发布材料

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

分别从真实 bare 发布提交启动 kc。上游干净时新提交包含 upstream 且保留 guide.md，发生冲突时原提交和工作树不变。另两组在首次实现时打断进程，模拟托管端租约过期，再从原入口重启。修复前正文被改仍进入草稿，修复后原提交不动，保留改动供核查，总调用数 1 表示只有中断前调用。正常导航追加和对应文件继续，认领前后均记录 resuming PRD progress。

```text
z-clean exit 0 before abb5cf772eb029f09954a3407759ad1467e64b3c after 5fc4298d72da017546c862af996a3b887f7aead0 upstream True guide published total_calls 1 PRs 1 dirty
z-conflict exit 1 before 6209edcd79a29bd1afc3c3db53766857b3e069e2 after 6209edcd79a29bd1afc3c3db53766857b3e069e2 upstream False guide published total_calls 0 PRs 0 dirty
x-tamper exit 1 before 99a3c3d21ab3d79c07db95196f6dd9a3d20f12ca after 99a3c3d21ab3d79c07db95196f6dd9a3d20f12ca upstream False guide tampered total_calls 1 PRs 0 dirty M README.md
 M guide.md
x-navigation exit 0 before 99a3c3d21ab3d79c07db95196f6dd9a3d20f12ca after f0886a8e852d0b082ca07c91eae9bc3dbd5507bb upstream False guide published total_calls 2 PRs 1 dirty
```

## 执行中失去租约

两套 HOME 和 SQLite，原执行器在修改前被暂停 128 秒，第二个克隆在租期届满后认领。原执行器恢复时日志为 claim lease lost，退出 1。原提交与基线相同，本地干净，没有推送或创建草稿。接手者只推送一次且远端 head 与其一致。

```text
home []
home base 64274861319855fcace33a9fdd9009f641d48ece head 64274861319855fcace33a9fdd9009f641d48ece dirty False
second-home [('git_push', 'confirmed'), ('draft_pull_request_create', 'confirmed')]
second-home base 64274861319855fcace33a9fdd9009f641d48ece head f37b1dc18977f3a673c7e16fd03b2b561261d4a8 dirty False
```
