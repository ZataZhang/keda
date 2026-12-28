## 人审导航 / Human Review Navigation

| 预期呈递 | 当前证据 | 打开方式 | 状态 |
|---|---|---|---|
| rv-1 分栏偏差、修复前后和同状态复验 | [rv-1-review.txt](rv-1-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-1-review.txt` | 未执行；真实入口在 registry 查找处退出 3 |
| rv-2 还原度与设计质量分项 | [rv-2-review.txt](rv-2-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-2-review.txt` | 未执行；没有产品审查输出 |
| rv-3 缺证据 fail-closed | [rv-3-review.txt](rv-3-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-3-review.txt` | 未执行；不能推断 required 模式结果 |
| rv-4 关闭/仅报告兼容 | [rv-4-review.txt](rv-4-review.txt) | `cat tasks/evidence/P0-FEAT-20261227-211045-visual-design-review/rv-4-review.txt` | 未执行；没有调用计数或发布观察 |

本轮没有真实界面截图或原型对照可嵌入，也没有主演示录屏。不得将阻塞日志理解为产品通过证据。`visual-fixture` 和浏览器样例是本任务需建立的隔离测试资产；当前 registry 缺失只说明该资产尚未创建，不构成外部依赖。当前 verifier prompt 会传递证据路径并要求自报读图，但仓库未发现可信的图像读取回执；required 模式不能只凭该自报放行。

## Delivery state

当前 worktree 没有 Issue #794 的视觉审查实现。代码核查显示 `ensure_frontend_visual_evidence` 只检查前端 diff 是否对应至少一个图像/视频证据文件；通用 verifier、受控修复及发布复核模块没有视觉报告消费链。详见 verification-plan。

本轮 `kc evidence check --evidence tasks/evidence/P0-FEAT-20261227-211045-visual-design-review` 实际复跑四个 RV，结果为 0/4 通过、4/4 失败；每项在 Issue 处理前以退出 3 停止，stderr 为 `not_found: Repository 'visual-fixture' not found in config.`。manifest 现仅按 §7.6 的四个 RV 编号 1–4 分组，原先多出的 5–10 已删除。产品 negative controls 与正例本轮均未运行；manifest 不宣称红绿证明或产品 PASS。

补充仓库级验证：`just test` 通过（lint 通过，88 tests passed）；`uv run mkdocs build --strict` 退出 0；`git diff --check` 退出 0。这些检查不覆盖视觉产品 RV。

## Baseline and responsibility

HEAD `2ee9eed21484a9dd40824621f531922412351f94` includes `zata/main` `fa5ec894c24f22f9c4bdf1cd2f8b5b401c927563`. §8 declares no delivery dependency, and this session is authorized to implement; neither the other pending PRD nor unchecked §1/§2 demand-owner decisions block implementation. The fixture is an executor-owned test asset. The unresolved external capability question is an authorized verifier with a trustworthy image-input/read signal.

## Open work

The executor must create the isolated fixture and browser app, resolve the image-capability contract, implement the visual review flow, and complete all four negative-control/positive RV pairs against the final tree before independent verification. If no trusted image-reading capability is available, required mode remains blocked and the environment owner must provide an authorized reviewer route. Demand-owner §1/§2 confirmation remains human-owned and must not be checked by the executor.
