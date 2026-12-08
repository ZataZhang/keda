"""``kc handoff`` 命令处理器：写入结构化中途补充要求或改派指令。"""

from __future__ import annotations

from backend.api import cli_reexports as _cli
from backend.api.cli_console import console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import OUTPUT_FORMAT_JSON, CliError, emit_json
from backend.api.cli_parsed_commands.repository_context import ParsedCommandContext
from backend.api.cli_parsed_commands.runner import _resolve_initialized_repository_contexts
from backend.core.use_cases.agent_runner_handoff import (
    HandoffError,
    create_handoff_instruction,
)


def _exit_code_for_handoff_error(code_kind: str) -> ExitCode:
    """把领域错误类别映射到 ``kc`` 标准退出码。"""
    if code_kind == "usage":
        return ExitCode.USAGE
    if code_kind == "not_found":
        return ExitCode.NOT_FOUND
    return ExitCode.ERROR


def run_handoff_command(ctx: ParsedCommandContext) -> int:
    """``kc handoff``：向指定 Issue 写入结构化交接/改派指令并返回生效回执。

    Args:
        ctx: 已解析的 CLI 命令上下文。

    Returns:
        ``0``（写入成功）或 ``10``（``--dry-run`` 预览成功）。

    Raises:
        CliError: 仓库解析失败、参数非法或目标 Issue 不存在/已关闭。
    """
    contexts = _resolve_initialized_repository_contexts(ctx)
    if len(contexts) != 1:
        raise CliError(
            "kc handoff requires exactly one target repository. "
            "Use --repo or --repo-id to specify.",
            code=ExitCode.USAGE,
            suggestion="kc registry list",
        )
    context = contexts[0]
    github_client = _cli.create_github_client(context.repo_path, ctx.process_runner)
    dry_run = bool(getattr(ctx.parsed, "dry_run", False))
    output_format = getattr(ctx.parsed, "output_format", None)

    try:
        running_label = getattr(getattr(context.config, "labels", None), "running", "agent/running")
        result = create_handoff_instruction(
            issue_number=int(ctx.parsed.issue),
            message=str(getattr(ctx.parsed, "message", "") or ""),
            github_client=github_client,
            agent=getattr(ctx.parsed, "agent", None),
            preset=getattr(ctx.parsed, "preset", None),
            dry_run=dry_run,
            running_label=running_label,
        )
    except HandoffError as exc:
        raise CliError(
            str(exc),
            code=_exit_code_for_handoff_error(exc.code_kind),
            suggestion=exc.suggestion,
        ) from exc

    if output_format == OUTPUT_FORMAT_JSON:
        emit_json(result.to_dict())
    else:
        action_label = "Dry-run handoff preview" if result.dry_run else "Handoff recorded"
        console.print(
            f"[green]{action_label}[/] for Issue #{result.issue_number} "
            f"(id={result.handoff_id}, effective_at={result.effective_at})"
        )
        if result.active_claim is not None:
            console.print(
                f"Active claim: host={result.active_claim.host} "
                f"pid={result.active_claim.pid} — current run is not interrupted; "
                "instruction will be applied at the next handoff."
            )
    return int(ExitCode.DRY_RUN_OK) if result.dry_run else 0


__all__ = ["run_handoff_command"]
