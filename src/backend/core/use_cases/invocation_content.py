"""从调用账本定位本机会话，按需展示可见内容，不将原文写入账本。"""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from backend.core.shared.interfaces.runner_console import InvocationEventRecord
from backend.core.shared.models.agent_runner import CommandResult, RepositoryRunContext

from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.agent_invocation_tracing import (
    build_invocation_timeline,
    resolve_invocation_store,
)
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.agent_runner_factory import (
    InvocationSidecarContent,
    SessionWindow,
    load_fresh_agent_runner_settings,
    open_read_only_console_store,
    read_invocation_sidecar,
    read_kimi_usage,
    read_visible_turn,
    resolve_repository_targets,
    resolve_sidecar_root,
    write_invocation_sidecar,
)
from backend.core.use_cases.issue_workspace import local_issue_worktree_paths


def _workspaces(
    repo_id: str, issue_number: int, *, contexts: Sequence[RepositoryRunContext] | None = None
) -> list[Path]:
    if contexts is None:
        contexts = resolve_repository_targets(load_fresh_agent_runner_settings(), repo_id=repo_id)
    return [
        workspace
        for context in contexts
        if context.repo_id == repo_id
        for workspace in local_issue_worktree_paths(context.repo_path, issue_number)
    ]


def _supplement_kimi_usage(event: InvocationEventRecord, detail: dict) -> None:
    """只补全本机已确认的调用，无可用记录时保留原账本。"""
    if not event.issue_number:
        return
    try:
        window = SessionWindow(
            "kimi",
            detail["session_id"],
            datetime.fromisoformat(detail["started_at"]).timestamp(),
            datetime.fromisoformat(detail["finished_at"]).timestamp(),
        )
        for workspace in _workspaces(event.repo_id, event.issue_number):
            summary = read_kimi_usage(workspace, window)
            if not summary:
                continue
            model, count, usage = summary
            if detail.get("reported_model") and detail["reported_model"] != model:
                return
            if not detail.get("reported_model"):
                detail.update(reported_model=model, model_source="kimi_session")
            detail.update(token_usage=usage.copy(), session_usage_count=count)
            return
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return


