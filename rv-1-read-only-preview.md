# rv-1 · 缺授权及批准后候选改变时整组零合并

## 最新复跑（2026-12-31 超时根因修复后）

**结果：隔离真实 CLI 场景通过（27.38s），`kc evidence check` 第 1 项通过（75.3s）。协调端为 `tests/support` 隔离协议服务，非产品协调服务或真实 GitHub。**

- 原始输出：[rv-1-current-cli.txt](rv-1-current-cli.txt)；完整自检输出：[rv-evidence-check-current.txt](rv-evidence-check-current.txt)。
- 命令：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k real_cli_revoked_permission_and_changed_head_prevent_first_merge`（单次 CLI 子进程仍限 30s，未放宽）。
- 负控：先把 alpha 目标 ref 移到候选提交，oracle 的 refs 断言如预期失败（`64f793b2…` → `1ebf6a31…` rejected），随后恢复原 refs。
- 只读与首次写入前阻塞：beta 撤权（`push=false`）时预览指出 `GitHub repository write role is absent or unknown`，批准在协调端拒绝且未调用 `approve`；恢复权限并批准（摘要 `527255182d7ad9adc09752f32e3e0384c75a91da3850943dd8b15cb58a24bc52`）后替换 gamma head 并撤回 beta 权限，`execute` 非零退出、三仓 `refs/heads/main` 全部保持原值 `64f793b2…`、零 `merge`、零 `acquire`。
- 正例恢复：重新预览并批准后三仓按序合入，目标 refs 分别为 alpha `1ebf6a31…`、beta `073b6069…`、gamma `2aba73f2…`。
- 超时根因与产品执行顺序变化：此前失败并非原因不明的负载，而是 `execute` 在每次意图前后各做一次全组预览复查（共 7 次 × 约 33 次 `gh` 调用）。现按 §7.1 顺序保留获取保留前的一次预检与每次持久化意图后的一次完整复查（共 4 次），并在意图后漂移单元测试中锁定不发起 `merge`；测试 `gh` 替身的非 PR/ref 端点不再生成多余 Git 子进程。

## 其他独立证据与边界

产品端独立终扫专项（非完整 rv-1）：真实 `kc` 连接产品服务装配、私有机器登记与三个隔离 Git 仓库，`.env` 候选被终扫判为 `unmet` 且 refs 不变，恢复后三项 `verified` 但独占资格仍为 `unknown`，见 [产品入口记录](rv-1-product-factory-current.txt) 与 [终扫专项](rv-1-final-scan-current.txt)。子模块 gitlink 负控修复前错误通过（[红灯](rv-1-submodule-red.txt)），强制检查后阻塞（[修复后](rv-1-submodule-green.txt)）。跨仓 Stack 修复前后对照见 [before](rv-1-cross-source-before.txt) 与 [current](rv-1-cross-source-current.txt)。

历史超时失败现场（`rv-1-gate-recovery2.txt`、`rv-1-real-entry-recovery2.txt`、`rv-1-gate-failure.txt` 等）保留在目录中供追溯，已被上方最新结果取代。

## 原清单呈递信息（早期记录）

**层级：隔离端到端与专项；托管协议、权限与保护为替身，未验证真实 GitHub。**

- 执行：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k 'revoked or preview_reports_authority or local_stack_source'`
- 观察：隔离预览显示协调端逐仓资格并保持零写入；撤权、候选 head 变化、协调端策略变化和已合入的本仓 Stack 来源漂移分别阻止旧计划继续。
- 证据关系：真实 kc 子进程访问隔离协议端和 bare Git 远端，验证逐仓资格状态、来源和批准摘要，并独立核对目标 refs 与请求；旧代码缺少资格与来源字段、或未阻止策略变化的失败输出和修复后结果均留存。
- 负控：先在旧实现运行 uv run pytest --no-testmon -q tests/test_coordinated_merge_real_entry.py -k preview_reports_authority、tests/test_coordinated_merge_final_source.py -k local_stack_preview 和 tests/test_coordinated_merge_execution.py -k approval_rejects_authority_policy_changed_since_preview；另在真实入口注入撤权、head 漂移、来源目标漂移和非法移动隔离 ref。
- 预期红灯：旧实现分别缺少 authority_preflight、local_stack_source 或未拒绝策略变化；若目标 ref 在阻塞情况下变化或出现合并请求，零写入断言失败。
- 边界：托管权限、审查保护和兼容性为测试服务模拟；端点的报告不能证明生产服务或 GitHub 组织中的真实授权与排他。HEAD 导出叠加候选文件，不是提交后的干净检出；同仓 Git 对象未知时预览停止而不 fetch。
- 执行 HEAD：`b5ec3cb34d327f8488221a9b6f500f12a9db188e`；非证据工作文件摘要：`d43a2bdd57a241f0eebceebff5bebe86d84a37a2a0d1f47512932550e11ccbe6`。不是 Git tree，提交后必须重新绑定。

输出：[rv-1-cli.txt](rv-1-cli.txt)、[rv-1-clean-export.txt](rv-1-clean-export.txt)、[rv-1-preflight-negative.txt](rv-1-preflight-negative.txt)、[rv-1-local-stack-negative.txt](rv-1-local-stack-negative.txt)、[rv-1-policy-negative.txt](rv-1-policy-negative.txt)、[rv-1-readiness-negative.txt](rv-1-readiness-negative.txt)、[rv-1-source-tests.txt](rv-1-source-tests.txt)。
