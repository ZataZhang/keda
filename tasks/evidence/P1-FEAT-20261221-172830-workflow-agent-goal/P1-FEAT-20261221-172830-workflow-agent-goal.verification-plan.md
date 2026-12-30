# Goal 驱动验证计划

## 当前策略 · 硬性轮数限制

在 #703 工作树运行以下命令。每个脚本新建临时仓库与数据库，真实调用消耗配额。脱敏回读保存在本机 `checks/hard-limits/`。一轮和令牌样本必须无后继，显式 native 必须零调用，自动和省略策略都必须在同一会话两轮交付且仅有一次后继。

```bash
E=tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal
export KC_GOAL_LIVE=1
for case_name in native one tokens auto default; do
  .venv/bin/python "$E/scripts/hard_limits.py" "$case_name" || exit 1
done
for scenario in rv1_managed_live rv1_managed_cancel rv3_unknown_capability rv4_single_call_default; do
  .venv/bin/python "$E/scripts/$scenario.py" || exit 1
done
```

复查暂停或版本变更后的会话绑定，保留无法确认身份或用量时的人工核对路径。脚本和原始输出仅保存在本机，不随仓库 Markdown 自动分发。

## 历史计划 · 调整策略之前，旧版原生断言不再适用


所有场景都从隔离的临时 Git 仓库执行真实 `kc workflow apply --create`、`validate`、`run --json`，再用新进程 `run-show --json` 和只读 SQLite 查询核对持久状态。正向模型调用使用本机已授权的真实 Codex 0.179.0 与 dsh 0.2.2-rc.5，需显式 `KC_GOAL_LIVE=1` 并消耗额度；不预填运行表、不替换产品判断、不使用 TestClient。原始命令输出按 rv 项分别保存，脚本统一位于 `scripts/`。