def _visible(text: str, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    if len(text) > 256_000:
        return "（内容超过安全读取上限，已省略）"
    clean = redact_sensitive_values(text)
    return clean if len(clean) <= limit else clean[:limit] + "\n…（已截断）"


def _format_visible_content(
    *,
    prompt: str,
    reply: str,
    tools: Sequence[tuple[str, str]],
    tool_count: int | None = None,
) -> dict[str, object]:
    """统一执行二次脱敏、截断与响应体装配。"""
    normalized_tools = [
        {"name": _visible(name, 100), "arguments": _visible(arguments, 2000)}
        for name, arguments in tools[:300]
    ]
    resolved_count = max(tool_count or 0, len(normalized_tools))
    return {
        "prompt": _visible(prompt, 120_000),
        "reply": _visible(reply, 120_000),
        "tool_count": resolved_count,
        "tools": normalized_tools,
    }


def record_invocation_prompt(
    store: object | None,
    invocation_id: str,
    prompt_text: str | None,
) -> None:
    """在进程调用开始时把脱敏提示词写入本机旁路文件（失败静默降级）。

    Args:
        store: 当前调用上下文关联的账本存储；无物理路径时自动跳过。
        invocation_id: 本次调用唯一标识。
        prompt_text: 实际下发给执行器的提示词原文。
    """
    if not prompt_text:
        return
    sidecar_root = resolve_sidecar_root(store)
    if sidecar_root is None:
        return
    write_invocation_sidecar(
        sidecar_root,
        invocation_id,
        InvocationSidecarContent(
            prompt=_visible(prompt_text, 120_000),
            finished=False,
        ),
    )


def record_invocation_result(
    store: object | None,
    invocation_id: str,
    *,
    prompt_text: str | None = None,
    result: CommandResult | None = None,
) -> None:
    """在进程调用结束时把脱敏回复与工具摘要写入本机旁路文件（失败静默降级）。

    Args:
        store: 当前调用上下文关联的账本存储；无物理路径时自动跳过。
        invocation_id: 本次调用唯一标识。
        prompt_text: 调用开始时的提示词；缺失时尽量保留既有旁路里的提示词。
        result: 命令执行结果；异常退出无结果时仅标记结束并保留提示词。
    """
    sidecar_root = resolve_sidecar_root(store)
    if sidecar_root is None:
        return
    existing = read_invocation_sidecar(sidecar_root, invocation_id)
    resolved_prompt = (
        _visible(prompt_text, 120_000)
        if prompt_text
        else (existing.prompt if existing is not None else "")
    )
    raw_reply = ""
    raw_tools: tuple[tuple[str, str], ...] = ()
    raw_tool_count = 0
    if result is not None:
        raw_reply = (
            result.observed_reply
            if isinstance(result.observed_reply, str) and result.observed_reply.strip()
            else extract_agent_response_text(result)
        )
        raw_tools = tuple(
            (_visible(name, 100), _visible(arguments, 2000))
            for name, arguments in result.observed_tools[:300]
        )
        raw_tool_count = max(result.observed_tool_count, len(raw_tools))
    if not resolved_prompt and not raw_reply and not raw_tools:
        return
    write_invocation_sidecar(
        sidecar_root,
        invocation_id,
        InvocationSidecarContent(
            prompt=resolved_prompt,
            reply=_visible(raw_reply, 120_000),
            tools=raw_tools,
            tool_count=raw_tool_count,
            finished=True,
        ),
    )


def _read_session_fallback(
    *,
    settings: object,
    repo_id: str,
    issue_number: int,
    row: object,
) -> tuple[object | None, str | None]:
    """从各执行器本机会话文件回退读取可见轮次（历史记录或 plain 执行器补全）。"""
    finished_at = getattr(row, "finished_at", None)
    started_at = getattr(row, "started_at", None)
    session_id = getattr(row, "session_id", None)
    executor = getattr(row, "executor", "")
    if not finished_at:
        return None, "尚未记录调用结束，结束后可查看本轮会话。"
    if not started_at or not session_id:
        return None, "缺少调用开始时间或会话 ID，无法定位本轮会话。"
    try:
        contexts = resolve_repository_targets(settings, repo_id=repo_id)  # type: ignore[arg-type]
        if executor not in {"kimi", "grok"}:
            specs = [ctx.config.agents.get(executor) for ctx in contexts if ctx.repo_id == repo_id]
            profile = specs[0].profiles.get("run") if len(specs) == 1 and specs[0] else None
            if not profile or profile.output_protocol != "codex-json-lines":
                return None, "该执行器尚不支持读取本机会话，可查看本次日志。"
            executor = "codex"
        workspaces = _workspaces(repo_id, issue_number, contexts=contexts)
        window = SessionWindow(
            executor,
            session_id,
            datetime.fromisoformat(started_at).timestamp(),
            datetime.fromisoformat(finished_at).timestamp(),
        )
    except (ValueError, OSError):
        return None, "无法确认仓库或调用时间范围。"
    for workspace in workspaces:
        turn = read_visible_turn(workspace, window)
        if turn is not None:
            return turn, None
    return None, "未找到能与本次调用唯一匹配的本机会话记录。"


def load_invocation_content(
    repo_id: str, issue_number: int, invocation_id: str
) -> dict[str, object]:
    """读取由本机调用账本确认的单轮可见消息（优先读 KC 旁路记录，缺失时回退本机会话）。

    Args:
        repo_id: 已注册仓库。
        issue_number: 任务工单号。
        invocation_id: 进程调用标识，客户端不能指定会话或文件路径。

    Returns:
        用户可见消息、工具调用或不可用原因。
    """
    settings = load_fresh_agent_runner_settings()
    store = resolve_invocation_store(open_read_only_console_store(settings.console.history_db_path))
    if not store:
        return {"notice": "本机调用账本不可用。"}
    events = store.list_issue_invocation_events(
        repo_id=repo_id, issue_number=issue_number, limit=5000
    )
    matched = [event for event in events if event.invocation_id == invocation_id]
    if len({event.run_id for event in matched}) != 1:
        return {"notice": "未找到唯一匹配的调用。"}
    rows = build_invocation_timeline(matched)
    if len(rows) != 1:
        return {"notice": "未找到完整的调用记录。"}
    row = rows[0]
    sidecar = read_invocation_sidecar(
        resolve_sidecar_root(settings.console.history_db_path),
        invocation_id,
    )
    if sidecar is not None and (sidecar.prompt or sidecar.reply or sidecar.tools):
        resolved_prompt = sidecar.prompt
        resolved_reply = sidecar.reply
        resolved_tools: Sequence[tuple[str, str]] = sidecar.tools
        resolved_tool_count = sidecar.tool_count
        if row.finished_at and (not resolved_reply or not resolved_tools):
            fallback_turn, _ = _read_session_fallback(
                settings=settings,
                repo_id=repo_id,
                issue_number=issue_number,
                row=row,
            )
            if fallback_turn is not None:
                if not resolved_reply:
                    resolved_reply = fallback_turn.reply
                if not resolved_tools and fallback_turn.tools:
                    resolved_tools = fallback_turn.tools
                    resolved_tool_count = len(fallback_turn.tools)
        return _format_visible_content(
            prompt=resolved_prompt,
            reply=resolved_reply,
            tools=resolved_tools,
            tool_count=resolved_tool_count,
        )
    fallback_turn, notice = _read_session_fallback(
        settings=settings,
        repo_id=repo_id,
        issue_number=issue_number,
        row=row,
    )
    if fallback_turn is None:
        return {"notice": notice or "未找到能与本次调用唯一匹配的本机会话记录。"}
    return _format_visible_content(
        prompt=fallback_turn.prompt,
        reply=fallback_turn.reply,
        tools=fallback_turn.tools,
    )
