"""本地对照实验共用的隔离生命周期配置。"""

from dataclasses import replace

from backend.core.shared.models.agent_runner import AppConfig


def isolated_config(
    config: AppConfig, checks: tuple[str, ...], recoveries: int, seconds: int
) -> AppConfig:
    """将本地任务限制在独占工作树和裸远端内，关闭额外执行器与后台工作。

    Args:
        config: 初始运行配置。
        checks: 仅本格可用的验证命令。
        recoveries: 首轮之外的恢复上限。
        seconds: 命令超时上限。

    Returns:
        不改变原配置的隔离副本。
    """
    return replace(
        config,
        lifecycle_config_loader=None,
        git=replace(config.git, remote="origin", base_branch="main"),
        worktree=replace(
            config.worktree,
            create_command="git switch -c issue-{issue_number} {base_branch}",
            reuse_command="pwd",
            path_command="pwd",
            provision_database=False,
            base_branch="main",
        ),
        runner=replace(
            config.runner,
            verification_commands=checks,
            pre_commit_verification_command=None,
            agent_fallback_order=(),
            agent_fallback_candidates=(),
            max_agent_switches=0,
            max_recovery_attempts=recoveries,
            transient_retry_attempts=0,
            timeout_resume_attempts=0,
            recovery_retry_delay_seconds=0,
            timeout_seconds=seconds,
        ),
        memory=replace(config.memory, enabled=False),
        autopilot=replace(config.autopilot, enabled=False),
        generated_content=replace(config.generated_content, enabled=False),
        safety=replace(config.safety, auto_merge=False),
        stall_supervisor=replace(config.stall_supervisor, enabled=False),
        post_pr_supervisor=replace(config.post_pr_supervisor, enabled=False),
    )
