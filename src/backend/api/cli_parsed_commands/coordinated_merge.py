"""协调合并计划的 CLI 只读适配。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path

from backend.api.cli_console import console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.shared.interfaces.coordinated_merge_drafts import CoordinatedMergeDraft
from backend.core.use_cases.agent_runner_factory import resolve_repository_targets
from backend.core.use_cases.coordinated_merge_factory import (
    create_coordinated_draft_store,
    create_coordinated_preview_client,
)
from backend.core.use_cases.coordinated_merge_preview import (
    CoordinatedPlanInput,
    CoordinatedPreviewRequest,
    parse_coordinated_plan,
    preview_coordinated_merge,
)
from backend.core.use_cases.coordinated_merge_recheck import (
    compare_coordinated_previews,
    plan_from_preview,
)


def _remote_observation_text(member: dict[str, object]) -> str:
    """展示托管端观察，绝不把已有合入归因于本地草稿。"""
    observation = member.get("remote_observation")
    if not isinstance(observation, dict):
        return "remote state unknown"
    state = observation.get("state")
    if not isinstance(state, str):
        return "remote state unknown"
    if state in {"merged", "merged_other_target"}:
        return (
            f"remote {state} into {ascii(observation.get('target_branch'))} "
            f"at {observation.get('merge_sha')} (attribution unverified)"
        )
    if state in {"open", "closed_unmerged"}:
        return f"remote {state}"
    return "remote state unknown"


def _collect_preview(ctx: ParsedCommandContext, plan: CoordinatedPlanInput) -> dict[str, object]:
    """按当前注册表重建只读客户端，逐仓获取预览。"""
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
    return preview_coordinated_merge(
        CoordinatedPreviewRequest(plan, repositories, clients, resolution_errors)
    )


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
    preview = _collect_preview(ctx, plan)
    if getattr(ctx.parsed, "save", False):
        store = create_coordinated_draft_store(ctx.runner_settings.console.history_db_path)
        draft = store.create_draft(preview)
        preview["draft_id"] = draft.draft_id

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
            console.print(f"   {_remote_observation_text(member)}", markup=False)
        for blocker in preview["group_blockers"]:
            console.print(f"Plan blocked: {blocker}", markup=False)
        console.print(
            f"Compatibility (operator statement): {preview['compatibility']}", markup=False
        )
        console.print(f"Plan digest: {preview['digest']}", markup=False)
        if "draft_id" in preview:
            console.print(f"Local draft: {preview['draft_id']} (not approved)", markup=False)
        console.print(str(preview["impact"]), markup=False)

    emit(preview, fmt=ctx.output_format, human_renderer=render_human)
    return 0


def _requested_draft(ctx: ParsedCommandContext) -> CoordinatedMergeDraft:
    """读取明确编号的本机草稿，未知编号不创建数据库。"""
    draft_id = ctx.parsed.draft_id
    if not isinstance(draft_id, str) or re.fullmatch(r"[0-9a-f]{32}", draft_id) is None:
        raise CliError("Invalid local draft identifier.", code=ExitCode.USAGE)
    store = create_coordinated_draft_store(
        ctx.runner_settings.console.history_db_path, read_only=True
    )
    try:
        draft = store.get_draft(draft_id)
    except FileNotFoundError:
        draft = None
    if draft is None:
        raise CliError("Local coordinated draft not found.", code=ExitCode.NOT_FOUND)
    return draft


def _emit_draft(
    ctx: ParsedCommandContext,
    draft: CoordinatedMergeDraft,
    current: dict[str, object] | None = None,
) -> None:
    """输出历史快照，明确区分草稿状态和当前远端状态。"""
    result = asdict(draft)
    result["refresh_attempted"] = current is not None
    result["approved"] = False
    result["execution_ready"] = False
    result["guidance"] = (
        "A draft is not an approval; obtain authorization before any future execution. "
        "This draft holds no reservations and cannot merge."
    )
    if current is not None:
        result["current_preview"] = current
        result["comparison"] = compare_coordinated_previews(draft.preview, current)

    def render_human() -> None:
        console.print(f"Local coordinated draft {draft.draft_id}: {draft.state}", markup=False)
        if current is None:
            console.print("Saved snapshot; remote state has not been refreshed.", markup=False)
        else:
            console.print("Saved snapshot compared with a new read-only preview.", markup=False)
        current_members = (
            {member["repo_id"]: member for member in current.get("members", [])}
            if current is not None
            else {}
        )
        for position, member in enumerate(draft.preview.get("members", []), start=1):
            observed = current_members.get(member["repo_id"], {}) if current is not None else member
            console.print(
                f"{position}. {member['repo_id']} Issue #{member['issue']} "
                f"PR #{member['pr']} → {member['base']}: draft not executed; "
                f"{_remote_observation_text(observed)}",
                markup=False,
            )
        if current is not None:
            comparison = result["comparison"]
            for change in comparison["members"]:
                console.print(
                    f"Changed {change['repo_id']}: {', '.join(change['changed_fields']) or 'blockers'}",
                    markup=False,
                )
                for blocker in change["blockers_added"]:
                    console.print(f"   newly blocked: {blocker}", markup=False)
                for blocker in change["blockers_cleared"]:
                    console.print(f"   no longer observed: {blocker}", markup=False)
            for blocker in comparison["group_blockers_added"]:
                console.print(f"Plan newly blocked: {blocker}", markup=False)
            for blocker in comparison["group_blockers_cleared"]:
                console.print(f"Plan no longer reports: {blocker}", markup=False)
            if not comparison["tracked_fields_changed"]:
                console.print("No tracked observations changed.", markup=False)
        console.print(result["guidance"], markup=False)

    emit(result, fmt=ctx.output_format, human_renderer=render_human)


def run_coordinated_merge_status(ctx: ParsedCommandContext) -> int:
    """读取本机草稿，并可显式比较当前只读预览。"""
    draft = _requested_draft(ctx)
    current = None
    if getattr(ctx.parsed, "refresh", False):
        current = _collect_preview(ctx, plan_from_preview(draft.preview))
    _emit_draft(ctx, draft, current)
    return 0


def run_coordinated_merge_cancel(ctx: ParsedCommandContext) -> int:
    """取消本机未执行草稿，已记录的预览和事件仍可读取。"""
    requested = _requested_draft(ctx)
    store = create_coordinated_draft_store(ctx.runner_settings.console.history_db_path)
    draft = store.cancel_draft(requested.draft_id)
    if draft is None:
        raise CliError("Local coordinated draft not found.", code=ExitCode.NOT_FOUND)
    _emit_draft(ctx, draft)
    return 0
