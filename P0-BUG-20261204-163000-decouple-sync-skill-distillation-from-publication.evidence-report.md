## 人审导航 / Human Review Navigation

本 PRD 没有前端或用户可见界面，因而没有截图或浏览器呈递。目前待人工验收。独立复核、PR HEAD 和下游依赖记录见文末。

| 待用户确认的决策 | §9.2 原文与预期 | 呈递入口 |
|---|---|---|
| 下游 worker 上线前是否接受停止自动草稿生成 | “我接受在下游后台学习 worker 上线前，先直接移除发布前同步蒸馏的止血行为（决策一；终点确认）。” 预期：发布不再等待蒸馏，过渡期不自动产生新草稿，手写记忆和技能继续读取。 | [Canonical PRD](../../archive/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md)，运行 `just prd review tasks/archive/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md`。 |
| 是否接受强只读门槛和默认关闭晋升 | “我接受强只读生成门槛（优先 `judge`、允许 `generate(read_only_enforced=True)` + 空目录、拒绝无强只读保障者）及默认关闭 `auto_promote` 的行为（决策二；终点确认）。” 预期：无强只读候选时安全跳过；旧配置字段仍可加载。 | 同一 [Canonical PRD](../../archive/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md)，运行 `just prd review tasks/archive/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md`。 |

执行者已交叉核对本地证据及 PRD。两项 Human-Confirmed 均保持未勾选；本报告不代表用户接受。

## 实现与验证摘要

- Source identity: baseline HEAD `4ccfcba93a8186f79137dc92cdd07f2a66ebd5d2`; source diff SHA-256 `8d5ed96e16acf4f39e17cac4c8ffadc47587a47cb9c7f0ce58d0338459b3feeb`. rv-1、rv-2、rv-3 三份证据记录相同 fingerprint。
- PRD 自身与 evidence 报告不计入 source diff fingerprint；最终 runner commit/tree 仍需由 verifier 对照该 fingerprint 确认。
- 实现移除了 publication 编排中的同步蒸馏调用；强只读生成通过内容生成端口，在空临时目录执行；学习执行器从 `memory.learning_agent` 和有效回退链选择；自动晋升默认关闭，旧配置仍可读取。
- 内置禁工具 judge profile 的 `read_only_enforced` 声明已补齐；对应 TOML profile、round-trip 测试和 PR 文案执行器测试同步更新。

## RV 结果

### rv-1 — 真实 CLI 发布与旧代码负控