| 项目 | 正向命令与判别点 | 负控与预期变红 |
| --- | --- | --- |
| rv-1 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv1_managed_live.py`：真实 dsh 首轮只读、第二轮同会话补周报；另以相同前缀运行 `rv1_managed_cancel.py` 证明真实取消。 | 同脚本先运行无 Goal 对照，只有一次 Agent 调用且缺周报；若续传未发生、会话更换、随机值丢失或下游重复则失败。 |
| rv-2 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv2_native_preference.py`：先以显式 managed 证明 Codex 托管可用，再以 auto 验证只选 native，托管调用数为零。 | 显式 managed 对照可成功；auto 若错选 managed，则 `driver` 与调用轨迹立即不符。 |
| rv-3 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv3_unknown_capability.py`：Kimi 仅声明续传，启动前报 `managed=unknown`，真实调用数为零。 | `KC_GOAL_LIVE=1 KC_RV3_NEGATIVE=1` 使用已验证 dsh，同一零调用断言应失败，保存 `rv-3-negative-control.txt`。 |
| rv-4 | `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv4_single_call_default.py`：无 Goal 的 dsh 只报计划，只有一次调用、没有 Goal 输出和自动追加。 | `KC_GOAL_LIVE=1 KC_RV4_NEGATIVE=1` 启用 Goal，同一单次断言应失败，保存 `rv-4-negative-control.txt`。 |
| rv-5 | `KC_GOAL_LIVE=1 KC_RV5_CORRECTION=1 KC_RV5_DELAYED=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv5_native_missing_outputs.py`：Codex 写周报，另一声明文件保持旧内容；原线程最多纠正一次，仍缺件则失败且不执行下游。 | `KC_GOAL_LIVE=1 KC_RV5_NEGATIVE=1` 只要求周报且真实补齐，同一失败断言应失败，保存 `rv-5-negative-control.txt`。 |

## 对首次独立复核意见的补验

- FR-1 与 FR-2 使用 `KC_GOAL_LIVE=1 .venv/bin/python tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/scripts/rv4_default_strategy.py`。同一 dsh 入口省略策略，核对冻结定义与原生能力拒绝。拼错为 `automatic` 时检查保存诊断和二次查询。另在临时仓库中仅改写入权限，确认显式托管在模型调用前被拒绝。
- FR-2 在 rv-2 对照节点尝试中的选择与最终输出，核对版本、依据、写权限、协议和续传模板。用 `tests/test_workflow_goal.py` 的协议回放另查原生线程请求中的实际沙箱与审批参数。用量、权限与协议证据各自标明来源。
- FR-3 在 rv-1 逐项核对脱敏调用记录。为样本 kc 进程启用 `scripts/observe/sitecustomize.py` 的只读观察，记录协议路由接收的两个预算整数。它不替换入口、进程、工具、判断或回执。比较首轮预算和冻结值，按累计用量减末轮用量回算首轮消耗，核对续传剩余额、轮数、同一期限与缺口。额外测试覆盖续传被拒或执行器入口改变后不另起会话。
- FR-4 使用 rv-1 的正反样本与取消记录。所有真实模型运行均显式开启 `KC_GOAL_LIVE=1`。每个样本只初始化无远端 Git 仓库，样本文件无需暂存或提交。

单独的旧定义首轮交付用例在仓库根目录运行。复跑会调用真实模型，结果写入本任务目录。

```bash
E=tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal
KC_GOAL_LIVE=1 .venv/bin/python "$E/scripts/legacy_first_turn.py" > "$E/rv-4-legacy-first-turn.txt"
```

## 第二次复核后的定向验证

本次基于 #703 的 53a34ed7 和未暂存修复，先核对源码摘要与旧结果。只复跑受影响的 rv-1、rv-2、rv-5、必要对照和下列四类边界。复现前保存原输出，脚本会写同名结果。所有工作流脚本均要求显式开启，真实调用消耗额度。不要用未授权的模型替代。无凭据时仅能执行后面的定向回归。

在仓库根目录设置变量，以下命令分项运行。每个负控都要核对实际状态及失败原因，退出非零本身不能作为证据。

```bash
E=tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal
S="$E/scripts"
KC_GOAL_LIVE=1 .venv/bin/python "$S/review_boundaries.py" model_args
KC_GOAL_LIVE=1 .venv/bin/python "$S/review_boundaries.py" reasoning_effort_args
KC_GOAL_LIVE=1 .venv/bin/python "$S/review_boundaries.py" human
KC_GOAL_LIVE=1 .venv/bin/python "$S/review_boundaries.py" budget
KC_GOAL_LIVE=1 .venv/bin/python "$S/review_boundaries.py" turn_only
KC_GOAL_LIVE=1 KC_RV5_NEGATIVE=1 .venv/bin/python "$S/rv5_native_missing_outputs.py"
KC_GOAL_LIVE=1 .venv/bin/python "$S/rv5_native_missing_outputs.py"
KC_GOAL_LIVE=1 KC_RV5_CORRECTION=1 .venv/bin/python "$S/rv5_native_missing_outputs.py"
KC_GOAL_LIVE=1 KC_RV5_CORRECTION=1 KC_RV5_DELAYED=1 .venv/bin/python "$S/rv5_native_missing_outputs.py"
```

- F-01 的 `budget` 场景保留节点 4 轮、90,000 tokens、90 秒，运行限制为 1 轮、30,000 tokens、60 秒。`turn_only` 只把运行上限设为 1 轮。观察器只读记录原生子进程请求及首轮提示中的预算、超时和期限。不同进程回读必须只有一轮，核对完整轮次列表、停止原因、计量、文件和后继。第 2 轮即使只有 started 也不能算作通过。
- F-02 只在隔离 TOML 为同一 Codex 预设分别覆盖模型或推理参数模板，要求错误指向变更字段、没有调用和后继。等待后漂移与准备后配置变更用进程端口回归核对，避免修改运行表。
- F-03 要求真实 dsh 在仍有预算且文件缺失时明确回复 `KC_RESULT: needs_human`。检查停在该轮、标记匹配、没有周报及后继。续传轮请求人工或失败另有定向回归。
- rv-5 普通交付负控应写出周报、下游一次并触发预期失败。默认额度若在初次完成时已耗尽，保留该次未命中纠正的失败。另用 `KC_RV5_CORRECTION=1` 提供 300,000 tokens 和 150 秒，要求实际更新旧文件，外部故障线程在变更后恢复原文。第一次延迟 50 毫秒，另用 `KC_RV5_DELAYED=1` 将恢复延迟设为 2 秒，允许助手在外部还原前读回。仍限三轮，保持同一线程、实际纠正、持续缺件、无成功后继的断言。原生纠正载荷及额度递减由协议回放核对。

### 无外部调用的定向回归

```bash
uv run --no-sync pytest -p no:cacheprovider --no-testmon -q --tb=short tests/test_workflow_goal.py tests/test_workflow_goal_recovery.py
uv run --no-sync pytest -p no:cacheprovider --no-testmon -q --tb=short tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py -k 'standalone_agent or standalone_content_agent or waiting_budget_expiry or explicit_preset or frozen_one_shot_preset or agent_result_requires_explicit'
git diff --binary HEAD -- src | shasum -a 256
shasum -a 256 -c "$E/checks/refresh-d1ae5842/source.sha256"
```

现有全仓扫描、复用检查和站点构建仅按历史记录列示。本次不重复执行。执行侧报告列明失败与复核范围，独立结论留给外部复核。
