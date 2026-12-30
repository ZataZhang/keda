# rv-1 · 版本与部署

alpha 的 v2.1.0 解引用至 40f5d20288ed0083d1ac7b0fac5f5194e0f6e689。标签移至 e6940a6dda1ddfd828221ce989840aa714f18812 后，下游没有查询部署或启动执行器。错误环境、混合副本和 v1 均保持等待。恢复 v2.1.0 后，beta 在扫描和认领前分别查询部署与命名检查，执行器启动 1 次。

## 入口与判据

在任务树执行 `uv run python tests/support/workflow_delivery/readiness_replay.py`，样例在隔离环境内调用 `kc daemon run --repo-id beta --interval 2 --no-autopilot --agent codex`。真实 kc、临时 HOME 和注册表、本地 Git 双仓及两个回环 TLS 服务。GitHub API 由本地 gh 协议替身提供，运行记录由测试服务生成。执行器仅计数，未发布、部署或访问日常队列。

负控为移动标签、返回错误环境或同一服务的混合版本。失败判据为任何负控触发执行器或正确版本未被接受。

[原始事件](rv-3-events.txt) · [专项测试](rv-2-tests.txt) · [文件摘要](rv-1-files.txt)

每个事件依次表示阶段、请求路径和是否携带授权头。最后的布尔值表示执行器是否已启动。三份报告来自同一次端到端回放。脚本每次重建独立 Git 提交，复跑应比较对象关系，不能要求固定 SHA。
