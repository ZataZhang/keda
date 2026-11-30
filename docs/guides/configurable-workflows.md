# 可配置工作流

`kc workflow` 管理仓库级 JSON 工作流定义。新建或复制定义只影响后续启动的运行；每个运行会冻结定义正文、revision 与摘要，之后更新文件不会改写已有运行。

## 查看能力和模板

```bash
kc workflow capabilities --json --repo .
kc workflow list --json --repo .
kc workflow show delivery --json --repo .
kc workflow validate delivery --repo .
```

首批内置模板为 `delivery` 和 `discussion`。能力目录列出可用的 Agent、工具与等待节点、参数、输入输出和恢复约定。

## 创建与修改定义

从内置模板复制到 `.kedacode/workflows/<workflow-id>.json`：

```bash
kc workflow create secure-delivery --from delivery --repo . --json
```

先读取当前 revision，再通过完整 JSON 或单节点规格修改；每次写入都要带读取到的 revision，避免覆盖并发编辑：

```bash
kc workflow show secure-delivery --repo . --json
kc workflow node add secure-delivery --spec security-review.json \
  --expected-revision <revision> --repo . --json
kc workflow connect secure-delivery --from implement --on success --to security-review \
  --expected-revision <new-revision> --repo . --json
kc workflow validate secure-delivery --repo .
```

节点规格使用稳定节点 ID、显示名称、已注册 `capability`、能力参数和输入绑定。输入可直接提供字面量，也可引用触发上下文或上游输出。验证会拒绝未知能力、重复 ID、悬空连接、不可解析输入和没有激活上限的回路。对完整定义进行批量编辑可用 `workflow apply --file <json> --expected-revision <revision>`。

`agent.lifecycle` 的 `content_target` 可选择 `issue`、`prompt_issue`、`issue_body`、`prd` 或 `draft_pr`。节点按目标输出结构化正文；PRD 节点还要输出 `tasks/pending/**/*.md` 下的仓库相对路径。路径在生成结果检查和写入时共用同一条规则校验。`runner.content_output` 的 `prd` 目标只在 Issue worktree 内原子写入，并通过 runner 的受控提交入口记录成果提交。

## 启动与接续

`kc run --issue <N> --workflow <id>` 走明确单 Issue 入口；本轮工作流模式不接受 `--all-ready`、PRD 路径、dry-run 或旧发布旁路旗标。普通 `kc run` 和既有 daemon 仍按默认生命周期执行。启动前使用普通定向运行的认领准入，并读取 Issue 依赖状态。目标已关闭、被他处占用、阻塞未解除或上游依赖未满足时，不创建工作流运行。退出码 `0` 表示运行完成，`5` 表示等待或运行状态冲突，其他失败保持非零。

```bash
kc run --issue 123 --workflow secure-delivery --repo . --json
kc workflow resume --run <run-id> --repo . --json
```

定义版本、节点激活、尝试、有效 Agent 配置、checkpoint 和输出写入本机 Console SQLite。启动时传入的一次性实现预设与模型覆盖会随运行持久保存，接续时继续使用该快照；普通阶段配置仍按阶段刷新。监控与人工等待使用持久 checkpoint；常驻 daemon 会接续已到期的等待节点。普通队列和崩溃对账跳过本轮由持久工作流推进的 Issue。显式 `resume` 可要求立即查询等待节点；对于中断的工具节点，适配器先读取已保存目标和恢复账本。对未决 Draft PR 创建，远端查询失败会保留待核对状态，查询恢复前不会再次创建。未知 Agent 调用不会自动重放，需先核对会话与工作树。

## Console 查看

生命周期设置页继续提供原有模型预设、阶段绑定、时限和回退编辑；新增的工作流结构与能力详情从同一 API 只读呈现。运行详情按 run ID 查询冻结 revision、节点执行、checkpoint 和每次尝试的有效配置。

工作流在 `kc` 本机后台调度下继续执行。调度器停止时，等待仍保存在 SQLite；重新启动 daemon 后，已到期的等待会继续。当前执行节点若在进程中断时结果未知，系统保留待核对状态，不会以重复 Agent/外部写操作来猜测结果。
