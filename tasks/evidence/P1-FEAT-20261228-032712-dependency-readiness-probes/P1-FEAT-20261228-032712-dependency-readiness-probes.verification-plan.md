# #800 发布与环境就绪验证计划

## 来源与交付顺序

发布基线为 40e12600。§8 唯一硬依赖 #798 已由 PR #810 合入主线。2026-12-30 在任务树 74386bec 执行 `git merge-base --is-ancestor 60373861 HEAD` 返回 0，满足 via-main 开工条件。交付前重查主线与候选树。现有 release 单测只覆盖 FR-1 的部分路径，不能证明以下场景已通过。

## 真实入口与判定

按 §7.6 使用临时 HOME、隔离注册表、alpha 和 beta 本地 Git 远端、临时 CA 与 TLS 服务。仅外部发布及部署协议使用替身，执行器只记调用。每项重建初态，先负控后正例，独立进程核对请求、最终 Git 对象、领取及交付记录。不得访问日常队列或实际部署环境。

| 场景 | 执行与对照 | 通过依据 |
| --- | --- | --- |
| rv-1 · FR-1/2 | 运行 `kc daemon --repo-id beta`，移动 alpha 的 v2.1.0 标签，分别返回旧版、错误环境和混合副本，再恢复标签及全部副本 | 负控零领取，只有版本与可信来源同时匹配才放行。在 rv-1.md 列出期望和实际提交、放行顺序 |
| rv-2 · FR-3 | 执行 `kc issue create tasks/pending/sample.md --repo-id beta --no-ready` 和 `kc run --repo-id beta --issue 24`，先引用未批准名称，再令批准来源跳转至第二服务，最后返回获准的匹配字段 | 未批准目标和第二服务均零请求，合成凭据不外传、不进报告，合法来源可通过。rv-2.md 记录拒绝原因和计数 |
| rv-3 · FR-4 | 通过 `kc run --repo-id beta --issue 24` 在成功过期后注入限流和回退，恢复后重试，对照无附加条件任务 | 关键动作前复读，旧成功不放行，遵守退避，普通任务无额外请求。rv-3.md 记录时间与请求增量 |

## 最终树复核

- 对照 §7.2 和 `git diff --stat 60373861...HEAD` 及工作区差异，追踪声明、授权读取、判定、等待和交付路径。运行 `uv run pytest tests/test_upstream_delivery.py tests/test_agent_runner_dependencies.py -q` 核对兼容分支。
- 检查指南、导航、停用和隐私说明，运行 `just test` 与 `uv run mkdocs build --strict`。最后一次相关变更后重采三项证据，在 evidence-report 记录树摘要、脱敏配置、命令、耗时、请求数、接管次数及未覆盖范围，清理样例进程和临时资源。
- 独立 verifier 复核最终树并输出 verifier-report。仅 BLOCKER 触发返工，最多两轮，环境故障记为无结论。核对 Final Reconciliation 与 §9.1 呈递材料，执行项按证据填写，rv-1 与 rv-2 的人工确认留给负责人。
