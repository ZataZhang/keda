# rv-1 · PRD 专属自动合并授权锚点

**层级：单元回归；验证协调预检复用普通队列的 PRD 锚点门禁。**

- 正向命令：`uv run pytest --no-testmon -q tests/test_coordinated_merge_preview.py -k 'prd_auto_merge_preview_requires_prd_anchor or missing_permission_without_remote_writes'`
- 正向观察：修复后 `2 passed, 41 deselected`；专属标签缺锚点报告明确阻塞，补入锚点后该阻塞消失，普通 `auto-merge` 授权不要求 PRD 锚点；原缺权限只读回归仍通过。
- 负控：移除 `coordinated_merge_preview.py` 中 `scoped_prd_merge` 后的 PRD 锚点检查，再运行 `uv run pytest --no-testmon -q tests/test_coordinated_merge_preview.py -k prd_auto_merge_preview_requires_prd_anchor`。
- 预期失败：测试以退出码 1 失败，指出缺锚点预览的 `blockers` 未包含 `PRD-specific auto-merge authorization requires a PRD path anchor`。本次已实际观察到该失败（1 failed, 42 deselected），随后恢复实现并重跑正向命令通过。
- 边界：只证明客户端预检和锚点规则，不证明审批绑定、外部协调端权限或托管侧 fencing。
