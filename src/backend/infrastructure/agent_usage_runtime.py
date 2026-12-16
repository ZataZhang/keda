"""在一次真实子进程调用周围冻结规则，隔离观测故障与业务结果。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import uuid4

import psutil

from backend.core.shared.interfaces.agent_runner import (
    AGENT_SESSION_ID_ATTR_NAME,
    AGENT_REPORTED_MODEL_ATTR_NAME,
)
from backend.core.shared.models import product_identity
from backend.core.shared.models.agent_runner import CommandResult
from backend.infrastructure.agent_session_content import read_session_text
from backend.infrastructure.agent_usage_rules import (
    MAX_BYTES,
    field_at,
    parse_usage,
    rule_digest,
    saved_rule,
)
from backend.infrastructure.file_lock import file_lock


# 结构化协议会把原始事件渲染成回复，须在渲染前旁路采集。
@dataclass
class _RawStream:
    lines: list[str] = field(default_factory=list)
    size: int = 0


_raw: ContextVar[_RawStream | None] = ContextVar("usage_stdout", default=None)


def capture_usage_line(line: str) -> None:
    """只收集原始 stdout，超限立即停止缓存。"""
    buffer = _raw.get()
    if buffer is None or buffer.size > MAX_BYTES:
        return
    buffer.size += len(line)
    if buffer.size > MAX_BYTES:
        buffer.lines.clear()
    else:
        buffer.lines.append(line)


def custom_usage_active() -> bool:
    """自定义采集需要独立的 stdout，避免 PTY 合并 stderr。"""
    return _raw.get() is not None


def _session_id(rule: dict, stdout: str, reported: str | None) -> str:
    ids = {reported} if reported else set()
    path = rule.get("session_id_field")
    if path:
        for line in stdout.splitlines():
            try:
                value = field_at(json.loads(line), path)
            except json.JSONDecodeError:
                continue
            if isinstance(value, str) and value:
                ids.add(value)
    if len(ids) != 1:
        raise ValueError("ambiguous_session" if ids else "missing_session")
    session_id = ids.pop()
    if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}", session_id):
        raise ValueError("invalid_session")
    return session_id


def _session_text(spec: dict, session_id: str, cwd: Path) -> str:
    root = Path(spec["root"]).expanduser()
    if root.resolve() != root or root.is_symlink():
        raise ValueError("unsafe_root")
    folder = root / session_id
    if spec["directory"].startswith("*/"):
        candidates = []
        deadline = time.monotonic() + 1
        for index, bucket in enumerate(root.iterdir()):
            if index >= 4096 or time.monotonic() > deadline:
                raise ValueError("scan_limit")
            if bucket.is_symlink() or bucket.resolve() != bucket:
                continue
            if (bucket / session_id).is_dir():
                candidates.append(bucket / session_id)
                if len(candidates) > 1:
                    raise ValueError("ambiguous_session")
        if not candidates:
            raise ValueError("missing_session")
        folder = candidates[0]
    state = json.loads(read_session_text(root, folder / spec["state"]))
    if field_at(state, spec["id_field"]) != session_id or field_at(state, spec["cwd_field"]) != str(
        cwd
    ):
        raise ValueError("identity_mismatch")
    return read_session_text(root, folder / spec["records"])


def _start_window(cwd: Path, root: str) -> Path:
    """同一来源和工作树并行时标记双方，避免用时间猜测归属。"""
    key = hashlib.sha256(
        os.fsencode(Path(root).expanduser().resolve()) + b"\0" + os.fsencode(cwd)
    ).hexdigest()
    folder = product_identity.state_home() / "usage-windows" / key
    marker = folder / f"{os.getpid()}-{uuid4().hex}.active"
    with file_lock(folder / "guard", timeout_seconds=1):
        conflict = False
        for other in folder.glob("*.active"):
            if not psutil.pid_exists(int(other.name.split("-")[0])):
                other.unlink(missing_ok=True)
                continue
            other.write_text("overlap", encoding="utf-8")
            conflict = True
        marker.write_text("overlap" if conflict else "active", encoding="utf-8")
    return marker


def _end_window(marker: Path) -> bool:
    with file_lock(marker.parent / "guard", timeout_seconds=1):
        try:
            return marker.read_text(encoding="utf-8") == "active"
        finally:
            marker.unlink(missing_ok=True)


def run_with_usage(agent: str, cwd: Path, invoke: Callable[[], CommandResult]) -> CommandResult:
    """执行一次调用，业务异常原样上抛，采集失败仅返回原因码。"""
    marker = None
    rule = None
    observation = {"status": "invalid_rule"}
    try:
        rule = saved_rule(agent)
        if rule and rule["source"] == "session_jsonl":
            marker = _start_window(cwd, rule["session"]["root"])
    except Exception:  # noqa: BLE001 - 旁路采集失败不得改变进程结果。
        rule = None
    else:
        if rule is None:
            return invoke()
    if rule:
        observation.update(source=rule["source"], digest=rule_digest(rule), status="interrupted")
    raw = _RawStream()
    token = _raw.set(raw)
    failure = None
    start = time.time()
    try:
        result = invoke()
    except subprocess.CalledProcessError as exc:
        failure = exc
        result = CommandResult(
            command=(),
            return_code=exc.returncode,
            stdout=exc.stdout if isinstance(exc.stdout, str) else "",
            stderr=exc.stderr if isinstance(exc.stderr, str) else "",
            session_id=getattr(exc, AGENT_SESSION_ID_ATTR_NAME, None),
            reported_model=getattr(exc, AGENT_REPORTED_MODEL_ATTR_NAME, None),
        )
    except Exception as exc:
        setattr(exc, "usage_observation", observation)
        raise
    finally:
        end = time.time()
        _raw.reset(token)
        if marker:
            try:
                if not _end_window(marker):
                    observation["status"] = "overlapping_calls"
                    rule = None
            except Exception:  # noqa: BLE001 - 旁路采集失败不得改变进程结果。
                observation["status"] = "window_unavailable"
                rule = None
    enriched = replace(result, token_usage=None, usage_observation=observation)
    if rule:
        try:
            if raw.size > MAX_BYTES:
                raise ValueError("size_limit")
            text = "".join(raw.lines) if raw.lines else result.stdout
            window = None
            session_id = result.session_id
            if rule["source"] == "session_jsonl":
                session_id = _session_id(rule, text, session_id)
                text = _session_text(rule["session"], session_id, cwd)
                window = (int(start * 1000) / 1000, end)
            summary = parse_usage(rule, text, window)
            if summary.model and result.reported_model and summary.model != result.reported_model:
                raise ValueError("model_conflict")
            observation.update(
                status="ok",
                matched=summary.matched,
                ignored=summary.ignored,
                missing=summary.missing,
            )
            enriched = replace(
                result,
                token_usage=summary.usage,
                reported_model=summary.model or result.reported_model,
                session_id=session_id,
                usage_observation=observation,
            )
        except ValueError as exc:
            reason = str(exc)
            observation["status"] = (
                reason if re.fullmatch("[a-z_]{1,48}", reason) else "invalid_record"
            )
        except Exception:  # noqa: BLE001 - 旁路采集失败不得改变进程结果。
            observation["status"] = "source_unavailable"
    if failure is not None:
        failure.usage_observation = observation
        failure.agent_token_usage = enriched.token_usage
        if enriched.reported_model:
            setattr(failure, AGENT_REPORTED_MODEL_ATTR_NAME, enriched.reported_model)
        raise failure
    return enriched
