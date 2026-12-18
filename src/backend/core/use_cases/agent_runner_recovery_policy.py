"""Agent Runner 故障策略的用例层兼容导出。"""

from backend.core.shared.models.runner_recovery_policy import classify_recovery_failure

__all__ = ["classify_recovery_failure", "has_cause"]


def has_cause(
    exc: BaseException, expected: type[BaseException] | tuple[type[BaseException], ...]
) -> bool:
    """沿 cause 链查找被业务异常包住的原始失败。"""
    current: BaseException | None = exc
    for _ in range(8):
        if current is None:
            return False
        if isinstance(current, expected):
            return True
        current = current.__cause__
    return False
