# #800 交付证据

先看[两项人工对照](human-review-checklist.html)，再查 [rv-1](rv-1.md)、[rv-2](rv-2.md) 和 [rv-3](rv-3.md)。

## 已提交候选版本

独立 verifier 对 `0ff867e0ff0107661993efefad9982f424d4668e` 给出 PASS。候选提交已合入主线 #872，以下 20 个代码及测试文件的摘要与前次回放一致。重新执行 [342 项专项测试](rv-2-candidate-tests.txt)、[双仓 CLI 回放](rv-3-candidate.txt) 与严格文档构建，均通过。样例标签 v2.1.0 解引用到 `38d16e37c164464d5403b489d91c7a1e300d2474`，限流等待 27.41 秒、跳转目标零请求、执行器及等待评论各一次。后续仅归档和补录证据。

## 提交前版本和复跑

- 初次运行时任务树 HEAD 为 `74386bec84d6b45da37e30c07b1ea91f69b22cbf` 加未提交改动。已核实 #810 的 60373861 是祖先。[后端与测试变更路径清单](rv-1-files.txt) 的 SHA-256 为 `4bfc7729c5e9a300ffd004ca4efc7e6f8bdcec30e5836f8c25a21d97b19a5e70`。用 `shasum -a 256 -c tasks/evidence/P1-FEAT-20261228-032712-dependency-readiness-probes/rv-1-files.txt` 核对。
- 真实入口用 `uv run python tests/support/workflow_delivery/readiness_replay.py`。真实 kc、临时 HOME 和注册表、本地 Git 双仓及两个回环 TLS 服务。GitHub API 由本地 gh 协议替身提供，运行记录由测试服务生成。执行器仅计数，未发布、部署或访问日常队列。样例配置与请求计数分别在脚本和[事件记录](rv-3-events.txt)中。双仓回放只覆盖到执行器入口，发布前回退和显式工作流恢复由专项测试覆盖。
- `uv run pytest -o addopts='' tests/test_{agent_runner_dependencies,upstream_delivery,readiness_http,cross_repository_gate,issue_dependency_update,agent_runner_orchestrate,kedacode_operator_skill}.py tests/test_workflow_cli_recovery.py::test_issue_bound_resume_keeps_authentication_and_heartbeat -q` 共 342 项通过。两条跨依赖过期反例修复前均失败，修复后均通过。
- `just test` 314 项通过，`uv run mkdocs build --strict` 通过。本次未进行真实托管发布、人工验收或返工策略 A/B 实验。

## 调用链

PRD、编辑和 Issue 标记共用 Readiness 结构及规范化表示。validate_sources 对本机绑定和图进行检查。evaluate_dependencies 与 verified_delivery_graph 经 GitHubDeliveryReader 核对合入、验收、独立标签和可信映射。固定 IP 的 TLS 读取只允许已登记的来源。队列扫描在同轮按配置与权限隔离缓存，领取、恢复和发布前重新判定，最终重新检查整组的最早有效期。受限来源始终使用匿名投影。没有前端变更。

## 历史边界

rv-1-release-tag.txt 是接管前 164 项局部测试的历史记录，不计入本次正式判定。独立复核见同目录 verifier-report，未提交的本地证据不能替代绑定候选提交的正式验收。


## 复跑稳定性

独立复核后又在新临时目录以相同代码和样例完整重跑一次，退出码 0。[第二次事件](rv-3-repeat.txt) 显示 20 秒退避后实际等待 21.14 秒，第二服务零请求，等待留言 1 条，执行器调用 1 次。两次提交 ID 不同，均只允许标签最终对象、运行记录和各自临时上游的合入提交一致时启动。两次均没有改变日常队列。

`just lint --reuse` 已通过重复代码、架构、规范一致性与文件行数检查。
