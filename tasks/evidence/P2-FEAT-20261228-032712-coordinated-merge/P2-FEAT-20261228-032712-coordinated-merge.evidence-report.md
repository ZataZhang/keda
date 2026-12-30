## 人审导航 / Human Review Navigation

本次有只读预览的开发烟测，尚无完整产品验收演示。下列结果不构成 rv-1、rv-2 或 rv-3 通过。

## 只读预览开发烟测

从当前工作树运行 `PYTHONPATH=src uv run python tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/scripts/preview-smoke.py`。隔离场景使用三个真实本地 bare Git 远端和按状态响应的 `gh` 协议替身，真实 CLI 独立进程读取仓库注册、GitHub 响应及本地控制账本。替身拒绝未知或非 GET 请求；用 Git 的独立读取比较每次预览前后的远端 refs。

观察：beta 的写角色撤销与恢复改变对应阻塞；更新 gamma 的真实 topic ref 后，预览读取到新 head 且观察摘要改变。四次预览均没有修改远端 refs；共 101 次只读 `gh` 请求（99 次身份、权限及业务 GET，2 次额度探测）。环境中设置了不同的 `GH_HOST`，替身核实所有请求仍显式指定 github.com；只读权限的评论作者追加的分支信息没有覆盖可信评论。gamma 声明跨仓依赖时预览将其标记为未核实；本地 `reference-transaction` hook 在独立提交的负控中触发、在预览中没有触发。最后移除 alpha 的显式身份并将 remote 指向非 GitHub 地址，预览拒绝推测且未向任一该成员仓库发送请求。本地原始输出在 `preview-smoke.txt`。

另以只读客户端查询真实 GitHub 的公开 PR #877，在设置不同 `GH_HOST` 时确认返回 `ZataZhang/keda` 的已合并 PR，仓库和 PR 目标节点一致。此检查仅核实只读 API 字段及目标主机，不验证 GitHub 合并行为。隔离烟测不证明令牌的有效合并权限，也不执行批准、互斥、远端合并、取消或恢复。

待补：跨仓依赖与正式来源、令牌有效权限、完整审查和保护规则、本地验证及禁改扫描；跨机器成员预留、旧客户端互斥、批准、按序执行、未知回包对账、状态与取消。当前入口始终明确报不可执行；普通单仓队列复用提取后的同仓 Stack 合入判断，其余流程不变。

LOG-002 · PASS（专项，非 Issue 验收）：`tests/test_github_api_budget.py` 用模拟仓库、用户、分支、提交和未知路径发起真实客户端调用，再由新进程读取本机共享账本，断言模拟身份不落盘且固定分类与计数保留。`tests/test_coordinated_merge_preview.py` 还核对依赖与接管读取失败的共享日志；额度探针测试覆盖 403 含零余额时仍暂停共享预算，同时不回显模拟私有正文。

互斥边界：独立复核在临时数据库中复现两个独立恢复账本各自成功领取同一操作，同一个共享文件内才有本机 CAS 互斥；模拟另一机器读取时既有恢复存储会把在途记录转成未知。现有队列、认领与恢复记录均不能据此保证跨机器成员 fence，也不能排除旧客户端。需先实现可恢复的共享协调权和所有写入口的受控保留，再验证旧客户端及未知控制权下的拒绝行为。

当前增量验证（仅覆盖已实现部分）：`PYTHONPATH=src just test` 通过 200 项；预览、额度账本、依赖、人工接管、单仓合并、恢复账本和随包 skill 的专项 pytest 通过 337 项；`PYTHONPATH=src just lint --reuse` 与 `PYTHONPATH=src uv run mkdocs build --strict` 通过。随后为满足单文件行数上限，将用量分类规则整体移入已有的 GitHub 辅助模块；该调整后的 `just test` 通过 90 项，受影响专项通过 142 项，并重新执行只读烟测。PRD structure checker 通过结构检查，不代表验收通过。

## Dependency Gate

只读核对 GitHub PR 元数据：PR #877 已合入 `main`，merge commit `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`；PR #869 已合入 `main`，merge提交 `87d6dce349bdc6bbc106bb810efdc2fb42a6e005`。历史合并提交 `f6a2e37aa9032969b2ada170ec7cfa408aded79d` 的第二父提交是 `87d6dce349bdc6bbc106bb810efdc2fb42a6e005`，第一父提交为 #802 PRD 发布提交 `114ab81457e88b05bef931fe641f81ef87a8803d`。

可复核命令：

```sh
gh pr view 877 --repo ZataZhang/keda --json number,title,state,mergedAt,baseRefName,mergeCommit,url
gh pr view 869 --repo ZataZhang/keda --json number,title,state,mergedAt,baseRefName,mergeCommit,url
git show -s --format='%H%n%P%n%s' f6a2e37a
```

此依赖证据只证明依赖顺序门槛，不证明协调合并功能。rv-1、rv-2、rv-3 和独立复核均未完成。

### 恢复基线

两项依赖合入后，从更新后的 `main`（`87d6dce3`）新建任务分支 `feat/coordinated-merge-802`，以其为第一父提交，在 `53e71672` 纳入认领材料。原 kc 工作树快进到该基线。可用 `git show -s --format=%P 53e71672`、`git diff --stat 87d6dce3 53e71672` 核对。只有已发布的需求文档，未在旧接口上开展功能实现。

唯一协调权是 §7.1 的实施内容。应从只读 CLI 和预检负例开始，执行前验证持久化争用与各写入口互斥，无法证明时拒绝写入。真实入口验证使用隔离仓库，不操作业务 PR。所有验收项仍须逐项验证。
