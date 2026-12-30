"""在本机展示或复用可见文本前遮盖常见凭据。"""

import re

_SECRET_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)(?<![a-z0-9_.-])['\"]?([a-z0-9_.-]*(?:api[_-]?key|access[_-]?token|refresh[_-]?token|"
    r"authorization|token|password|passwd|secret|private[_-]?key)[a-z0-9_.-]*)['\"]?"
    r"(\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;。，；]+)"
)
_BEARER_CREDENTIAL_PATTERN = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_COMMON_TOKEN_PATTERN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{16,}|"
    r"github_pat_[A-Za-z0-9_]{16,}|AIza[A-Za-z0-9_-]{30,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b"
)
_PRIVATE_KEY_BLOCK_PATTERN = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+?-----END [A-Z ]*PRIVATE KEY-----"
)


def redact_sensitive_values(source_text: str) -> str:
    """清除常见凭据，保留多行原文格式。

    Args:
        source_text: 待展示的文本。

    Returns:
        已遮盖已知密钥形态的文本。
    """
    source_text = _PRIVATE_KEY_BLOCK_PATTERN.sub("[REDACTED PRIVATE KEY]", source_text)
    source_text = _BEARER_CREDENTIAL_PATTERN.sub(r"\1 [REDACTED]", source_text)
    source_text = _SECRET_ASSIGNMENT_PATTERN.sub(r"\1\2[REDACTED]", source_text)
    return _COMMON_TOKEN_PATTERN.sub("[REDACTED]", source_text)
