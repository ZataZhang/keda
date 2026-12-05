## 人审导航 / Human Review Navigation

从 [Loop 记忆静态目标草图](../../../docs/prototypes/kc-loop-memory/assets/target.svg) 查看目标交互，再对照以下真实入口证据。可在本机打开 [review bundle](./review.html) 并查看对应的原始输出。

### rv-2：Dashboard 定时任务 → 记忆 Sheet

验证层级：**真实生产页面与 API；GitHub/Agent 边界使用本地 fixture**。浏览器实际从 FastAPI 提供的生产静态构建打开 Dashboard，点击定时任务入口与记忆 Sheet；API 响应来自 Console 路由和持久 SQLite。

![rv-2 真实 Dashboard 至记忆 Sheet（R2；外部 GitHub/Agent 为 fixture）](rv-2-loop-memory.png)

原始 CLI/SQLite 结果：[rv-2-loop.txt](rv-2-loop.txt)。浏览器网络与 Sheet 结果：[rv-2-console-browser.txt](rv-2-console-browser.txt)。

### rv-3：编辑冲突与保留草稿

验证层级：**真实生产 Dashboard、Sheet、Dialog、Console API、SQLite；GitHub/Agent 使用本机 fixture**。CLI 先推进 revision，再从实际编辑 Dialog 提交旧版本；API 返回 409，未覆盖新版本且草稿保留。

![rv-3 真实编辑 Dialog 的 409 冲突与草稿保留（R3；外部服务为 fixture）](rv-3-memory-conflict.png)

原始更正、停用、逻辑删除、tombstone、防重放和 scope 隔离结果：[rv-3-memory-management.txt](rv-3-memory-management.txt)。它记录的是模块拆分前的生产 UI 操作。最终代码树上的红控结果见 [rv-3-baseline.txt](rv-3-baseline.txt)；拆分后的 [rv-3-storage-regression.txt](rv-3-storage-regression.txt) 覆盖 SQLite store 与 FastAPI Console API 的 13 个定向测试。这不等于完整 UI 流程重跑。该项仍明确记录 worker stop/restart 未完成，不能把部分证据解读为 rv-3 整体 PASS。

成功更正后的真实界面显示 revision 与人工规则已更新：

![rv-3 真实 Dialog 保存成功后的新人工版本（R3；外部服务为 fixture）](rv-3-memory-edit.png)

### rv-1：交付与后台 worker 隔离

验证层级：**controlled real-entry sandbox**。真实 `kc run` 自动记录已发布事实，无 Agent 学习笔记；真实 OS worker 有独立 PID 和空临时 cwd，停止并重启后恢复 SQLite lease，生成一个版本，业务仓库与 delivery worktree 保持干净。GitHub 和 Agent CLI 是受控 fixture。

安全 profile 故障注入红控与生产拒绝结果：[rv-1-unsafe-profile.txt](rv-1-unsafe-profile.txt)。原始 CLI、worker 重启及基线命令输出：[rv-1-background.txt](rv-1-background.txt)。

## 证据说明

- 当前 checkout 没有 `tests/console-loop-memory.spec.ts`；UI oracle 通过生产静态构建、FastAPI 和真实 Chromium 页面操作完成，未使用 component preview 或 TestClient。
- 屏幕截图中的注释条明确标出验证层级与外部 fixture 边界。
- 受控材料不构成真实 GitHub 发布、真实模型收益或 live effect experiment 的证据；本地未创建 PR 或 CI，发布流程由 runner 负责。
- 最终本地门禁：`just test` 18 passed；定向后端套件 191 passed；RV-3 当前 store/API 套件 13 passed；`just ci-local` 与 `uv run mkdocs build --strict` 通过。最终 split-tree 实现指纹：`6f9efa4747ba9ff8c7a5d92b5bced19c4f460fb0afdb22bf8ab3b360ed3e7352`。旧 `console_store_memory.py` 1,029 非空行导致的 max-file-lines 失败已由四模块拆分修复。
- 正式演示录屏未能在本次受限 runner 中产出；没有有效视频文件。detached worker stop/restart 与最终 split tree 上的完整 rv-3 生产 UI 重跑仍留作后续验证。未用回归截图冒充主演示视频。
