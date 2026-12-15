const labels = new Map(
  Object.entries({
    resume_agent_session_or_retry_within_budget: "恢复会话或在预算内重试",
    rerun_failed_local_command_within_budget: "在预算内重试失败命令",
    resume_after_external_human_response: "收到人工回复后继续",
    read_claim_state_before_reclaim: "重新认领前核对归属",
    rerun_read_only_validation_for_same_commit: "对同一提交重跑只读验证",
    rerun_verifier_with_same_builder_exclusion: "排除实现者后重新验证",
    rerun_gate_after_current_tree_check: "核对工作树后重跑门禁",
    reconcile_closeout_worktree_and_session_before_retry: "核对收尾工作树和会话后重试",
    reconcile_review_worktree_and_session_before_retry: "核对审核工作树和会话后重试",
    reconcile_runner_external_operation_before_retry: "核对外部操作结果后重试",
    poll_same_issue_and_marker_after_restart: "重启后继续检查原 Issue 标记",
    reconcile_supervision_state_before_retry: "核对监督状态后重试",
    reconcile_repair_state_before_retry: "核对修复状态后重试",
    query_same_external_target_from_checkpoint: "从检查点继续查询原目标",
    reconcile_deliberation_transcript_before_retry: "核对讨论记录后重试",
    reconcile_external_creation_or_preserve_local_artifact: "核对外部创建结果或保留本地产物",
  })
)

/** 未识别的扩展策略保留原始标识。 */
export function recoveryLabel(id: string) {
  return labels.get(id) ?? id
}
