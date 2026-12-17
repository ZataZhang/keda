"""从调用账本定位本机会话，按需展示可见内容，不将原文写入账本。"""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from backend.core.shared.interfaces.runner_console import InvocationEventRecord
from backend.core.shared.models.agent_runner import RepositoryRunContext

from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.agent_invocation_tracing import (
    build_invocation_timeline,
    resolve_invocation_store,
)
from backend.core.use_cases.agent_runner_factory import (
    SessionWindow,
    load_fresh_agent_runner_settings,
    open_read_only_console_store,
    read_kimi_usage,
    read_visible_turn,
    resolve_repository_targets,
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


def load_invocation_content(
    repo_id: str, issue_number: int, invocation_id: str
) -> dict[str, object]:
    """只读取由本机调用事件和该仓库工作树共同确认的单轮消息。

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
    if not row.finished_at:
        return {"notice": "尚未记录调用结束，结束后可查看本轮会话。"}
    if not row.started_at or not row.session_id:
        return {"notice": "缺少调用开始时间或会话 ID，无法定位本轮会话。"}
    try:
        contexts = resolve_repository_targets(settings, repo_id=repo_id)
        executor = row.executor
        if executor not in {"kimi", "grok"}:
            specs = [ctx.config.agents.get(executor) for ctx in contexts if ctx.repo_id == repo_id]
            profile = specs[0].profiles.get("run") if len(specs) == 1 and specs[0] else None
            if not profile or profile.output_protocol != "codex-json-lines":
                return {"notice": "该执行器尚不支持读取本机会话，可查看本次日志。"}
            executor = "codex"
        workspaces = _workspaces(repo_id, issue_number, contexts=contexts)
        window = SessionWindow(
            executor,
            row.session_id,
            datetime.fromisoformat(row.started_at).timestamp(),
            datetime.fromisoformat(row.finished_at).timestamp(),
        )
    except (ValueError, OSError):
        return {"notice": "无法确认仓库或调用时间范围。"}
    for workspace in workspaces:
        turn = read_visible_turn(workspace, window)
        if turn is None:
            continue
        return {
            "prompt": _visible(turn.prompt, 120_000),
            "reply": _visible(turn.reply, 120_000),
            "tool_count": len(turn.tools),
            "tools": [
                {"name": _visible(name, 100), "arguments": _visible(arguments, 2000)}
                for name, arguments in turn.tools[:300]
            ],
        }
    return {"notice": "未找到能与本次调用唯一匹配的本机会话记录。"}
