"""Agent Runner 故障策略的用例层兼容导出。"""

from backend.core.shared.models.runner_recovery_policy import classify_recovery_failure

__all__ = ["classify_recovery_failure", "find_cause", "has_cause"]


def find_cause(
    exc: BaseException, expected: type[BaseException] | tuple[type[BaseException], ...]
) -> BaseException | None:
    """沿 cause 链查找被业务异常包住的原始失败。"""
    current: BaseException | None = exc
    for _ in range(8):
        if current is None:
            return None
        if isinstance(current, expected):
            return current
        current = current.__cause__
    return None


def has_cause(
    exc: BaseException, expected: type[BaseException] | tuple[type[BaseException], ...]
) -> bool:
    """判断异常链中是否存在指定的失败。"""
    return find_cause(exc, expected) is not None