[rv-1-publication-clean.txt](https://github.com/ZataZhang/keda/blob/8690308ddb97855e3d580ce3eba662d017245393/rv-1-publication-clean.txt) 记录旧代码负控先运行、随后 `kc run --repo <临时仓库> --issue 73 --agent codex --direct-pr` 的实际 CLI 输出、独立 HTTPS forge 状态、worktree HEAD/tree 和全新 `git status --porcelain` 查询。

- 当前实现：exit 0，创建 1 个 Draft PR；issue worktree HEAD `939a848eeda8d40ca5aa50dad0a4d74f9bb96530`，tree `195e8c226af65c1e3c2d63b0c9834eb02b0a2935`；工作树状态为空；学习草稿为空；生成器调用 0 次。
- 实现前基线 `4ccfcba93a8186f79137dc92cdd07f2a66ebd5d2` 负控：同步调用可写生成器，实际 cwd 是 issue worktree；哨兵文件导致 worktree 脏并使发布收尾失败。该负控区分并触发预期旧行为。
- `--direct-pr` 按 CLI 契约跳过 runner 验证与 pre-PR review；本 oracle 证明真实提交、push、Draft PR 发布及干净度检查，不把 CI 或验证门禁描述为已执行。

### rv-2 — 安全生成与隔离负控

[rv-2-safe-generator.txt](https://github.com/ZataZhang/keda/blob/8690308ddb97855e3d580ce3eba662d017245393/rv-2-safe-generator.txt) 包含旧 backend 负控、真实 subprocess 的 cwd/argv 探针、git tree/status、警告日志和定向 pytest 输出：修复路径 `2 passed, 14 deselected`。

- 实现前基线 `4ccfcba93a8186f79137dc92cdd07f2a66ebd5d2` 后端先运行同一隔离 oracle：mcode-like 子进程的实际 cwd 是业务仓库，写入 `agent-write-sentinel.txt`，fresh `git status` 为 `?? agent-write-sentinel.txt`，oracle 非零退出。
- 安全 codex 子进程 cwd 位于 `tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication/scripts/.runtime-tmp/` 下，运行前目录项为空，cwd 与业务仓库不相同且不在其中；进程退出后临时目录已删除。
- 业务仓库 tree 为 `50b8400f9289ccdb15795571b648420db6ef11a9`，新进程查询的 `git status --porcelain` 为空；测试还比较了生成前后的仓库文件快照。
- 有安全回退候选时，mcode 探针不存在；仅有 mcode 时有结构化 warning，且没有子进程、草稿或仓库文件变化。
- 旧式 `generate(cwd=business_repo)` 负控记录的 cwd 就是业务仓库，并留下 `agent-write-sentinel.txt`；git 状态为 `?? agent-write-sentinel.txt`。

### rv-3 — 默认配置与旧仓库兼容

[rv-3-config-compat.txt](https://github.com/ZataZhang/keda/blob/8690308ddb97855e3d580ce3eba662d017245393/rv-3-config-compat.txt) 先记录临时配置注入 `auto_promote=true` 后的预期断言失败，再记录当前配置的同一测试通过。

- 实际 `config.toml` 加载后，配置层与领域层 `auto_promote` 均为 `False`，`learning_agent` 为 `None`。
- 旧 TOML 的 `auto_promote=true`、阈值 `2`、最低成功率 `0.75` 保留原值。
- 真实 memory loader 读取了手写长期记忆与已晋升 skill。

## 自动门禁

| 检查 | 结果 |
|---|---|
| `UV_CACHE_DIR=.uv-cache just test` | 最终复跑 exit 0，完整运行到 100%；首次运行发现 10 个陈旧测试断言，修正 publication monkeypatch、judge profile 配置与 PR-copy 预期后再跑通过。 |
| `UV_CACHE_DIR=.uv-cache uv run pytest tests/test_agent_runner_skill_distillation.py tests/test_agent_runner_memory.py tests/test_agent_invocation_golden.py tests/test_agent_runner_direct_pr_terminal.py tests/test_agent_spec_config.py tests/test_generated_content.py -q --no-testmon` | **167 passed** in 1.33 s。 |
| `UV_CACHE_DIR=.uv-cache uv run python hooks/shared/check_architecture.py` | **通过**：扫描 583 个文件，无跨层依赖违规。 |
| `UV_CACHE_DIR=.uv-cache uv run mkdocs build --strict` | **通过**，构建 10.08 s；MkDocs 输出若干既有未纳入导航的 prototypes 页面提示。 |
| `UV_CACHE_DIR=.uv-cache just lint --reuse` | **通过**：jscpd、pylint duplicate-code、架构、规范一致性与文件行数检查均通过。 |
| `UV_CACHE_DIR=.uv-cache uv run --with ruff ruff format --check ...` | **通过**：16 个生产/测试 Python 文件均已格式化。 |
| `git diff --check` | **通过**，包括最终 PRD 与三份报告。 |
| `UV_CACHE_DIR=.uv-cache .venv/bin/kc evidence check --evidence tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication` | **最终复跑通过**：3 个 RV 命令与 stdout 断言全部通过，最长单条 300 秒。 |
| PRD acceptance checker | **通过**：`uv run python /Users/zata/.cc-switch/skills/prd/scripts/check_prd_acceptance_checklist.py --repo-root <worktree> --check-provided --archive-ready tasks/pending/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md` 接受显式验证阻塞路径。 |

没有运行 `just test all`。本报告不声称独立 verifier 已 PASS。

## 执行当时的未完成项与边界

- 本 worktree、本地分支与本地 Git 历史中都没有下游 `P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md`；因此没有改写或伪造下游 §8 同步，对应 Dependency Acceptance 保持未勾选。
- 独立 verifier 未在本执行会话中运行，`verifier-report.md` 明确记录 `NOT RUN`。runner 仍需独立复核最终提交树和证据。
- 两个 Human-Confirmed 决策仍待用户终点确认。
- rv-1 使用真实本地 forge 而非 GitHub 生产服务；rv-2 使用记录 cwd/argv 并尝试写入的本地 Agent CLI 替身。这些边界均已在对应 oracle 披露。

## 结构化证据恢复记录

- Runner 失败步骤：Realistic Validation evidence check 在执行 RV 命令前因缺少 `tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication/evidence.json` 终止；观察到的错误为 “Structured evidence is required for this Issue, but `evidence.json` is missing.” 当时已有三份 RV 文本文件和脚本。`.agent-runner/` 与证据目录没有保存该次 gate 的独立日志，因此无法判定 manifest 最初为何缺失。
- 本次新增 `evidence.json`，包含 `version: 1`、`language: "zh-CN"` 和与 §7.6 三个 oracle 一一对应的三个数字 `item_number`。每条引用一个纯文件名的单项输出，并声明 `stdout_assertions`。
- RV-1、RV-2、RV-3 的本次证据均记录负控先红、修复路径后绿；三项 source diff SHA-256 均为 `8d5ed96e16acf4f39e17cac4c8ffadc47587a47cb9c7f0ce58d0338459b3feeb`。RV 脚本以实现前提交 `4ccfcba93a8186f79137dc92cdd07f2a66ebd5d2` 为负控基线。RV 脚本、复制到当前 scripts 目录的本地 forge helper 和临时数据均在当前工作树内；脚本不进入代码 diff。
- RV-2 的首次 baseline 运行停在测试夹具 API 不兼容，错误是 `_SkillDistillationRequest.__init__() missing 1 required positional argument: 'selected_agent'`，没有生成业务仓库负控；因此该次不计为红。负控脚本仅在临时测试副本中补上旧构造器所需字段后重跑，观察到旧实现真实写入哨兵并使同一 oracle 失败。
- RV-3 初次负控未红：`PYTHONPATH` 指向 HEAD 源码，但仓库 `pyproject.toml` 的 pytest `pythonpath = ["src"]` 把当前源码插到更前面，导致该次运行仍通过。该次运行已作废；修正后的控制改为在临时测试根配置副本注入 `auto_promote=true`，随后实际观察到 `assert True is False` 失败，再由当前路径通过。
- 前一次本地自检命令 `UV_CACHE_DIR=.uv-cache .venv/bin/kc evidence check --evidence tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication` 曾输出 `Result: 3/3 passed`，但 runner 后续在 RV 命令复跑时发现 rv-1 与 rv-2 的负控基线无效；该自检结果不覆盖下面记录的新失败。
- Recovery attempt 2 的 runner 阶段为 `rv_reexec`，HEAD 为 `91492ca399a6ed4db28d2c453c8b5b33ef85a5b4`。Item 1 的 `rv1_publication.py` exit 1，stderr 为 `positive=True, negative_control=False`；写入的 `rv-1-publication-clean.txt` 显示 positive exit 0，但 negative invocation 数为 0、污染文件不存在、status 为空。Item 2 的 `rv2_safe_generator.py` exit 1；其 `rv-2-safe-generator.txt` 显示 baseline pytest exit 1，但错误是 `_SkillDistillationRequest.__init__() got an unexpected keyword argument 'selected_agent'`，`new_mcode_probe` 缺失且业务仓库状态为空，随后当前实现测试本身通过。
- 两项错误的共同原因已由脚本和提交图确认：它们用 `git archive HEAD` 取负控源码；runner 提交后 HEAD 已是修复版 `91492ca`，并非旧实现。rv-2 的临时测试副本又加入了仅旧版请求对象需要的 `selected_agent`，因此它在固定源码错误后退出，未执行污染 oracle。实现前基线是 `91492ca` 的父提交 `4ccfcba93a8186f79137dc92cdd07f2a66ebd5d2`。
- 修复后两脚本都固定从该实现前提交导出 backend。rv-1 仅对旧版配置省略当时不存在的 `learning_agent` 字段；rv-2 保留旧构造器字段适配。随后 rv-1 观察到旧发布路径调用生成器一次、在 issue worktree 写入 `rv-distillation-pollution.txt` 并 exit 1，当前 `kc run` exit 0 且工作树干净；rv-2 观察到旧 oracle 写入 `agent-write-sentinel.txt` 并 pytest 非零，修复路径 pytest exit 0，安全执行器 cwd 空且位于业务仓库外。
- 上述修复后，rv-1、rv-2、rv-3 已分别直接重跑并各自输出 `rv-N PASS`。新证据的 `current_head` 均为 `91492ca399a6ed4db28d2c453c8b5b33ef85a5b4`，源码 diff SHA-256 均为 `8d5ed96e16acf4f39e17cac4c8ffadc47587a47cb9c7f0ce58d0338459b3feeb`。最后再次运行 `UV_CACHE_DIR=.uv-cache .venv/bin/kc evidence check --evidence tasks/evidence/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication`，输出 `Result: 3/3 passed`，stdout assertions 全部满足。
- PRD 已由 runner 从 `tasks/pending/` 归档到 `tasks/archive/`；本次未移动 PRD。

## 评审补记

Runner 后续以 `qoder` 独立复核提交 `205fb670656ae8b98d1a2f27c67ad5fb89bef551`，原始响应记录 `risk=green`；详见更新后的 verifier report。上文关于独立 verifier 未运行的内容保留为当时的执行记录，并非当前状态。任何后续代码提交仍需 runner 在新提交上复验。

## PR 审查核对

Independent verifier qoder: **PASS** at `205fb670656ae8b98d1a2f27c67ad5fb89bef551` (tree `e8b46c303f66739c0ce068e8ae50c4c0fa9bd4e7`). PR HEAD `69e6d6e7015102a09a0d5a791f705b2dd64d712d` (tree `2dbe1aa4b016cceae5dfdd3f0cb1dffd4cbe2904`) differs only in the evidence and verifier reports. [Compare commits](https://github.com/ZataZhang/keda/compare/205fb670656ae8b98d1a2f27c67ad5fb89bef551...69e6d6e7015102a09a0d5a791f705b2dd64d712d).

[#510 §8 Delivery Dependencies](https://github.com/ZataZhang/keda/blob/ace6fb9157c2e1056466d5c9062749f09ee56f32/tasks/pending/P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md#L560-L565) records `#508`, `hard`, and `stack`.
