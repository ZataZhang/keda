# #704 有界返工验证计划

## 执行边界

在每次场景独立的临时 Git 仓库中，通过真实 `kc workflow apply --create`、`kc workflow validate`、`kc workflow run`、`kc workflow resume` 和 `kc workflow run-show` 验证。SQLite、工作树、定义冻结、节点调度与后继事务使用产品实现；只有外部 Agent CLI 和 GitHub CLI 由确定性本地进程夹具替代，不访问真实模型、Issue 或业务数据。

每项先从真实响应提取 run ID，再由新 CLI 进程回读执行、checkpoint、outputs 和冻结版本。计数与循环外命令写入文件、Agent 进程探针交叉核对。每项先运行负控并要求其断言变红，再运行正向场景；完整可复跑命令及输出断言见 `evidence.json`。

## 验收项与结果

| 用例 | 真实输入与操作 | 必须观察 | 结果与证据 |
| --- | --- | --- | --- |
| rv-1 | 首轮缺来源，修订后通过 | collect=1、review=2、revise=1、deliver=1，记录两轮 | 通过；`rv-1-review.txt`、`rv-1-negative-control.txt` |
| rv-2 | 首轮完整 | 直接成功，review=1、revise=0、deliver=1 | 通过；`rv-2-first-complete.txt`、`rv-2-negative-control.txt` |
| rv-3 | 两轮仍缺件，上限为二 | failed，保留 gaps，无第三轮和交付 | 通过；`rv-3-iteration-limit.txt`、`rv-3-negative-control.txt` |
| rv-4 | 分别制造复核异常、权限等待、未知结果 | 分别待核对、needs_human、待核对，均零返工 | 通过；`rv-4-failure-exits.txt`、`rv-4-negative-control.txt` |
| rv-5 | 第一轮后退出进程，更新定义，两次新进程恢复并另开运行 | 旧运行冻结版本与轮次不变，重复恢复不新增激活，新运行用新版本 | 通过；`rv-5-restart-frozen.txt`、`rv-5-negative-control.txt` |

统一复跑：

```bash
kc evidence check --evidence tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop
```

最终复跑结果：5/6 通过，rv-6 在 300 秒时超时，底层脚本随后通过全部五项检查。rv-6 包含直接 pytest、标准测试、CI 预检、复用检查和严格 MkDocs 五类门禁；负控通过真实 CLI 拒绝不可重复的 `tool.command` 组员。

第 6 项包含 `rv-6-regression.txt`、`rv-6-command.txt`、`rv-6-negative-control.txt` 和 `rv-6-repair-probes.txt`：直接 pytest 执行 226 项 Workflow/Goal/Completion/Skill 回归，随后运行标准测试、CI 预检、复用检查和严格 MkDocs；真实 CLI 探针覆盖成功结果绕检、返工成功路径和入口兼返工目标激活额度，负控拒绝不可重复组员。

## 回归与文档门禁

- `uv run pytest --no-testmon -q tests/test_workflow_bounded_loop.py tests/test_workflow_execution.py tests/test_workflow_completion.py tests/test_workflow_goal.py tests/test_workflow_goal_recovery.py tests/test_workflow_selection.py tests/test_kedacode_operator_skill.py`：195 项通过，随后打包技能文案缩短以符合 5000 token 上限。
- 恢复重构后的 focused suite：159 项通过；`just test`：88 项通过，包含本地核心名单和工作区改动测试。
- `just ci-local`：uv lock、Alembic 单 head 与 max-file-lines 预检通过。
- `just lint --reuse`：jscpd、pylint duplicate-code、架构、规范一致性和文件行数检查全部通过。
- `uv run mkdocs build --strict --site-dir <临时目录>`：通过；既有未导航 prototype 提示不变。
- 在 prd skill 目录执行 `python3 scripts/check_prd_structure.py tasks/pending/P1-FEAT-20261221-180531-workflow-bounded-loop.md`（参数使用仓库中的实际路径）：结构通过（不代表验收）。

## 最终代码树

- HEAD：`6a1bff4531dee2ed7a4f538df6170f04f050f6e2`
- RV 记录 source diff SHA-256：`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`（修复提交后的干净源码树）
- 最后一轮 RV 在修复提交后重新收集；后续仅修改 PRD 和证据报告，不改产品代码、测试或 RV 脚本。
- 独立 verifier 由 runner 在提交后的干净工作树复核，本计划不代替其结论。
