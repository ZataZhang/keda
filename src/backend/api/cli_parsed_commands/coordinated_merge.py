"""协调合并计划的 CLI 只读适配。"""

from __future__ import annotations

import json
from pathlib import Path

from backend.api.cli_console import console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.use_cases.agent_runner_factory import resolve_repository_targets
from backend.core.use_cases.coordinated_merge_preview import (
    CoordinatedPreviewRequest,
    parse_coordinated_plan,
    preview_coordinated_merge,
)
from backend.core.use_cases.coordinated_merge_factory import create_coordinated_preview_client


def run_coordinated_merge_plan(ctx: ParsedCommandContext) -> int:
    """读取本地计划并逐仓展示预检事实，不执行任何托管写入。"""
    try:
        raw_plan = json.loads(Path(ctx.parsed.plan_file).read_text(encoding="utf-8"))
        plan = parse_coordinated_plan(raw_plan)
    except (OSError, ValueError, TypeError) as exc:
        raise CliError(
            f"Cannot read coordinated plan: {exc}",
            code=ExitCode.USAGE,
            suggestion="kc pr coordinate plan --help",
        ) from exc
    repositories = {}
    clients = {}
    resolution_errors = {}
    for member in plan.members:
        registry_entry = ctx.runner_settings.repositories.get(member.repo_id)
        if registry_entry is None:
            resolution_errors[member.repo_id] = "repository is not registered"
        elif not registry_entry.enabled:
            resolution_errors[member.repo_id] = "registered repository is disabled"
        elif registry_entry.platform != "github":
            resolution_errors[member.repo_id] = "registered repository is not GitHub"
        else:
            try:
                repository = resolve_repository_targets(
                    ctx.runner_settings, repo_id=member.repo_id
                )[0]
                client = create_coordinated_preview_client(repository.repo_path, ctx.process_runner)
                repositories[member.repo_id] = repository
                clients[member.repo_id] = client
            except Exception as exc:  # noqa: BLE001 - 仓库异常不应隐藏其他成员的状态。
                resolution_errors[member.repo_id] = (
                    f"repository could not be opened ({type(exc).__name__})"
                )
    preview = preview_coordinated_merge(
        CoordinatedPreviewRequest(plan, repositories, clients, resolution_errors)
    )

    def render_human() -> None:
        """保留成员顺序，逐项打印阻塞及不可逆影响。"""
        console.print("Coordinated merge plan (read only; no merge authorization)")
        for position, member in enumerate(preview["members"], start=1):
            console.print(
                f"{position}. {member['repo_id']} Issue #{member['issue']} "
                f"PR #{member['pr']} → {member['base']}",
                markup=False,
            )
            for blocker in member["blockers"]:
                console.print(f"   blocked: {blocker}", markup=False)
            console.print(
                f"   head={member.get('head', 'unknown')} base={member.get('base_head', 'unknown')}",
                markup=False,
            )
        for blocker in preview["group_blockers"]:
            console.print(f"Plan blocked: {blocker}", markup=False)
        console.print(
            f"Compatibility (operator statement): {preview['compatibility']}", markup=False
        )
        console.print(f"Plan digest: {preview['digest']}", markup=False)
        console.print(str(preview["impact"]), markup=False)

    emit(preview, fmt=ctx.output_format, human_renderer=render_human)
    return 0
