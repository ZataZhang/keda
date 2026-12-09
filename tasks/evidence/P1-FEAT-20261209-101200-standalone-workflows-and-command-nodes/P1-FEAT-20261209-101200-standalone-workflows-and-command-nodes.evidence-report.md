# Realistic Validation Evidence — Standalone workflows and command nodes

## 人审导航 / Human Review Navigation

1. **工作流是否在真实 Console 页面呈现？** macOS 本地 Console 生产路由 `/app/repositories/lifecycle/`，截图视口 1280×720。

![真实 Console 中的 video-pipeline 工作流图](rv-1-console-workflow.png)

- 本地 gitignored 截图；打开：`open "tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/rv-1-console-workflow.png"`
- 图中显示 `agent.lifecycle → tool.command → wait.human_review` 和有界返工边。CLI 创建、校验和列表记录见 [rv-1-cli.txt](rv-1-cli.txt)。

2. **运行详情是否展示独立运行、真实媒体路径和返工意见？** 同一路由读取持久化的真实 workflow run。

![真实 Console 中的独立运行轨迹和返工意见](rv-2-console-run-detail.png)

- 本地 gitignored 截图；打开：`open "tasks/evidence/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes/rv-2-console-run-detail.png"`
- 完整真实 CLI/API 流程与 ffprobe 输出见 [rv-2-end-to-end.txt](rv-2-end-to-end.txt)；该 run 的重新启动后 JSON 状态见 [rv-2-fresh-run.json](rv-2-fresh-run.json)。截图是生产路由，不是组件预览；Console 仅只读，无响应表单。

## Validation results

| Oracle | Result | Evidence |
|---|---|---|
| `rv-1` | PASS — CLI 从零创建、校验、展示，并在生产 Console 路由显示流程图 | `rv-1-cli.txt`, `rv-1-console-workflow.png` |
| `rv-2` | PASS — 独立运行的 `agent.lifecycle` 调用本地受控 executable stub；真实 FFmpeg `tool.command` 生成 H.264 160×90、1 秒 MP4；CLI rework + 意见、API approved、新 CLI 进程成功读取均通过 | `rv-2-end-to-end.txt`, `rv-2-fresh-run.json`, `rv-2-ffmpeg-run.json`, `rv-2-console-run-detail.png` |
| `rv-3` | PASS — command failure/timeout 与旧 NOT NULL SQLite 迁移验证通过 | `rv-3-failure-migration.txt` |
| `rv-4` | PASS — 重复创建及空 argv 均由真实 CLI 拒绝 | `rv-4-negative-cli.txt` |
| Regression gates | PASS — `just test`: 369 passed, 538 deselected；reuse/full lint、pre-commit、strict docs、frontend typecheck/ESLint 通过 | worktree validation records and verification plan |

## Boundary and verifier status

`agent.lifecycle` 使用本地 fixture executable 替代付费外部模型调用；Agent 生命周期节点本身通过 workflow CLI 与现有 agent runner 执行。工作流运行的是本机 FFmpeg，命令 argv 不经 shell；ffprobe 对返工后的文件确认 H.264、160×90、1 秒。审批后由独立 CLI 进程读取持久化 `succeeded` 状态。独立 verifier 尚未执行，见 `*.verifier-report.md`，不将 executor 检查表述为独立审查结论。
