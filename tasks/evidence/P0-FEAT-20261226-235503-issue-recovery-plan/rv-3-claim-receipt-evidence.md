# rv-3 · 预览后接管与评论回执不明

## 已完成：真实 CLI 接管后拒绝旧计划

运行：

```bash
uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv3_recovery_cli_probe.py
```

该探针用临时 HOME、独立 SQLite、真实 Git worktree 和独立 `kc recover` 进程。首次 `--dry-run` 返回 10 与 `resume_evidence`；在模拟接管方创建新提交后，真实 `--apply-plan` 对旧 plan_id 返回 5。新进程诊断为 `request_human`，明确说明旧检查结果不能沿用。另一个新 Python 进程回读同一 SQLite，执行记录数为 1、attempt 数为 0，证明没有派发。

原始逐项输出见 `rv-3-cli-takeover-evidence.txt`。负向控制为接管方提交新版本；预期若失效检查缺失，旧计划会继续进入恢复写入，实际观察为冲突且无持久化派发。

本次恢复尝试重新执行同一真实入口探针，命令退出 0。新鲜输出仍为预览 exit 10、旧计划 exit 5、fresh process `request_human`、execution 1 / attempt 0；自检命令 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 对 manifest 中三项复跑均 PASS。该负控让接管方在预览后实际提交新版本，若锁内计划复查失效，旧计划断言会失败或持久化计数非预期。

## 未完成：GitHub 评论写入后丢回执

当前真实 CLI 的 `--apply-plan` 会使用 GitHub 客户端写入远端，而隔离场景没有注入可控 forge API；环境没有提供独立 forge 服务地址/契约。现有生产适配器的 `post_comment_with_recovery` 使用持久化 operation marker、操作账本和评论只读回查，未知结果保持 `unknown` 且不重发；但本地逻辑/单测不能证明 PRD 要求的真实 CLI → forge → 新进程评论 ID 与写入计数闭环。

因此不能声称 rv-3 完成，也没有对真实 GitHub 发请求。按 PRD rv-3，可在临时 PATH 中用有状态的 `gh` 可执行替身，保留真实 kc、工作流、Git、认领、预算与持久化。按已核实的请求契约跨进程保存评论、操作标识和写入次数，未知请求直接失败，禁止回落到线上。先注入“评论已保存但响应丢失”的负控，再运行绿态：应读回同一评论 ID、写入计数为 1、重试派发为 0；另测未认证/权限拒绝。现有活跃认领单测仍仅是局部证据，文件为 `rv-3-live-claim-test.txt`。

## 当前安全批量入口回读

真实命令 `uv run kc recover --repo-id keda --all-failed --safe-only --apply-plan issue-784-batch-selection.json --json` 返回 `permission_denied` / exit 4，原始输出见 `rv-3-batch-apply-boundary.txt`。这是当前未认证安全步骤时的 fail-closed 结果；因选项文件解析、逐项锁内复查和安全接续尚未实现，不能把它记为 FR-4 完成。
