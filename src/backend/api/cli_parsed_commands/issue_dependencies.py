"""Issue 依赖编辑的 CLI 适配。"""

from pathlib import Path

from backend.api import cli as _cli
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_commands.labels_issue import _notify_created_issue_locally
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.shared.models.agent_runner import DependencyDeclaration
from backend.core.use_cases.issue_dependency_update import (
    IssueDependencyUpdate,
    update_issue_dependencies,
)
from backend.core.use_cases.agent_runner_dependencies import default_dependency_sequence


def run_issue_dependencies_set_command(ctx: ParsedCommandContext) -> int:
    """编辑指定仓库任务的依赖并刷新本地看板。

    Args:
        ctx: 已解析的命令上下文。

    Returns:
        成功时为零；参数与执行错误由 CLI 统一转换为退出码。
    """
    repository = _cli.resolve_issue_from_prd_target(
        ctx.runner_settings,
        repo_id=ctx.repo_id,
        repo_path_override=ctx.repo_override,
        cwd=Path.cwd(),
    )
    _cli.require_repository_initialized(repository.repo_path, ctx.process_runner)
    _cli._ensure_gh_auth_or_prompt(repository.repo_path, ctx.process_runner)
    github_client = ctx.github_client_factory(repository.repo_path)
    from backend.core.use_cases.upstream_delivery import cli_references

    try:
        references = cli_references(tuple(getattr(ctx.parsed, "depends_on_delivery", ()) or ()))
        local = tuple(dict.fromkeys(ctx.parsed.depends_on or ()))
        updated = update_issue_dependencies(
            IssueDependencyUpdate(
                repository,
                ctx.parsed.issue_number,
                DependencyDeclaration(
                    local,
                    ctx.parsed.sequence
                    or ("via-main" if references else default_dependency_sequence(local)),
                    references=references,
                ),
                clear_deliveries=getattr(ctx.parsed, "clear_deliveries", False),
            ),
            github_client,
            ctx.process_runner,
        )
    except ValueError as exc:
        raise CliError(str(exc), code=2, error="invalid_dependency_update") from exc
    _notify_created_issue_locally(
        ctx=ctx,
        context=repository,
        github_client=github_client,
        issue_url=github_client.get_issue(ctx.parsed.issue_number).url,
        ready=updated["status_label"] == repository.config.labels.ready,
    )
    emit(
        updated,
        fmt=ctx.output_format,
        human_renderer=lambda: _cli.console.print(
            f"Updated Issue #{updated['issue_number']}: depends on {updated['depends_on']}, "
            f"sequence={updated['sequence']}, label={updated['status_label']}."
        ),
    )
    return 0
