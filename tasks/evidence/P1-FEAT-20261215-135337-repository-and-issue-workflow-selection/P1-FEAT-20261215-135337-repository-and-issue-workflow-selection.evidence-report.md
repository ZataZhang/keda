## 人审导航 / Human Review Navigation

### 真实入口视觉证据（frontend-public）

通过 `just run` 启动 backend 与 frontend-public，在浏览器打开 `/app/backlog/`，使用本机 operator 登录后点击「一句话建 Issue」。没有提交表单，也没有创建 GitHub Issue。截图来自实际运行页面，验证层级为 **real app entry · UI rendering only**；它们不证明后端写入、权限或调度行为。

默认“跟随仓库默认（原流程）”状态：

![真实 Backlog 创建 Issue 弹窗：默认跟随仓库流程（real app entry · UI rendering only）](rv-1-create-issue-workflow.png)

本地图片：`open "tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-create-issue-workflow.png"`

显式 `delivery` 选择状态：

![真实 Backlog 创建 Issue 弹窗：显式选择 delivery（real app entry · UI rendering only）](rv-1-create-issue-workflow-selected.png)

本地图片：`open "tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-create-issue-workflow-selected.png"`

## 单仓 GitHub 沙盒实测

[Issue #620](https://github.com/ZataZhang/keda/issues/620) · [PR #622](https://github.com/ZataZhang/keda/pull/622)

隔离本地状态与队列后，使用维护者身份执行下列用例。截图和运行日志留在本地。测试工单已关闭，临时队列与工作流标签已删除。

| 沙盒工单 | 操作与结果 |
|---|---|
| #33 | 默认预览为 fast-fix / issue_label，手动指定 secure 后预览和 SQLite 回读均为 manual，原标签未改。 |
| #34、#35 | 正文建议未改变 standard / repository_default。等待期间更改默认值并移除旧定义，重启后新任务选择 secure，旧运行 92f2b380-e3ae-4950-9749-b754c0eff3df 保留摘要前缀 47fbc18c638e 并成功响应。 |
| #36、#37 | 同批缺失默认定义的 #36 报错且保持就绪，#37 仍按 fast-fix / issue_label 进入等待并成功响应。 |

以上结果未覆盖低权限身份、真实 Console 写入回读、两个仓库混排及并发竞争。各项 RV 仍待完整复验。
