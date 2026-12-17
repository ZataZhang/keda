"""按 invocation_id 读写本机脱敏调用内容旁路文件，不将原文写入 SQLite 账本。"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

_logger = logging.getLogger(__name__)

#: 旁路内容目录名（与 console.db 同级，测试环境天然随 db_path 隔离）。
SIDECAR_DIR_NAME = "invocation-content"

#: 单个文本字段写入上限（与前端可见裁剪上限对齐）。
MAX_SIDECAR_TEXT_CHARS = 120_000
#: 单次调用保留的工具调用明细条数上限。
MAX_SIDECAR_TOOL_COUNT = 300
#: 单个工具名与参数摘要的字符上限。
MAX_SIDECAR_TOOL_NAME_CHARS = 100
MAX_SIDECAR_TOOL_ARG_CHARS = 2_000
#: 读取旁路文件时的字节上限，防止异常大文件拖慢读取。
MAX_SIDECAR_FILE_BYTES = 1_048_576
#: 本地旁路目录保留文件数与最长期限（超限时按修改时间淘汰最旧文件）。
MAX_SIDECAR_FILES = 1_000
MAX_SIDECAR_AGE_SECONDS = 30 * 86_400

_INVOCATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


@dataclass(frozen=True)
class InvocationSidecarContent:
    """单次 Agent 调用的本机脱敏旁路内容。

    Attributes:
        prompt: 实际发给执行器的脱敏提示词。
        reply: 执行器返回的脱敏最终回复。
        tools: 采集到的工具调用摘要列表，每项为 ``(工具名, 参数摘要)``。
        tool_count: 观察到的工具调用总次数（可能大于 ``len(tools)``）。
        finished: 本次调用是否已进入结束写入阶段。
    """

    prompt: str = ""
    reply: str = ""
    tools: tuple[tuple[str, str], ...] = ()
    tool_count: int = 0
    finished: bool = False


def validate_invocation_id(invocation_id: str) -> bool:
    """校验调用标识是否可安全映射为单层文件名。

    写入点与消费点共用本函数，拒绝路径分隔符、上级目录段与空串。

    Args:
        invocation_id: 待校验的调用标识。

    Returns:
        合法返回 ``True``，否则返回 ``False``。
    """
    if not isinstance(invocation_id, str):
        return False
    return bool(_INVOCATION_ID_PATTERN.fullmatch(invocation_id)) and ".." not in invocation_id


def resolve_sidecar_root(store_or_db_path: object | None) -> Path | None:
    """从账本对象或数据库路径推导本机旁路内容目录。

    仅对持有真实文件路径的存储启用；内存替身存储返回 ``None``，不产生磁盘副作用。

    Args:
        store_or_db_path: 账本实例（具备 ``db_path`` 属性）或数据库路径。

    Returns:
        旁路目录路径；无法确定物理存储根目录时返回 ``None``。
    """
    raw_db_path: object | None
    if isinstance(store_or_db_path, (Path, str)):
        raw_db_path = store_or_db_path
    else:
        raw_db_path = getattr(store_or_db_path, "db_path", None)
    if not isinstance(raw_db_path, (Path, str)) or not str(raw_db_path).strip():
        return None
    db_path = Path(raw_db_path).expanduser()
    return db_path.parent / SIDECAR_DIR_NAME


def _resolve_sidecar_file(sidecar_root: Path, invocation_id: str) -> Path | None:
    """解析受限于旁路根目录的目标文件路径，拒绝软链接与目录穿越。"""
    if not validate_invocation_id(invocation_id):
        return None
    if sidecar_root.is_symlink():
        return None
    resolved_root = sidecar_root.resolve()
    candidate_path = sidecar_root / f"{invocation_id}.json"
    if candidate_path.is_symlink():
        return None
    resolved_candidate = candidate_path.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        return None
    return resolved_candidate


def _truncate_text(raw_text: str, limit: int) -> str:
    """按字符上限截断文本并保留清晰后缀。"""
    if len(raw_text) <= limit:
        return raw_text
    return raw_text[:limit] + "\n…（已截断）"


def read_invocation_sidecar(
    sidecar_root: Path | None,
    invocation_id: str,
) -> InvocationSidecarContent | None:
    """只读加载单次调用的本机旁路内容。

    Args:
        sidecar_root: 旁路目录路径；为 ``None`` 时直接返回 ``None``。
        invocation_id: 调用唯一标识。

    Returns:
        解析成功时返回 :class:`InvocationSidecarContent`；文件缺失、超限、
        软链接或结构损坏时返回 ``None``。
    """
    if sidecar_root is None or not sidecar_root.is_dir():
        return None
    try:
        sidecar_path = _resolve_sidecar_file(sidecar_root, invocation_id)
        if sidecar_path is None or not sidecar_path.is_file():
            return None
        if sidecar_path.stat().st_size > MAX_SIDECAR_FILE_BYTES:
            return None
        raw_payload = json.loads(sidecar_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(raw_payload, dict):
        return None
    prompt_text = raw_payload.get("prompt")
    reply_text = raw_payload.get("reply")
    raw_tools = raw_payload.get("tools")
    raw_tool_count = raw_payload.get("tool_count")
    finished_flag = raw_payload.get("finished")
    parsed_tools: list[tuple[str, str]] = []
    if isinstance(raw_tools, list):
        for tool_entry in raw_tools[:MAX_SIDECAR_TOOL_COUNT]:
            if not isinstance(tool_entry, dict):
                continue
            tool_name = tool_entry.get("name")
            tool_arguments = tool_entry.get("arguments")
            if isinstance(tool_name, str) and isinstance(tool_arguments, str):
                parsed_tools.append((tool_name, tool_arguments))
    normalized_tool_count = (
        raw_tool_count
        if type(raw_tool_count) is int and raw_tool_count >= len(parsed_tools)
        else len(parsed_tools)
    )
    return InvocationSidecarContent(
        prompt=prompt_text if isinstance(prompt_text, str) else "",
        reply=reply_text if isinstance(reply_text, str) else "",
        tools=tuple(parsed_tools),
        tool_count=normalized_tool_count,
        finished=bool(finished_flag),
    )


def write_invocation_sidecar(
    sidecar_root: Path | None,
    invocation_id: str,
    content: InvocationSidecarContent,
) -> bool:
    """原子写入单次调用的本机脱敏旁路内容（旁路降级，绝不抛异常）。

    Args:
        sidecar_root: 旁路目录路径；为 ``None`` 时直接空转返回 ``False``。
        invocation_id: 调用唯一标识。
        content: 已完成脱敏的调用内容快照。

    Returns:
        成功落盘返回 ``True``，跳过或失败返回 ``False``。
    """
    if sidecar_root is None or not validate_invocation_id(invocation_id):
        return False
    temp_path: Path | None = None
    try:
        if sidecar_root.is_symlink():
            return False
        sidecar_root.mkdir(parents=True, exist_ok=True)
        target_path = _resolve_sidecar_file(sidecar_root, invocation_id)
        if target_path is None:
            return False
        clipped_tools = [
            {
                "name": _truncate_text(tool_name, MAX_SIDECAR_TOOL_NAME_CHARS),
                "arguments": _truncate_text(tool_arguments, MAX_SIDECAR_TOOL_ARG_CHARS),
            }
            for tool_name, tool_arguments in content.tools[:MAX_SIDECAR_TOOL_COUNT]
        ]
        payload = {
            "version": 1,
            "invocation_id": invocation_id,
            "prompt": _truncate_text(content.prompt, MAX_SIDECAR_TEXT_CHARS),
            "reply": _truncate_text(content.reply, MAX_SIDECAR_TEXT_CHARS),
            "tool_count": max(content.tool_count, len(clipped_tools)),
            "tools": clipped_tools,
            "finished": content.finished,
        }
        serialized = json.dumps(payload, ensure_ascii=False)
        fd, raw_temp = tempfile.mkstemp(
            prefix=f".{invocation_id}.",
            suffix=".tmp",
            dir=str(target_path.parent),
        )
        temp_path = Path(raw_temp)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(serialized)
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        os.replace(temp_path, target_path)
        temp_path = None
        if content.finished:
            _prune_stale_sidecars(sidecar_root)
        return True
    except (OSError, ValueError, TypeError) as exc:
        _logger.debug("Invocation sidecar write skipped for %s: %s", invocation_id, exc)
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def _prune_stale_sidecars(sidecar_root: Path) -> None:
    """按期限与文件数上限清理最旧的旁路文件，避免长期运行无限增长。"""
    try:
        entries: list[tuple[float, Path]] = []
        cutoff = time.time() - MAX_SIDECAR_AGE_SECONDS
        for candidate in sidecar_root.glob("*.json"):
            if candidate.is_symlink() or not candidate.is_file():
                continue
            mtime = candidate.stat().st_mtime
            if mtime < cutoff:
                candidate.unlink(missing_ok=True)
                continue
            entries.append((mtime, candidate))
        overflow = len(entries) - MAX_SIDECAR_FILES
        if overflow <= 0:
            return
        entries.sort(key=lambda pair: pair[0])
        for _, stale_path in entries[:overflow]:
            stale_path.unlink(missing_ok=True)
    except OSError:
        return


def _serialize_tool_arguments(raw_arguments: object) -> str:
    """将工具参数对象序列化为可读且有上限的字符串。"""
    if isinstance(raw_arguments, str):
        return _truncate_text(raw_arguments, MAX_SIDECAR_TOOL_ARG_CHARS)
    if raw_arguments is None:
        return ""
    try:
        serialized = json.dumps(raw_arguments, ensure_ascii=False)
    except (TypeError, ValueError):
        serialized = str(raw_arguments)
    return _truncate_text(serialized, MAX_SIDECAR_TOOL_ARG_CHARS)


def _extract_completed_item_observation(
    item_payload: dict[str, object],
) -> tuple[str | None, list[tuple[str, str]]]:
    """从 Codex / mcode 的 ``item.completed`` 载荷提取回复与工具调用。"""
    item_type = item_payload.get("type")
    if item_type == "agent_message":
        text_value = item_payload.get("text")
        if not isinstance(text_value, str):
            text_value = item_payload.get("content")
        return (text_value if isinstance(text_value, str) and text_value else None), []
    if item_type == "command_execution":
        command_text = item_payload.get("command")
        return None, [("command_execution", _serialize_tool_arguments(command_text))]
    if item_type == "mcp_tool_call":
        tool_name = str(item_payload.get("tool") or item_payload.get("name") or "mcp_tool_call")
        return None, [(tool_name, _serialize_tool_arguments(item_payload.get("arguments")))]
    if item_type == "web_search":
        return None, [("web_search", _serialize_tool_arguments(item_payload.get("query")))]
    if item_type == "tool_call":
        tool_call = item_payload.get("toolCall")
        if isinstance(tool_call, dict):
            tool_name = str(tool_call.get("name") or "tool")
            return None, [(tool_name, _serialize_tool_arguments(tool_call.get("input")))]
    return None, []


def _extract_claude_assistant_observation(
    event_payload: dict[str, object],
) -> tuple[str | None, list[tuple[str, str]]]:
    """从 Claude ``assistant`` 事件提取可见文本与 ``tool_use`` 调用。"""
    message_payload = event_payload.get("message")
    if not isinstance(message_payload, dict):
        return None, []
    content_blocks = message_payload.get("content")
    if not isinstance(content_blocks, list):
        return None, []
    text_parts: list[str] = []
    tools: list[tuple[str, str]] = []
    for content_block in content_blocks:
        if not isinstance(content_block, dict):
            continue
        block_type = content_block.get("type")
        if block_type == "text":
            block_text = content_block.get("text")
            if isinstance(block_text, str) and block_text:
                text_parts.append(block_text)
        elif block_type == "tool_use":
            tool_name = str(content_block.get("name") or "tool")
            tools.append((tool_name, _serialize_tool_arguments(content_block.get("input"))))
    reply_text = "\n".join(text_parts) if text_parts else None
    return reply_text, tools


def extract_stream_content_observation(
    line: str,
) -> tuple[str | None, list[tuple[str, str]]]:
    """从结构化 JSONL 单行输出旁路提取回复文本与工具调用。

    兼容 ``claude-stream-json``、``codex-json-lines``、``mcode-json-lines``、
    ``dsh-json-lines``、``opencode-json-lines`` 与 ``pi-json-lines``。
    非 JSON 行或未知事件静默返回 ``(None, [])``。

    Args:
        line: 子进程的原始单行输出。

    Returns:
        ``(reply_text, tools)``；其中 ``reply_text`` 非空表示观察到较新的可见回复，
        ``tools`` 为本行新增的工具调用摘要列表。
    """
    stripped = line.strip()
    if not stripped.startswith("{"):
        return None, []
    try:
        event_payload = json.loads(stripped)
    except json.JSONDecodeError:
        return None, []
    if not isinstance(event_payload, dict):
        return None, []
    event_type = event_payload.get("type")
    if event_type == "item.completed":
        completed_item = event_payload.get("item")
        if isinstance(completed_item, dict):
            return _extract_completed_item_observation(completed_item)
        return None, []
    if event_type == "assistant":
        return _extract_claude_assistant_observation(event_payload)
    if event_type == "result":
        result_text = event_payload.get("result")
        return (result_text if isinstance(result_text, str) and result_text else None), []
    if event_type in ("final", "text"):
        message_text = event_payload.get("text")
        return (message_text if isinstance(message_text, str) and message_text else None), []
    if event_type == "tool_call":
        tool_name = str(event_payload.get("tool") or event_payload.get("name") or "tool")
        return None, [(tool_name, _serialize_tool_arguments(event_payload.get("input")))]
    if event_type == "tool_execution_start":
        tool_name = str(event_payload.get("tool") or event_payload.get("name") or "tool")
        raw_input = event_payload.get("args")
        if raw_input is None:
            raw_input = event_payload.get("input")
        return None, [(tool_name, _serialize_tool_arguments(raw_input))]
    part = event_payload.get("part")
    part_payload = part if isinstance(part, dict) else {}
    part_type = part_payload.get("type")
    if part_type == "text":
        part_text = part_payload.get("text")
        return (part_text if isinstance(part_text, str) and part_text else None), []
    if event_type in ("tool", "tool_use") or part_type == "tool":
        tool_name = str(part_payload.get("tool") or event_payload.get("tool") or "tool")
        state = part_payload.get("state")
        state_payload = state if isinstance(state, dict) else {}
        raw_input = state_payload.get("input")
        if raw_input is None:
            raw_input = state_payload.get("title")
        return None, [(tool_name, _serialize_tool_arguments(raw_input))]
    return None, []


__all__ = [
    "InvocationSidecarContent",
    "MAX_SIDECAR_AGE_SECONDS",
    "MAX_SIDECAR_FILE_BYTES",
    "MAX_SIDECAR_FILES",
    "MAX_SIDECAR_TEXT_CHARS",
    "MAX_SIDECAR_TOOL_ARG_CHARS",
    "MAX_SIDECAR_TOOL_COUNT",
    "MAX_SIDECAR_TOOL_NAME_CHARS",
    "SIDECAR_DIR_NAME",
    "extract_stream_content_observation",
    "read_invocation_sidecar",
    "resolve_sidecar_root",
    "validate_invocation_id",
    "write_invocation_sidecar",
]
