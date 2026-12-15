## 人审导航 / Human Review Navigation

### 真实入口视觉证据（frontend-public）

通过 `just run` 启动 backend 与 frontend-public，在浏览器打开 `/app/backlog/`，使用本机 operator 登录后点击「一句话建 Issue」。没有提交表单，也没有创建 GitHub Issue。截图来自实际运行页面，验证层级为 **real app entry · UI rendering only**；它们不证明后端写入、权限或调度行为。

默认“跟随仓库默认（原流程）”状态：

![真实 Backlog 创建 Issue 弹窗：默认跟随仓库流程（real app entry · UI rendering only）](rv-1-create-issue-workflow.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-create-issue-workflow.png"`

显式 `delivery` 选择状态：

![真实 Backlog 创建 Issue 弹窗：显式选择 delivery（real app entry · UI rendering only）](rv-1-create-issue-workflow-selected.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-create-issue-workflow-selected.png"`

| 呈递项 | 绝对路径 | 打开命令 | 预期值与当前实况 |
|---|---|---|---|
| 创建弹窗真实入口截图 | `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-create-issue-workflow-selected.png` | `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-create-issue-workflow-selected.png"` | 真实 Backlog 页面显示显式 `delivery` 选择；仅证明 UI 渲染，不证明写入、权限或调度。默认状态见同目录 `rv-1-create-issue-workflow.png`。 |
| rv-1.html 维护者选择与正文建议 | `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-maintainer-selection.html` | `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-1-maintainer-selection.html"` | 预期 fast-fix/standard 与未授权拒绝；实际未执行，呈递页明确 BLOCKED。真实 UI 截图已补，但完整 RV 未执行。 |
| rv-2.html 双仓来源与错误隔离 | `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-2-two-repositories.html` | `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-2-two-repositories.html"` | 预期甲 standard、乙 secure，缺失定义隔离；实际未执行，呈递页明确 BLOCKED。尚无真实截图。 |
| rv-3 daemon 恢复 | `/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-3-auth-preflight.txt` | `open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-620/tasks/evidence/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection/rv-3-auth-preflight.txt"` | 预期原 run ID/digest 冻结且新运行读新默认；实际仅完成身份预检，未执行 daemon 场景。 |

Issue: [#620](https://github.com/ZataZhang/keda/issues/620)。当前尚无 PR 或 CI 链接。执行器已核对本地测试与实现；真实入口结果未核对，不能据此接受产品行为。未录制主演示视频，因为没有可用的真实隔离 Console/GitHub 场景。

## 证据说明

`rv-1-auth-preflight.txt`、`rv-2-auth-preflight.txt`、`rv-3-auth-preflight.txt` 各自只包含相应条目的 `gh auth status --hostname github.com` 输出。GitHub CLI 把 token 值遮蔽为星号；证据中未记录任何密钥。该输出不是 RV 通过证据，只记录了导致阻塞的身份条件。
