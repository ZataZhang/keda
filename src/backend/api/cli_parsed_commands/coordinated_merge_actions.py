"""协调合并的批准、执行和远端状态 CLI 入口。"""

from __future__ import annotations

import re

from backend.api.cli_console import console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.api.cli_parsed_commands.coordinated_merge import _collect_preview, _requested_draft
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.use_cases.coordinated_merge_execution import (
    CoordinatedExecutionRequest,
    approve_coordinated_plan,
    cancel_coordinated_plan,
    coordinated_plan_status,
    execute_coordinated_plan,
    reconcile_coordinated_plan,
    recover_coordinated_draft,
)
from backend.core.use_cases.coordinated_merge_factory import create_coordinated_authority
from backend.core.use_cases.coordinated_merge_recheck import plan_from_preview


def run_coordinated_merge_action(ctx: ParsedCommandContext) -> int:
    """对本机草稿调用机器配置中的协调端，并输出脱敏状态。"""
    try:
        authority = create_coordinated_authority(ctx.runner_settings.coordinated_merge_authority)
        try:
            draft = _requested_draft(ctx)
        except CliError as exc:
            if exc.code != ExitCode.NOT_FOUND or ctx.parsed.command == "pr coordinate approve":
                raise
            draft = recover_coordinated_draft(authority, ctx.parsed.draft_id)
        request = CoordinatedExecutionRequest(
            draft=draft,
            refresh=lambda: _collect_preview(ctx, plan_from_preview(draft.preview)),
            authority=authority,
        )
        command = ctx.parsed.command
        if command == "pr coordinate approve":
            result = approve_coordinated_plan(request, ctx.parsed.digest)
        elif command in {"pr coordinate execute", "pr coordinate resume"}:
            result = execute_coordinated_plan(request, resume=command.endswith("resume"))
        elif command == "pr coordinate cancel":
            result = cancel_coordinated_plan(request)
        elif command == "pr coordinate reconcile":
            result = reconcile_coordinated_plan(request)
        else:
            result = coordinated_plan_status(request)
            previous_id = getattr(ctx.parsed, "previous_id", None)
            if previous_id:
                if (
                    re.fullmatch(r"[0-9a-f]{32}", previous_id) is None
                    or previous_id == draft.draft_id
                ):
                    raise ValueError(
                        "Previous plan identifier is invalid or duplicates the current plan."
                    )
                previous = recover_coordinated_draft(authority, previous_id)
                previous_request = CoordinatedExecutionRequest(previous, request.refresh, authority)
                result["previous_plan"] = coordinated_plan_status(previous_request)
                result["lineage_note"] = (
                    "Previous plan selected by the operator; association is not independently verified."
                )
    except (ValueError, CoordinationAuthorityError) as exc:
        raise CliError(str(exc), code=ExitCode.CONFLICT) from None

    def render_human() -> None:
        previous = result.get("previous_plan")
        if previous:
            console.print(
                f"Earlier plan {previous['plan_id']}: {previous['state']} (operator selected)",
                markup=False,
            )
            for step in previous["steps"]:
                console.print(
                    f"  {step['repo_id']} PR #{step['pr']}: {step['state']} "
                    f"merge={step.get('merge_sha') or '-'}",
                    markup=False,
                )
        console.print(f"Coordinated plan {result['plan_id']}: {result['state']}", markup=False)
        console.print(
            f"Approval {result['approval_id']} by {result['approved_by']}; "
            f"policy={result['policy_version']} digest={result['digest']}",
            markup=False,
        )
        for position, step in enumerate(result.get("steps", []), start=1):
            sha = (
                f" merge={step['merge_sha']} target={step['target_branch']} "
                f"attribution={step['attribution']}"
                if step.get("merge_sha")
                else ""
            )
            reason = f" reason={step['reason_code']}" if step.get("reason_code") else ""
            console.print(
                f"{position}. {step['repo_id']} Issue #{step['issue']} PR #{step['pr']} "
                f"→ {step['base']}: {step['state']}{sha}{reason}",
                markup=False,
            )
        console.print(
            str(result.get("guidance", "Approval is bound to this plan and policy.")), markup=False
        )

    emit(result, fmt=ctx.output_format, human_renderer=render_human)
    return (
        0
        if ctx.parsed.command in {"pr coordinate status", "pr coordinate reconcile"}
        or result["state"] in {"approved", "completed", "cancelled"}
        else int(ExitCode.CONFLICT)
    )
