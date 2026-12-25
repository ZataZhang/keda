# Issue #708 真实入口证据报告

在相同的六次恢复预算下，旧版执行七次仍缺交付物。修复版第二次执行完成导出，真实子进程读回两行，在线投递仍未验证。四组共 19 个受控场景通过断言。执行器及 GitHub 为本地替身，结果不能用于估计真实模型的成功率。

| 入口 | 核对重点 |
|---|---|
| [rv-1](rv-1.md) | 首次纠偏、导出结果和外部契约 |
| [rv-2](rv-2.md) | 删除、后置、授权版本、仅说明、全勾选、缺日志、真实实现与验证阻塞 |
| [rv-3](rv-3.md) | 预算、第三轮成功、停滞、人工接管和恢复 |
| [rv-4](rv-4.md) | 历史、摘要、脱敏与未知基线 |

## Console 真实入口

真实 kc Console 使用隔离运行的 SQLite 历史。通过 Dashboard 点击 demo#1 打开详情，滚至「需要关注」。列表通过「显示内容」隐藏执行机器列，使用 2048 像素宽视口。未注入页面状态。重开 Console 截图时模拟远端已停止，在线刷新不可用，展示的是持久化结果。

![任务列表在截断前显示账号缺口](rv-4-list.png)

![详情显示授权缺口、证据、责任人、最近提交错误和脱敏标记](rv-4-detail.png)

Issue 替身记录了交接与历史。模拟 Draft PR 反向链接的写入未确认，Runner 未重发。该观察不证明外部发布成功。

## 复验

环境为 kc 0.13.0、Python 3.13.13、Git 2.54.0。命令与负控见同目录 verification-plan，原始证据和散列见本地 evidence.json 与 tree-binding.json。逐轮导出已去除私有路径、主机和模拟凭据。候选树由 HEAD 树和此次全部变更按 Git 对象格式只读计算，提交后由 Runner 对照实际树。

- 在仓库根执行 `uv run pytest --no-testmon -q tests/test_agent_recovery_diagnosis.py tests/test_agent_runner_closeout.py tests/test_agent_runner_prd_delivery.py tests/test_agent_runner_check_progress.py tests/test_agent_runner_recovery.py tests/test_agent_runner_resume_flow.py tests/test_agent_runner_stall_recovery.py tests/test_agent_runner_run_once.py`，161 项通过。
- 仓库检查使用 `just lint --repo`，含全文件检查、复用检查、`just test` 与严格文档构建。原始输出见本地 checks-lintfinal.txt。

## 本轮对账

- RECOVERY-001 / RETRY-001 · 受控入口核对恢复次数、停滞与第三轮成功，详见 rv-3。
- RECOVERY-005 · 追加轮的最近错误与上次判断分别展示，详见 rv-4。
- 交付门禁 · checked 有完整日志，closeout 缺日志。二者均保留十条已勾选文字和人工空框，但只有 README，核实未通过，回到实现轮并保留 WIP。doc 从未完成的文档责任开始，交付 README 后成功归档。详见 rv-2、rv-3。
- 效果记录 · #708 | Codex | 手动选条 | 已知的正常归档与收尾绕过可复现 | 无对照 | kc 隔离回放 | 未计量。
- 提交前仅有候选树绑定。下表为本轮本地证据指纹，正式发布、提交树复验与独立签核由 Runner 完成。

| 证据 | SHA-256 |
|---|---|
| `evidence.json` | `b5efd4009fc46e571281d8ac28364a5e207499ef354bb8ff7671ef6c658b0d09` |
| `rv-1-old.txt` | `020f0a0211c48a05feef1dc6be6e0016aff2eb80955dc21c0d95953bbe71d309` |
| `rv-1-export.txt` | `44dc1ef03b567b5e6b4a7d5f1e5fcb11db26e7b32784ec7281ad361b4b768f6e` |
| `rv-1-contract.txt` | `e6241be1baeb2be82f0e9c202715aae6d91b4a3aafb548bb394db24acf32155c` |
| `rv-2-delete.txt` | `fd62682a05a5d7ccf2a00e0ac79153a69d31fd2e2e390ddea0bb0232b31841df` |
| `rv-2-defer.txt` | `8f9a36abaf841a7d9458a9bee964bec081ee1921e6817cb7c58eef0d2e25c71b` |
| `rv-2-legal.txt` | `d3975a71c5d4561c1d2572c9b259511c732f71728ea1b71b1213391ded193bf2` |
| `rv-2-approved.txt` | `ed0ffb1d0fe13a15685db71f104d3d400b224ab12716e82783bcac786835289c` |
| `rv-2-empty.txt` | `6ba3d63cbfbc3570de0bb72aa34735ed2ca1c6bc33860dd4c132ad5962a5fe99` |
| `rv-2-notes.txt` | `defc822deb05ae3daf6672ba52fb29f9a73dc16bdda4168785ade6bfbea9ea7b` |
| `rv-2-checked.txt` | `bee425f4ccd374b0db390cc619d0bb44d4ebd11f80426a2563b478a5b8713464` |
| `rv-2-closeout.txt` | `d361cded5cf20cd1ed2b04829b9fbf893e6c21e92a1b33172c9798a789f9d7f3` |
| `rv-2-blocked.txt` | `f1a00f4e45a5d4a735770cb1c45d913bab45e1b6fb0484ec39105407e80f2ca9` |
| `rv-3-doc.txt` | `8765a8d1376b478718cea81cccbf0c0cb3425da56924dcc0a5605ad118e17b46` |
| `rv-3-investigate.txt` | `c266209cdb673167ff9dc466a05105910d2d72f01a2f321882f06422e29674c4` |
| `rv-3-stall.txt` | `753cad4b2540ca7ce85eb75d0909a8aec92d6c8f9e87f7cd4297898f9eea759d` |
| `rv-3-takeover.txt` | `71f1870784d346bbfbe07794dc024abd194935be20bc6071e9ab9e329b5ce1be` |
| `rv-3-resume.txt` | `962b46b021bea2bcf550205dda9fbe89134d43950a9349fae3c3121c379c1a07` |
| `rv-4-handoff.txt` | `3697849b130fce42ebaea1b33af49dd92c6330d1ac32998ec0fd1bf82d94342b` |
| `rv-4-unknown.txt` | `f5891386de1492f9bf4bc6272e94d936e1692aa3c6ea39deec156a890ddb239e` |
| `rv-4-list.png` | `85ec68ab637ad4720dc1f4e5ac38d83858d0e0b9fcedcb79682e8c641e51d846` |
| `rv-4-detail.png` | `0b9889fd98ae2734605ec6296b34fe470063fd34af05b12f6c8b293c8de3eb46` |
