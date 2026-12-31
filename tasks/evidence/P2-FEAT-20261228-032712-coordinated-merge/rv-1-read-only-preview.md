# rv-1 · 缺授权及批准后候选改变时整组零合并

**层级：隔离端到端与专项；托管协议、权限与保护为替身，未验证真实 GitHub。**

- 执行：`uv run pytest --no-testmon -q -s tests/test_coordinated_merge_real_entry.py -k 'revoked or preview_reports_authority or local_stack_source'`
- 观察：隔离预览显示协调端逐仓资格并保持零写入；撤权、候选 head 变化、协调端策略变化和已合入的本仓 Stack 来源漂移分别阻止旧计划继续。
- 证据关系：真实 kc 子进程访问隔离协议端和 bare Git 远端，验证逐仓资格状态、来源和批准摘要，并独立核对目标 refs 与请求；旧代码缺少资格与来源字段、或未阻止策略变化的失败输出和修复后结果均留存。
- 负控：先在旧实现运行 uv run pytest --no-testmon -q tests/test_coordinated_merge_real_entry.py -k preview_reports_authority、tests/test_coordinated_merge_final_source.py -k local_stack_preview 和 tests/test_coordinated_merge_execution.py -k approval_rejects_authority_policy_changed_since_preview；另在真实入口注入撤权、head 漂移、来源目标漂移和非法移动隔离 ref。
- 预期红灯：旧实现分别缺少 authority_preflight、local_stack_source 或未拒绝策略变化；若目标 ref 在阻塞情况下变化或出现合并请求，零写入断言失败。
- 边界：托管权限、审查保护和兼容性为测试服务模拟；端点的报告不能证明生产服务或 GitHub 组织中的真实授权与排他。HEAD 导出叠加候选文件，不是提交后的干净检出；同仓 Git 对象未知时预览停止而不 fetch。
- 执行 HEAD：`b5ec3cb34d327f8488221a9b6f500f12a9db188e`；非证据工作文件摘要：`d43a2bdd57a241f0eebceebff5bebe86d84a37a2a0d1f47512932550e11ccbe6`。不是 Git tree，提交后必须重新绑定。

输出：[rv-1-cli.txt](rv-1-cli.txt)、[rv-1-clean-export.txt](rv-1-clean-export.txt)、[rv-1-preflight-negative.txt](rv-1-preflight-negative.txt)、[rv-1-local-stack-negative.txt](rv-1-local-stack-negative.txt)、[rv-1-policy-negative.txt](rv-1-policy-negative.txt)、[rv-1-readiness-negative.txt](rv-1-readiness-negative.txt)、[rv-1-source-tests.txt](rv-1-source-tests.txt)。
