# 基线与发布材料

基线 3214f917，2026-12-30 本地验证。变更代码与测试路径及内容的 SHA-256 为 `67c19ba9ca7641523d73db3ace901788c73c056abb6f404bc4f716314b23e518`。

```bash
uv run pytest --no-testmon -q tests/test_issue_prd_resume.py tests/test_workflow_owned_delivery.py tests/test_agent_runner_prd_activity.py
```

真实临时 Git 远端的上游变更被工作树准备入口吸收，原发布提交仍可核对。带自定义 YAML 标签的导航追加保留原工作树。终态认领失败保留结构化原因。

缺文档、篡改插件、改旧链接、越界路径均被拒绝。脏树、认领失效及冲突未覆盖现场。此项使用准备入口，未通过完整 CLI 发起跨仓任务。

模型及代码托管服务使用隔离替身。以上为实施侧记录，独立验证和人审仍待完成。
