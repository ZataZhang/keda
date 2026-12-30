# rv-2 · 授权与跳转

未知名称在创建阶段被拒绝，未请求检查服务。获准检查返回 302，第二服务收到 0 个请求。版本端点没有收到检查凭据，CLI、daemon 日志和等待评论均未出现合成凭据或未选中的敏感字段。超过 64 KiB 的响应没有放行。恢复后 schema 等于 2 才继续。

## 入口与判据

在任务树执行 `uv run python tests/support/workflow_delivery/readiness_replay.py`，样例在隔离环境内调用 `kc issue create tasks/pending/sample.md --repo-id beta --no-ready --no-publish-prd --json`。真实 kc、临时 HOME 和注册表、本地 Git 双仓及两个回环 TLS 服务。GitHub API 由本地 gh 协议替身提供，运行记录由测试服务生成。执行器仅计数，未发布、部署或访问日常队列。

负控为未知检查名、跨端口跳转和超限响应。失败判据为请求第二服务、错误传递凭据、泄漏合成标记或错误放行。

[原始事件](rv-3-events.txt) · [专项测试](rv-2-tests.txt) · [文件摘要](rv-1-files.txt)

每个事件依次表示阶段、请求路径和是否携带授权头。最后的布尔值表示执行器是否已启动。三份报告来自同一次端到端回放。脚本每次重建独立 Git 提交，复跑应比较对象关系，不能要求固定 SHA。
