"""为本轮返工保留脱敏后的命令诊断，公开记录仍使用原有格式。"""

from __future__ import annotations

import re

from backend.core.shared.security.visible_text import redact_sensitive_values

_DIAGNOSTIC = re.compile(
    r"(?i)\b(?:assert(?:ion(?:error)?)?|expected|actual|received|expected_result|"
    r"input|requirement|rule|timeout|timed out|\w*error|failed|failure)\b"
    r"|预期|实际|输入|断言|需求|规则|超时|失败|(?m:^[+-] )"
)
_OPTION = re.compile(
    r"""(?i)(--[\w-]*(?:token|password|secret|api[-_]?key)\s+)(?:"[^"]*"|'[^']*'|\S+)"""
)
_GAP = "\n[... truncated ...]\n"


def safe_diagnostic(text: str) -> str:
    """在截取任何片段之前遮盖日志和命令参数中的凭据。"""
    return redact_sensitive_values(_OPTION.sub(r"\1[REDACTED]", text))


def select_diagnostic_output(output: str, *, limit: int) -> str:
    """保留诊断附近原文和末尾上下文，片段按原始顺序排列。"""
    safe = safe_diagnostic(output)
    if len(safe) <= limit:
        return safe

    # 以字符位置为锚点，单行超长的输入也不能挤掉后面的断言。
    # 每类只保留首次出现的位置，重复的进度提示不会占满预算。
    anchors: dict[str, int] = {}
    for match in _DIAGNOSTIC.finditer(safe):
        keyword = match.group().lower()
        if keyword.endswith("error") and keyword != "assertionerror":
            keyword = "error"
        anchors.setdefault(keyword, match.start())
    if not anchors:
        anchors["head"] = 0

    width = (limit * 3 // 4) // len(anchors) - len(_GAP)
    if width <= 0:
        return safe[:limit]
    spans = []
    for position in sorted(anchors.values()):
        start = max(0, position - width // 2)
        end = min(len(safe), start + width)
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))

    prefix = _GAP if spans[0][0] else ""
    excerpt = prefix + _GAP.join(safe[start:end] for start, end in spans)
    tail_start = len(safe) - (limit - len(excerpt) - len(_GAP))
    if tail_start <= spans[-1][1]:
        return excerpt + safe[spans[-1][1] :]
    return excerpt + _GAP + safe[tail_start:]
