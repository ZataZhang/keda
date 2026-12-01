"""Agent Runner 工作流能力目录和可执行适配器注册。"""

from __future__ import annotations

from backend.core.shared.models.lifecycle_agent import LIFECYCLE_AGENT_KEYS
from backend.core.shared.models.workflow import WorkflowCapability, WorkflowNodeKind


def workflow_capability_catalog() -> dict[str, WorkflowCapability]:
    """返回当前代码提供的 Agent、工具和等待能力描述。

    Returns:
        按稳定能力 ID 索引的描述目录。
    """
    capability_specs = (
        WorkflowCapability(
            id="agent.lifecycle",
            version="1",
            name="生命周期 Agent",
            kind=WorkflowNodeKind.AGENT,
            description="调用现有 lifecycle agent 解析、模型预设与会话恢复入口。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "prompt": "可选:节点指令；未提供时从 Issue 上下文构造",
                "builder": "可选:恢复原实现 Agent 配置",
                "context": "可选:显式上游输出与背景",
                "verified_sha": "可选:独立验证过的提交",
            },
            parameters={
                "role": {
                    "type": "string",
                    "required": True,
                    "examples": list(LIFECYCLE_AGENT_KEYS),
                },
                "preset": {"type": "string", "required": False},
                "agent": {"type": "string", "required": False},
                "instructions": {"type": "string", "required": False},
                "content_target": {
                    "type": "string",
                    "required": False,
                    "enum": ["issue", "prompt_issue", "issue_body", "prd", "draft_pr"],
                },
            },
            outputs={
                "success": "Agent 调用完成",
                "plan": "独立问答 planner 已校验的计划",
                "approved": "独立校验或审核通过",
                "ready": "节点可以继续",
                "issue": "已生成 Issue 正文",
                "issue_body": "待更新的 Issue 正文",
                "draft_pr": "生成的 Draft PR 正文",
                "pr_content": "Draft PR 标题、正文和生成来源",
                "prd": "已生成 PRD",
                "commit_sha": "该节点产生或核对的提交",
                "tree_hash": "对应提交树摘要",
                "response": "Agent 原始结构化结果",
                "effective_agent": "实际使用的 Agent 配置",
                "verified_sha": "上游独立验证过的提交",
                "prd_path": "生成 PRD 的仓库相对路径",
                "failed": "Agent 调用失败",
                "needs_human": "需要人工接管",
            },
            recovery="resume_agent_session_or_retry_within_budget",
        ),
        WorkflowCapability(
            id="runner.claim",
            version="1",
            name="Issue 认领",
            kind=WorkflowNodeKind.TOOL,
            description="复用既有认领仲裁并返回真实 Issue 与执行权身份。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "commit_sha": "可选:待验证提交",
            },
            outputs={
                "claimed": "取得执行权",
                "blocked": "认领被拒或需要人工处理",
                "failed": "认领工具失败或达到节点预算",
            },
            recovery="read_claim_state_before_reclaim",
        ),
        WorkflowCapability(
            id="runner.validation",
            version="1",
            name="仓库检查",
            kind=WorkflowNodeKind.TOOL,
            description="执行仓库配置的验证命令并返回退出状态和提交身份。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "commit_sha": "可选:待发布提交",
                "builder": "可选:实现节点的 Agent 配置",
            },
            outputs={
                "passed": "所有验证命令通过",
                "failed": "至少一项命令失败",
                "error_summary": "需要修复的校验错误",
                "commit_sha": "完成验证的提交",
                "tree_hash": "提交树摘要",
                "builder": "上游实现节点的 Agent 配置",
            },
            recovery="rerun_read_only_validation_for_same_commit",
        ),
        WorkflowCapability(
            id="runner.verifier",
            version="1",
            name="独立证据验证",
            kind=WorkflowNodeKind.TOOL,
            description="复用结构化证据验证入口，排除实现 Agent。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "builder": "required:实现 Agent 配置",
                "commit_sha": "required:仓库检查通过的提交",
            },
            outputs={
                "approved": "现有独立验证门禁允许继续",
                "risk": "验证风险等级，或 skipped 表示规则不适用",
                "builder_agent": "实际实现 Agent",
                "commit_sha": "独立验证实际使用的提交",
                "needs_human": "人工已接管独立验证",
                "blocked": "独立证据门禁拒绝，工作树可交回原实现者",
                "repair_prompt": "定向修复的验证反馈",
                "builder": "原实现 Agent 配置",
                "failed": "验证器执行失败或工作树异常",
            },
            recovery="rerun_verifier_with_same_builder_exclusion",
        ),
        WorkflowCapability(
            id="runner.delivery_gate",
            version="1",
            name="PRD 交付门禁",
            kind=WorkflowNodeKind.TOOL,
            description="调用现有 PRD 验收清单和验证证据准入规则。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "verified_sha": "可选:独立验证过的提交",
                "builder_agent": "可选:实际实现 Agent",
            },
            outputs={
                "verified_sha": "上游独立验证过的提交",
                "builder_agent": "上游实际实现 Agent",
                "passed": "交付门禁通过",
                "changed": "归档产生新提交，需要重新验证",
                "repairable": "可由收尾节点修复",
                "blocked": "需要停止并转人工",
                "failed": "交付门禁失败或达到节点预算",
            },
            recovery="rerun_gate_after_current_tree_check",
        ),
        WorkflowCapability(
            id="runner.delivery_closeout",
            version="1",
            name="交付收尾",
            kind=WorkflowNodeKind.AGENT,
            description="调用作用域受限的既有交付收尾策略。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "builder_agent": "required:实际实现 Agent",
            },
            outputs={
                "ready": "收尾成功，进入重新验证",
                "failed": "收尾失败",
            },
            recovery="reconcile_closeout_worktree_and_session_before_retry",
        ),
        WorkflowCapability(
            id="runner.pre_pr_review",
            version="1",
            name="PR 前审核",
            kind=WorkflowNodeKind.AGENT,
            description="复用仓库审核和定向修复策略，新提交回到验证。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "verified_sha": "required:独立验证过的提交",
                "builder_agent": "required:实际实现 Agent",
            },
            outputs={
                "builder_agent": "上游实际实现 Agent",
                "approved": "审核完成且提交维持不变",
                "changed": "审核修复产生新提交，需要重新验证",
                "verified_sha": "上游独立验证过的提交",
                "failed": "审核失败",
            },
            recovery="reconcile_review_worktree_and_session_before_retry",
        ),
        WorkflowCapability(
            id="runner.publish_pr",
            version="1",
            name="发布 Draft PR",
            kind=WorkflowNodeKind.TOOL,
            description="通过既有操作账本推送并创建或复用 Draft PR。",
            inputs={
                "builder_agent": "可选:实际实现 Agent",
                "issue_number": "required:触发 Issue 编号",
                "verified_sha": "可选:独立验证过的提交",
            },
            outputs={
                "builder_agent": "上游实际实现 Agent",
                "created": "已确认 Draft PR",
                "blocked": "PR 或提交已变化，结论失效",
                "unknown": "结果待核对",
                "pr_url": "已确认 Draft PR URL",
                "pr_number": "已确认 Draft PR 编号",
                "failed": "发布工具失败或达到节点预算",
            },
            recovery="reconcile_runner_external_operation_before_retry",
        ),
        WorkflowCapability(
            id="runner.discussion_wait",
            version="1",
            name="讨论标记等待",
            kind=WorkflowNodeKind.WAIT,
            description="等待已有讨论入口的人工标记后继续同一运行。",
            parameters={"marker": {"type": "string", "enum": ["deliberate", "rework_prd"]}},
            inputs={"issue_number": "required:触发 Issue 编号", "discussion": "可选:上游讨论结果"},
            outputs={
                "marked": "人工标记已到达",
                "comments": "标记到达时的 Issue 评论",
                "discussion": "上游讨论结果",
                "waiting": "尚未达到恢复时间",
                "failed": "人工等待超时或能力执行失败",
            },
            recovery="poll_same_issue_and_marker_after_restart",
        ),
        WorkflowCapability(
            id="runner.post_pr_supervisor",
            version="1",
            name="PR 后监督",
            kind=WorkflowNodeKind.AGENT,
            description="在 Issue 监督锁内调用现有监督与修复入口。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "external_id": "required:已确认的 PR 编号",
                "builder_agent": "required:实际实现 Agent",
            },
            outputs={
                "processed": "监督策略完成本次处理",
                "skipped": "仓库未启用监督",
                "external_id": "确认的 PR 编号",
                "failed": "监督未完成",
            },
            recovery="reconcile_supervision_state_before_retry",
        ),
        WorkflowCapability(
            id="runner.monitor_ci",
            version="1",
            name="CI / PR 监控",
            kind=WorkflowNodeKind.WAIT,
            description="查询同一外部 PR 的检查状态并保存观察游标。",
            inputs={
                "builder_agent": "可选:实际实现 Agent",
                "issue_number": "required:触发 Issue 编号",
                "external_id": "required:外部 PR 或 job 身份",
                "cursor": "可选:上次观察位置",
            },
            outputs={
                "external_id": "确认的 PR 编号",
                "builder_agent": "上游实际实现 Agent",
                "completed": "外部检查完成",
                "waiting": "检查仍在运行",
                "failed": "监控失败或等待预算耗尽",
            },
            recovery="query_same_external_target_from_checkpoint",
        ),
        WorkflowCapability(
            id="runner.deliberation",
            version="1",
            name="多 Agent 辩论",
            kind=WorkflowNodeKind.AGENT,
            description="按仓库议事配置运行各参与者并综合意见。",
            inputs={"issue_number": "required:触发 Issue 编号"},
            outputs={
                "ready": "综合意见可用",
                "discussion": "讨论报告",
                "session_id": "讨论会话",
                "failed": "讨论失败",
            },
            recovery="reconcile_deliberation_transcript_before_retry",
        ),
        WorkflowCapability(
            id="runner.content_output",
            version="1",
            name="内容产物写入",
            kind=WorkflowNodeKind.TOOL,
            description="将内容生成结果写入 Issue 或 PRD 目标并保留外部身份。",
            inputs={
                "issue_number": "required:触发 Issue 编号",
                "content": "required:生成内容",
                "path": "可选:仓库内 PRD 相对路径",
            },
            parameters={
                "target": {
                    "type": "string",
                    "required": True,
                    "enum": ["issue", "issue_body", "prompt_issue", "prd", "draft_pr"],
                }
            },
            outputs={
                "created": "目标已写入",
                "issue_url": "创建或更新的 Issue 地址",
                "issue_content": "用于创建 Issue 的正文",
                "needs_reconciliation": "结果待核对",
                "failed": "内容写入失败或达到节点预算",
            },
            recovery="reconcile_external_creation_or_preserve_local_artifact",
        ),
    )
    return {capability_spec.id: capability_spec for capability_spec in capability_specs}


__all__ = ["workflow_capability_catalog"]
