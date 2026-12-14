"""监督执行器崩溃统计与终态摘要。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SupervisorCrashStats:
    """记录监督候选链的真实进程调用次数。"""

    total_attempts: int = 0
    final_candidate: str = ""
    final_candidate_attempts: int = 0
    final_candidate_quota_exhausted: bool = False

    def record_invocation(self) -> None:
        """记录一次实际启动的执行器调用。"""
        self.total_attempts += 1

    def record_capacity_failure(self, candidate: str, attempt: int, is_last: bool) -> None:
        """记录额度失败；仅末位候选决定本轮额度终态。"""
        self.final_candidate = candidate
        self.final_candidate_attempts = attempt if is_last else 0
        self.final_candidate_quota_exhausted = is_last

    def failure_summary(self, exit_code: int) -> str:
        """生成使用实际调用次数的脱敏崩溃摘要。"""
        if self.final_candidate_quota_exhausted:
            return (
                "Supervisor provider quota exhausted: final candidate "
                f"'{self.final_candidate}' failed after {self.final_candidate_attempts} "
                f"actual invocation(s) on that candidate ({self.total_attempts} "
                "invocation(s) across the candidate chain); no review decision was produced."
            )
        return (
            "Supervisor agent infrastructure failure: the agent process "
            f"exited with code {exit_code} and produced no JSON decision after "
            f"{self.total_attempts} actual invocation(s); this is likely an API "
            "or network error rather than a review decision."
        )
