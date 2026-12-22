# 内置任务恢复巡检

KedaCode 提供 `blocker-monitor` 模板，用于定期诊断 blocked / failed 任务并恢复可验证的技术故障。
安装、升级和 `kc init` 都不会自动注册它；`kc init` 完成后仅显示启用命令。
本功能使用现有 CLI 和 daemon，没有新增前端操作入口。

## 显式启用

先初始化并注册目标仓库，然后执行（将 `my-repo` 换成已注册仓库 ID）：

```bash
kc loop create my-repo-blockers --template blocker-monitor --repo-id my-repo
kc loop list
```

命令在目标仓库生成 `tasks/loops/my-repo-blockers.md` 并注册本机持久调度。
仓库、GitHub `owner/repo` 和 blocked / failed 标签从目标仓库的生效配置填入；
GitHub 身份依次使用注册表的 `github_repo`、仓库本地配置、GitHub remote，无法确定则拒绝注册。
模板要求显式传入已注册且启用的 `--repo-id`，不支持临时 `--repo`。
loop ID 在本机全局唯一，多仓库应使用不同 ID；每个仓库只启用一份恢复巡检。

**执行此命令即授权诊断和修复范围明确、可验证的技术阻塞，并在验证成功后恢复原任务。**
产品取舍、权限、密钥、受保护路径和外部审批继续交由维护者决定；代码修改遵循仓库规范并交付 Draft PR。
注册本身只写配方和调度状态，不启动 daemon、不立即创建 Issue、不调用 Agent，也不提交或推送文件。

保持目标仓库的普通 daemon 运行：

```bash
kc daemon --repo-id my-repo
```

已有后台 daemon 时无需重复启动。升级到包含该模板的版本后，重启旧 daemon 才能加载新代码。

## 运行行为与成本

- 默认每 30 分钟检查一次，可在注册时用 `--every 1h` 或 `--cron` 覆盖。
- 生成的配方默认附带仓库配置的 `direct_pr` 标签（默认 `direct-pr`），使无 PRD 的巡检 Issue 走直接 Draft PR 通道（跳过 Pre-PR Review、独立 verifier 与 inline post-PR supervisor，避免巡检自身长时间审核或卡在 `pre_pr_review_repair`），仍保留本地验证命令、禁止路径扫描、PR CI 与人工合并把关。
- 两类队列都为空时跳过，不创建 Issue、不调用 Agent；每轮仍会执行两次只读 GitHub 查询。
- 队列非空但所有 open `blocked`/`failed` Issue 的 `(number, updatedAt)` 指纹与上一轮一致时，`pre_command` 会将 `needs_attention` 置为 `0` 并跳过本轮，避免对同一批未变化的待人工处理 Issue 每 30 分钟重复造票。指纹持久化在本机 `${XDG_CACHE_HOME:-$HOME/.cache}/kedacode/loop-fp/<loop-id>.fp`（每机一份，daemon 重启后仍在），且在巡查运行前写入；删除该文件是让未变化队列重新触发巡查的唯一手段。
- 每类计数最多 1000，用于判断是否需要巡检；达到上限时 Agent 按配方分页读取任务。
- GitHub 读取失败时显示 `unknown`，在巡检正文保留最多 500 字符的单行错误诊断。
  此时创建诊断 Issue，不能把读取失败视为空队列或据此盲目重试原任务。
- 复查成功且无剩余工作、或仅剩需人工决定的事项（已在原 Issue 留下证据与最小待决项）时，Agent 将处置证据写回巡检 Issue 并关闭巡检 Issue，保持工作区干净（不再把巡检 Issue 自身标为阻塞留给维护者二次清理）。Runner 读回关闭状态后按无改动完成收尾，跳过提交和 PR。
  仅当队列自身仍无法完整读取（`unknown`）时，巡检 Issue 才保持开启并标记阻塞。实际仓库修复随 Draft PR 交付。
- 任一上一轮 `loop/<id>` Issue 未关闭时暂停下一轮，包括等待 PR 合并或诊断读取故障。
  维护者须处理该 Issue 后关闭或合并对应 PR，调度才会继续。
- daemon 停止或机器关机期间不执行；配置持久保存，恢复运行后按现有 loop 规则补发一次。

### 巡检取证与人工接管

巡检 Issue 正文包含取证和处置规则，执行时无需查找本机 Skill 文件。
重试时先读回上轮结果，接着完成剩余的授权操作。仅列出下一步不能结束巡检。无需修复仓库时，按上述条件写回并读回 Issue 状态，无需提交代码。

- 跳过带 `human/taken-over` 标签的任务。若 Issue 或明确关联的 PR 时间线中最新的人工决定是接管，即使旧失败标签仍在，也不恢复、不重开、不重复交接。
- 逐个核对关联 PR 的当前 head SHA 和每项检查对应的 SHA。忽略旧提交的结果，等待当前提交的检查结束。
- 对照最新 Attempt History 和对应的 `kc logs --repo-id my-repo --issue <N>`。日志安静不能单独证明失败，运行中的任务交给停滞监控。证据不足时记录缺失来源和补查方法，暂缓恢复。
- 仅在授权范围内修复并验证技术问题。需要人工决定时，在原 Issue 留下证据和最小待决项。当前证据确认待决项没有变化时复用上轮摘要，不重复留言。个别目标缺少历史日志时，在摘要中注明此缺口，仍可按已确认的人工待决项收尾。

`KC_PROGRESS` 的 `human_required` 表示巡检自身需要人工介入。仅目标任务需要人工决定时，完成交接并继续检查其他目标。两类队列已读完、目标都已处理或交接且无需修复 PR 时，写入摘要，关闭巡检单并读回确认。

已注册的旧配方不会自动更新。先手动把现有 `tasks/loops/<loop-id>.md` 的取证和停止条件
更新到与 blocker-monitor 模板一致，再用该文件刷新注册；`--force` 只替换调度注册，不会改写
配方文件：

```bash
kc loop create <loop-id> --recipe tasks/loops/<loop-id>.md --force
```

检查更新后的配方保留原队列、授权和收尾规则，再通过 `kc loop list` 确认已注册。

预览一次触发：

```bash
kc loop run my-repo-blockers --dry-run
```

预览会执行只读计数命令，不创建 GitHub Issue、不调用 Agent、不推进调度。

## 修改与停用

生成的配方由仓库维护者管理，升级不会自动覆盖。即使传入 `--force`，模板创建也不会覆盖已有文件。
修改配方后按普通 recipe 重新注册；`--force` 仅允许替换调度条目：

```bash
kc loop create my-repo-blockers --recipe tasks/loops/my-repo-blockers.md --force
kc loop cancel my-repo-blockers
```

停用只删除本机调度，不关闭已生成的 Issue、不终止已经运行的任务，也不删除配方。
原有自定义巡检不会自动迁移；使用前检查 `kc loop list`，避免同一仓库注册两份同类巡检。
