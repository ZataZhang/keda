"""Agent Runner 故障策略的用例层兼容导出。"""

import math
from datetime import datetime, timedelta

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.runner_recovery import RecoveryFailureCategory
from backend.core.shared.models.runner_recovery_policy import classify_recovery_failure

__all__ = ["classify_recovery_failure", "find_cause", "has_cause"]


def _recovery_schedule(
    *,
    category: RecoveryFailureCategory,
    occurred_at: datetime,
    previous_attempts: int,
    github_client: IGitHubClient,
) -> tuple[datetime | None, datetime | None]:
    """同时返回下次调度和明确的限流解除时间，普通退避仍占用恢复预算。"""
    if category not in {
        RecoveryFailureCategory.TRANSIENT_NETWORK,
        RecoveryFailureCategory.RATE_LIMITED,
        RecoveryFailureCategory.OUTCOME_UNKNOWN,
    }:
        return None, None
    retry_at = occurred_at + timedelta(seconds=min(60 * (2**previous_attempts), 300))
    if category is RecoveryFailureCategory.RATE_LIMITED:
        api_budget = getattr(github_client, "_api_budget", None)
        pause_remaining_seconds = getattr(api_budget, "pause_remaining_seconds", None)
        if callable(pause_remaining_seconds):
            try:
                remaining_seconds = pause_remaining_seconds()
            except (OSError, ValueError):
                remaining_seconds = 0
            if (
                isinstance(remaining_seconds, (int, float))
                and math.isfinite(remaining_seconds)
                and remaining_seconds > 0
            ):
                reset_at = occurred_at + timedelta(seconds=remaining_seconds)
                return max(retry_at, reset_at), reset_at
    return retry_at, None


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
