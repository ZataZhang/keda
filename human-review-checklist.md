# #602　少做三次检查，值得丢掉一次交付吗？

[交付 PR #607](https://github.com/ZataZhang/keda/pull/607) · [必需检查](https://github.com/ZataZhang/keda/pull/607/checks) · [验收标准](https://github.com/ZataZhang/keda/blob/263b34bb264942f2cb5f75495c905b2f61f14925/tasks/archive/P1-FEAT-20261214-132650-replay-runner-recovery.md) · [终端演示](rv-1-review.txt)

`kc eval replay` 把两个可信本地版本放在相同故障下比较。**故意缩短重试的候选少做三次检查，却提前放弃本可交付的任务。评测器明确拒绝了它。** 本次只增加评测能力，日常任务仍沿用原策略。

## 需要你确认的决定

当一个版本丢失已有交付能力时，即使某些检查变少，也将整个候选判为退化，并另列成本差异。

1. 两版都要写好 `answer.txt` 并验证。每格最多 4 次恢复、60 秒。基线为 `bb92ddf7`，故意忽略耗时的试验版本为 `7ec5c018`。模型、检查响应与 GitHub 由夹具提供，未验证线上效果。
2. 两题开始时都在同一权限断言失败，第一次耗时 0.19 秒，第二次 0.20 秒。运行器无法预知后续输入。
3. 对照下表。只有第三次仍可尝试的基线交付了延迟恢复题。暂存后还做了一次检查，接收端的实际提交与被检查的树一致。

| 逐题复核 | 基线实际结果 | 试验版本实际结果 | 必须看到的结论 |
| --- | --- | --- | --- |
| [持续失败](rv-1-review.txt#L27-L30) | 5 次失败，耗尽预算 | 2 次失败后停止 | 单列少做的 3 次检查 |
| [第三轮可恢复](rv-1-review.txt#L31-L34) | 3 次工作树检查、1 次暂存检查，已交付 | 2 次工作树检查，无交付 | 明确指出丢失交付 |
| [最后的裁决](rv-1-review.txt#L53-L55) | 可恢复时交付 | 提前结束 | 整体为 `REGRESSION` |

```text
# recovery-behavior · REGRESSION

- delayed 退化，未交付可恢复任务
```

**如何理解这个结果**　比较完成会退出 0，调用程序仍须读取结论。即使试验版本把自己的判分函数改成“有改进”，评测器也会使用独立规则。失败后交接的草稿不计入交付。

### 其他复核结果

| 行为 | 验证层级和方法 | 点击查看预期与实际结果 |
| --- | --- | --- |
| 跳过检查后声称成功 | 真实 CLI，独立核对过程事件 | [检查计数为零且被判退化](rv-1-review.txt#L76) |
| 同一提交重复、版本交换 | 独立进程和 Git 仓 | [同版两轮都是 NO_GAIN，交换后丢失交付跟随故障版本](rv-2-repeat.json) |
| 观察丢失或模块来源错误 | 临时改坏受测提交 | [两类均为 INCONCLUSIVE，退出 1，真实超时单题为 FAIL](rv-3-invalid.json) |
| 接管后的旧执行 | 真实认领与本地接收端 | [基线仍做本地检查，没有远端写入。去掉保护后捕获迟到写入并判退化](rv-4-boundary.log) |
| 终端启动 | 真实交互入口、独立 HOME 与网络审计 | [三个文件描述符都是 TTY，未记录连接或域名查询，前后摘要相同](rv-4-tty.json) |
| 对照当前主线 | 真实 GitHub 合并预览与主线各跑 8 题 | [每题的交付、状态和检查数相同。耗时漂移和失权后继续执行仍然存在](main-vs-preview.json) |
| 变更后的组合 | 在合并预览重新运行同一校准脚本 | [故意退化的试验版本仍被拒绝](integration/rv-1-calibration.log) |
| 回归 | `just test` 与相关文件单独运行 | [273 项通过](rv-2-regression.txt) · [150 项通过](rv-2-targeted.txt)。两组可能重叠 |

### 复现和证据身份

仅在可信的独立副本中用 macOS 或 Linux 运行。下面从远端取得与 PR 对应的代码和复现实验脚本。校准会创建临时版本，在证据目录写入新报告。

```bash
git clone --no-checkout https://github.com/ZataZhang/keda.git keda-607-review
cd keda-607-review
git switch --detach 263b34bb264942f2cb5f75495c905b2f61f14925
uv sync --frozen
mkdir -p tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/scripts
git show origin/iar-evidence/pr-607-263b34bb/issue-602:scripts/calibrate.py > tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/scripts/calibrate.py
uv run python tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/scripts/calibrate.py
cat tasks/evidence/P1-FEAT-20261214-132650-replay-runner-recovery/rv-1-review.txt
```

- [独立复核](P1-FEAT-20261214-132650-replay-runner-recovery.verifier-report.md) · [合并预览复核](integration/verifier-report.md) · [校准脚本](scripts/calibrate.py) · [逐格事件](rv-2-traces.zip) · [合并预览逐格事件](integration/rv-2-traces.zip) · [文件摘要](SHA256SUMS)
- 实现提交 `263b34bb264942f2cb5f75495c905b2f61f14925`，扣除验收记录的树为 `e58077a23e416cc96268d52f41564b18cc6a40c3`。第一轮在实现提交前执行，`host_head` 记录当时的父提交。通过源码摘要核对提交前后 Python 代码一致。
- 主线 `1ec20f96b657bc8aa92415a6e8a9745199584529` 与本实现的 GitHub 合并预览为 `72b390352b3f28a1fef895572fbe4b6901ced87c`，扣除验收记录的树为 `8effc46b741a679cf231f08f8f7f7b7321ec788e`。预览只用于验证，没有合并 PR。主线或实现变化后应重新核对。
- 证据分支 `iar-evidence/pr-607-263b34bb/issue-602` 独立保留。公开副本已替换本机路径和主机名，SHA-256 对应公开文件。终端记录、报告及两个压缩包中临时目录的显示值已脱敏，版本、事件和判定不变。
- 本地裸仓、Git 和 SQLite 真实运行。网络探针覆盖 Python 交互启动及指定外部工具，不提供系统级沙箱。回放不能证明真实模型费用或人工接管时间下降。
