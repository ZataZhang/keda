"""只读解析本机执行器的单轮公开消息，不复制会话文件或读取思考片段。"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from backend.infrastructure.agent_usage_rules import MAX_BYTES, parse_usage, usage_template

_UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"


@dataclass(frozen=True)
class SessionWindow:
    """由调用账本确认的执行器会话及闭合时间范围。"""

    executor: str
    session: str
    start: float
    end: float


@dataclass
class VisibleTurn:
    """一轮任务的提示词、最终回复和工具名、参数。"""

    prompt: str
    reply: str
    tools: list[tuple[str, str]]


def _check_session_path(root: Path, path: Path) -> None:
    """拒绝链接跳转、非文件和会话目录外的路径。"""
    if (
        root.is_symlink()
        or not path.is_file()
        or path.resolve() != path
        or not path.is_relative_to(root)
    ):
        raise ValueError("unsafe_or_missing_file")


def read_session_text(root: Path, path: Path) -> str:
    """拒绝链接跳转、非文件和超过读取预算的记录。"""
    _check_session_path(root, path)
    with path.open(encoding="utf-8") as stream:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("size_limit")
        text = stream.read(MAX_BYTES + 1)
        if len(text) > MAX_BYTES:
            raise ValueError("size_limit")
        return text


def _records(root: Path, path: Path) -> list[dict]:
    return [json.loads(line) for line in read_session_text(root, path).splitlines() if line.strip()]


def _text(message: dict) -> str:
    return "\n".join(part["text"] for part in message["content"] if part["type"] == "text")


def _kimi_wire(root: Path, workspace: Path, window: SessionWindow) -> Path | None:
    if not re.fullmatch("session_" + _UUID, window.session):
        return None
    matches = list(root.glob("*/" + window.session))
    if len(matches) != 1:
        return None
    folder = matches[0]
    state = json.loads(read_session_text(root, folder / "state.json"))
    if state["id"] != window.session or Path(state["cwd"]) != workspace:
        return None
    return folder / "agents/main/wire.jsonl"


@lru_cache(maxsize=128)
def _usage_summary(
    root: Path, wire: Path, window: SessionWindow, revision: tuple[int, int]
) -> tuple[str, int, dict[str, int]] | None:
    """仅缓存文件当前版本的计数，忽略上下文中重复出现的用量。"""
    summary = parse_usage(
        usage_template("kimi"), read_session_text(root, wire), (window.start, window.end)
    )
    totals = summary.report()["token_usage"]
    totals.pop("reasoning_tokens")
    totals.pop("total_tokens")
    return summary.model, summary.matched, totals


def read_kimi_usage(
    workspace: Path, window: SessionWindow
) -> tuple[str, int, dict[str, int]] | None:
    """汇总已结束调用的本机用量。

    Args:
        workspace: 已验证归属的工作树。
        window: 账本确认的会话和时间范围。

    Returns:
        单一模型名、记录数与用量；信息不全时返回空。
    """
    try:
        root = Path.home().resolve() / ".kimi-code/sessions"
        wire = _kimi_wire(root, workspace, window)
        if window.executor != "kimi" or not wire or wire.resolve() != wire:
            return None
        stat = wire.stat()
        return _usage_summary(root, wire, window, (stat.st_mtime_ns, stat.st_size))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        return None


def _kimi(root: Path, workspace: Path, window: SessionWindow) -> VisibleTurn | None:
    wire = _kimi_wire(root, workspace, window)
    if not wire:
        return None
    messages = [
        record["message"]["message"]
        for record in _records(root, wire)
        if record["type"] == "agent.message.appended"
        and window.start <= record["time"] / 1000 <= window.end
    ]
    if (
        not messages
        or messages[0]["role"] != "user"
        or any(m["role"] == "user" for m in messages[1:])
    ):
        return None
    tools = [
        (call["name"], call["arguments"])
        for message in messages
        if message["role"] == "assistant"
        for call in message.get("toolCalls", [])
    ]
    last = messages[-1]
    reply = _text(last) if last["role"] == "assistant" and not last.get("toolCalls") else ""
    return VisibleTurn(_text(messages[0]), reply, tools)


def _grok(root: Path, workspace: Path, window: SessionWindow) -> VisibleTurn | None:
    if not re.fullmatch(_UUID, window.session):
        return None
    history = root / "sessions" / quote(str(workspace), safe="") / "prompt_history.jsonl"
    entries = [
        record
        for record in _records(root, history)
        if record.get("session_id") == window.session and not record.get("is_bash")
    ]
    prompts = [
        record["prompt"]
        for record in entries
        if window.start <= datetime.fromisoformat(record["timestamp"]).timestamp() <= window.end
    ]
    if len(prompts) != 1 or not prompts[0].strip():
        return None
    turn = VisibleTurn(prompts[0], "", [])
    query = prompts[0].split()
    if sum(entry["prompt"].split() == query for entry in entries) != 1:
        return turn
    paths = list(
        (root / "agent-host/projects").glob(
            f"*/agent-transcripts/{window.session}/{window.session}.jsonl"
        )
    )
    if len(paths) != 1:
        return turn
    # 同一会话可被多次修复共用，压缩上下文后也可能重放同一条用户消息。
    records = _records(root, paths[0])
    selected = False
    for record in records:
        message = record["message"]
        if record["role"] == "user":
            _, marker, body = _text(message).partition("<user_query>")
            selected = bool(marker and body.rpartition("</user_query>")[0].split() == query)
            continue
        if not selected or record["role"] != "assistant":
            continue
        parts = [part for part in message["content"] if part["type"] == "tool_use"]
        turn.tools.extend(
            (part["name"], json.dumps(part["input"], ensure_ascii=False)) for part in parts
        )
        turn.reply = "" if parts else _text(message)
    return turn


def _is_codex_injected_user_message(payload: dict, message_text: str) -> bool:
    """判断 Codex 会话里的 user 消息是否为框架注入的指令或环境上下文。"""
    metadata = payload.get("internal_chat_message_metadata_passthrough")
    if isinstance(metadata, dict):
        content_kinds = metadata.get("content_item_kinds")
        if (
            isinstance(content_kinds, list)
            and content_kinds
            and all(isinstance(kind, str) for kind in content_kinds)
            and "user.text" not in content_kinds
        ):
            return True
    stripped_text = message_text.lstrip()
    return stripped_text.startswith("# AGENTS.md instructions for ") or stripped_text.startswith(
        "<environment_context>"
    )


def _codex(root: Path, workspace: Path, window: SessionWindow) -> VisibleTurn | None:
    """按调用窗口截取唯一完整回合。续跑文件跨多轮，不能直接取末尾回复。"""
    if not re.fullmatch(_UUID, window.session) or window.start >= window.end:
        return None
    matches = root.glob(f"????/??/??/rollout-*-{window.session}.jsonl")
    path = next(matches, None)
    if not path or next(matches, None) is not None:
        return None
    _check_session_path(root, path)
    turn_id = None
    complete = False
    confirmed = False
    prompt = None
    reply = ""
    tools: list[tuple[str, str]] = []
    # 限制全文件扫描量及单轮解析量。正在追加的后续轮次不属于本次读取。
    with path.open("rb") as stream:
        remaining = os.fstat(stream.fileno()).st_size
        if remaining > 4 * MAX_BYTES:
            return None
        budget = MAX_BYTES
        first = True
        while remaining:
            line = stream.readline(min(remaining, MAX_BYTES + 1))
            if not line or len(line) > MAX_BYTES:
                return None
            remaining -= len(line)
            try:
                record = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError:
                if not remaining and complete and not line.endswith(b"\n"):
                    break
                raise
            category, payload = record["type"], record["payload"]
            if category == "session_meta":
                if (
                    not first
                    or payload["id"] != window.session
                    or Path(payload["cwd"]) != workspace
                ):
                    return None
                first = False
                continue
            if first:
                return None
            stamp = datetime.fromisoformat(record["timestamp"])
            if not stamp.tzinfo:
                return None
            if not window.start <= stamp.timestamp() <= window.end:
                continue
            budget -= len(line)
            if budget < 0:
                return None
            if category == "event_msg":
                if payload["type"] == "task_started":
                    if turn_id or not payload["turn_id"]:
                        return None
                    turn_id = payload["turn_id"]
                elif payload["type"] == "task_complete":
                    if not turn_id or complete or payload["turn_id"] != turn_id:
                        return None
                    complete = True
                    reply = payload.get("last_agent_message") or reply
            elif category == "turn_context":
                if (
                    not turn_id
                    or payload["turn_id"] != turn_id
                    or Path(payload["cwd"]) != workspace
                ):
                    return None
                confirmed = True
            # 首轮上下文之前的 user 消息是启动环境，不能当作实际任务提示词。
            elif category == "response_item" and confirmed and not complete:
                kind = payload["type"]
                if kind == "message" and payload["role"] == "user":
                    user_text = "\n".join(
                        part["text"] for part in payload["content"] if part["type"] == "input_text"
                    )
                    if _is_codex_injected_user_message(payload, user_text):
                        continue
                    if prompt is not None:
                        return None
                    prompt = user_text
                elif (
                    kind == "message"
                    and payload["role"] == "assistant"
                    and payload.get("phase") == "final_answer"
                ):
                    reply = "\n".join(
                        part["text"] for part in payload["content"] if part["type"] == "output_text"
                    )
                elif kind in {"function_call", "custom_tool_call"}:
                    tools.append(
                        (
                            payload["name"],
                            payload["arguments" if kind == "function_call" else "input"],
                        )
                    )
    if not confirmed or not complete or not prompt:
        return None
    return VisibleTurn(prompt, reply, tools)


def read_visible_turn(workspace: Path, window: SessionWindow) -> VisibleTurn | None:
    """只在受支持的本机会话目录中读取可唯一关联的调用。

    Args:
        workspace: 已验证归属的任务工作树。
        window: 账本中的会话和时间范围。

    Returns:
        可见消息；文件缺失、格式变化或归属不明时返回空。
    """
    try:
        home = Path.home().resolve()
        if window.executor == "kimi":
            return _kimi(home / ".kimi-code/sessions", workspace, window)
        if window.executor == "codex":
            root = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser() / "sessions"
            return _codex(root, workspace, window)
        if window.executor == "grok":
            return _grok(home / ".grok", workspace, window)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        OverflowError,
    ):
        return None
    return None
