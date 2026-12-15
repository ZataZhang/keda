"""Failure classification and exception types for the agent runner.

评论与 attempt history 的 Markdown 渲染已拆至
:mod:`backend.core.use_cases.agent_runner_failure_format`（单文件非空行有 CI
硬上限）；本模块再导出其公共名，消费方入口保持不变。
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from backend.core.shared.models.agent_runner import (
    AttemptResult,
    CommandResult,
    FailureType,
    PublishFailureCategory,
)
from backend.core.use_cases.agent_runner_check_result import CheckActionDirective
from backend.core.use_cases.agent_runner_failure_format import (
    ATTEMPT_HISTORY_HEADING,
    build_publish_failure_comment_body,
    detect_usage_limit_root_cause,
    format_agent_execution_failure,
    format_attempt_duration,
    format_attempt_history,
    format_blocked_failure_comment,
    format_failure_comment,
    format_failure_context_comment,
    format_minimal_failure_comment,
    format_publish_failure_comment,
    format_recovery_failure_summary,
    summarize_failure_exception,
)

if TYPE_CHECKING:
    # 仅注解使用：运行时无需依赖依赖准备上下文模块，避免 use case 之间成环。
    from backend.core.use_cases.worktree_dependency_context import FrontendProjectRecord

__all__ = [
    "ATTEMPT_HISTORY_HEADING",
    "AgentExecutionError",
    "AgentRunnerAttemptError",
    "AgentUnavailableError",
    "DependencyEnvironmentBlockedError",
    "ForbiddenBlockedError",
    "HumanActionRequiredError",
    "IssueBlockedDuringNoChangeError",
    "MaxRetriesExceededError",
    "ProviderCapacityError",
    "PublishFailureError",
    "RecoveryStalledError",
    "UnrecoverableError",
    "build_publish_failure_comment_body",
    "classify_failure",
    "detect_usage_limit_root_cause",
    "format_agent_execution_failure",
    "format_attempt_duration",
    "format_attempt_history",
    "format_blocked_failure_comment",
    "format_failure_comment",
    "format_failure_context_comment",
    "format_minimal_failure_comment",
    "format_publish_failure_comment",
    "format_recovery_failure_summary",
    "is_provider_capacity_failure",
    "is_recoverable_commit_request_error",
    "is_transient_failure",
    "summarize_failure_exception",
]


class AgentRunnerAttemptError(RuntimeError):
    """Base error that carries attempt history."""

    def __init__(
        self,
        message: str,
        attempt_results: list[AttemptResult],
    ) -> None:
        """记录失败信息与历次尝试结果。

        Args:
            message: 失败描述。
            attempt_results: 截至失败时的历次尝试结果。
        """
        super().__init__(message)
        self.attempt_results = attempt_results


class MaxRetriesExceededError(AgentRunnerAttemptError):
    """Raised when all recovery attempts are exhausted."""

    def __init__(self, attempt_results: list[AttemptResult]) -> None:
        """按尝试次数生成失败信息。

        Args:
            attempt_results: 用尽重试时的历次尝试结果。
        """
        super().__init__(self._message(attempt_results), attempt_results)

    @staticmethod
    def _message(attempt_results: list[AttemptResult]) -> str:
        return f"Failed after {len(attempt_results)} attempts."

    def __str__(self) -> str:
        """外层可能合并多轮尝试，按当前记录生成摘要。"""
        return self._message(self.attempt_results)


class RecoveryStalledError(AgentRunnerAttemptError):
    """当前 Agent 连续遇到相同检查失败，停止恢复并保留阻塞原因。"""

    def __init__(
        self,
        directive: CheckActionDirective,
        attempt_results: list[AttemptResult],
    ) -> None:
        """记录停滞原因和本轮尝试历史。

        Args:
            directive: Runner 对重复失败生成的说明。
            attempt_results: 当前 Agent 的尝试历史。
        """
        super().__init__(directive.summary, attempt_results)
        self.directive = directive


class UnrecoverableError(AgentRunnerAttemptError):
    """Raised when an unrecoverable failure is encountered."""

    def __init__(
        self,
        message: str,
        attempt_results: list[AttemptResult],
    ) -> None:
        """记录不可恢复的失败。

        Args:
            message: 失败描述。
            attempt_results: 截至失败时的历次尝试结果。
        """
        super().__init__(message, attempt_results)


class ForbiddenBlockedError(AgentRunnerAttemptError):
    """Raised when forbidden paths block the agent and require human intervention."""

    def __init__(
        self,
        message: str,
        attempt_results: list[AttemptResult],
    ) -> None:
        """记录因禁止路径而被阻塞、需要人工介入的失败。

        Args:
            message: 失败描述。
            attempt_results: 截至失败时的历次尝试结果。
        """
        super().__init__(message, attempt_results)


class HumanActionRequiredError(AgentRunnerAttemptError):
    """当检查明确要求人工介入时抛出。"""

    def __init__(
        self,
        issue_number: int,
        directive: CheckActionDirective,
        attempt_results: list[AttemptResult],
    ) -> None:
        """记录人工阻塞原因，并准备可直接发布的 Issue 交接说明。

        Args:
            issue_number: 当前 GitHub Issue 编号。
            directive: 外部检查或恢复停滞判定给出的阻塞说明。
            attempt_results: 本轮执行已记录的尝试历史。
        """
        super().__init__(directive.summary, attempt_results)
        self.directive = directive
        issue_comment_body = "\n".join(
            [
                "## Agent Runner Blocked",
                "",
                f"- Block type: `{directive.block_type}`",
                f"- Reason: {directive.summary}",
                f"- Next action: {directive.next_action}",
                "",
                "After resolving the blocker, continue the Issue with:",
                "",
                "```bash",
                f"kc blocked-continue --issue {issue_number}",
                "```",
            ]
        )
        attempt_history = format_attempt_history(attempt_results)
        self.issue_comment_body = "\n\n".join(
            section for section in (issue_comment_body, attempt_history) if section
        )


class IssueBlockedDuringNoChangeError(AgentRunnerAttemptError):
    """无代码变更的执行期间 Issue 转为 blocked 时发起人工交接。"""

    def __init__(self, issue_number: int, attempt_results: list[AttemptResult]) -> None:
        """生成阻塞说明与对应的 Issue 评论正文。

        Args:
            issue_number: 在无改动运行期间被移入阻塞状态的 Issue 编号。
            attempt_results: 截至阻塞时的历次尝试结果。
        """
        message = f"Issue #{issue_number} was moved to the blocked state during a no-change run."
        super().__init__(message, attempt_results)
        self.issue_comment_body = "\n".join(
            [
                "## Agent Runner Blocked",
                "",
                "- Block type: `blocked_no_change_handoff`",
                "",
                f"Issue #{issue_number} was re-read as open with the configured blocked label "
                "after the agent produced no commits and left a clean worktree. The runner "
                "stopped recovery and skipped validation and publication.",
                "",
                "Resolve the human decision recorded in the Issue comments, then continue with:",
                "",
                "```bash",
                f"kc blocked-continue --issue {issue_number}",
                "```",
            ]
        )


class DependencyEnvironmentBlockedError(RuntimeError):
    """项目依赖准备需要人类决定时的**可恢复阻塞**。

    与 :class:`ForbiddenBlockedError` 同属「等人」而非「执行失败」：
    ``agent/failed`` 表示 Agent/执行本身失败，而缺主机工具链、缺凭据、需要提权这类
    环境事实只能由人决定，因此走 ``agent/blocked``（可用 ``kc blocked-continue`` 续）。

    Attributes:
        issue_comment_body: 面向 Issue 的完整 Markdown 说明（诊断 + 可选动作），
            由 runner 直接发出，不复用 forbidden-path 模板（那是另一种阻塞）。
        dependency_records: 触发本次判定的依赖准备诊断记录。
    """

    def __init__(
        self,
        message: str,
        dependency_records: Sequence[FrontendProjectRecord],
    ) -> None:
        """记录依赖环境阻塞并生成对应的 Issue 评论正文。

        Args:
            message: 阻塞描述。
            dependency_records: 触发本次判定的依赖准备诊断记录。
        """
        super().__init__(message)
        self.dependency_records = tuple(dependency_records)
        self.issue_comment_body = "\n".join(
            [
                "## Agent Runner Blocked",
                "",
                "- Block type: `blocked_dependency_environment`",
                "- Meaning: project dependency preparation is recoverable but needs a "
                "human decision; the agent was **not** failed for it.",
                "",
                message,
            ]
        )


class ProviderCapacityError(AgentRunnerAttemptError):
    """Raised when the agent's model provider is at capacity or rate limited.

    Capacity failures (429 usage limit, 529 overloaded) keep failing on the
    same agent until the provider's usage window resets, so the escalation
    ladder switches to a different agent instead of retrying in place.
    """


class AgentExecutionError(AgentRunnerAttemptError):
    """Raised when an agent attempt fails in a way another agent may survive.

    Catch-all for execution-side accidents that cannot be classified more
    precisely — wall-clock / inactivity timeouts, agent process crashes, and
    launch I/O errors. The escalation ladder switches agents on this error
    (same treatment as provider capacity) so a single flaky attempt cannot
    sink the whole Issue. Security / branch violations stay
    :class:`UnrecoverableError` and are never retried on another agent.
    """


class AgentUnavailableError(AgentRunnerAttemptError):
    """Raised when an agent CLI cannot be launched (command not found).

    Treated as agent-specific rather than a business failure: the escalation
    ladder skips the unavailable agent and tries the next one in the
    configured fallback order.
    """

    def __init__(
        self,
        agent: str,
        attempt_results: list[AttemptResult] | None = None,
        *,
        context: str | None = None,
        reason: str = "command not found",
    ) -> None:
        """记录不可用的 agent 及发现它不可用的调用上下文。

        Args:
            agent: 找不到可执行文件的 agent 名称。
            attempt_results: 截至失败时的历次尝试结果，省略时为空。
            context: 哪一次调用发现它不可用（阶段 / profile / 可执行文件名）。
            reason: 起跑失败的真实原因，默认 ``command not found``。
        """
        super().__init__(
            f"Agent '{agent}' is unavailable ({reason}).",
            attempt_results or [],
        )
        self.agent = agent
        #: 哪一次调用发现它不可用（阶段 / profile / 可执行文件名）。异常分类不变，
        #: 只是让"没装"在日志与失败评论里能被点名，而不是只剩一句 command not found。
        self.context = context
        if context is not None:
            self.args = (f"{self.args[0]} While {context}.",)


class PublishFailureError(RuntimeError):
    """Raised when the publish phase fails after a local commit exists."""

    def __init__(
        self,
        message: str,
        *,
        worktree_path: Path | None = None,
        failure_category: PublishFailureCategory = PublishFailureCategory.UNKNOWN,
    ) -> None:
        """记录发布失败及其分类。

        Args:
            message: 失败描述。
            worktree_path: 发布失败时所在的 worktree 路径。
            failure_category: 发布失败分类。
        """
        super().__init__(message)
        self.worktree_path = worktree_path
        self.failure_category = failure_category


def is_recoverable_commit_request_error(exc: BaseException) -> bool:
    """Return whether the agent can repair a commit request protocol error.

    CalledProcessError（如 pre-commit hook 失败、git commit 被拒绝）也视为可恢复，
    因为 agent 通常可以通过修改代码来修复这类问题。
    """
    # subprocess 命令失败（pre-commit、git 错误等）通常可由 agent 修复代码后重试
    if isinstance(exc, subprocess.CalledProcessError):
        return True
    message = str(exc)
    return message.startswith(
        (
            "Agent left uncommitted changes without a commit request.",
            "Commit request must be valid JSON.",
            "Commit request must be a JSON object.",
            "Agent requested a commit but produced no file changes.",
        )
    )


def classify_failure(
    *,
    before_sha: str,
    after_sha: str,
    has_uncommitted: bool,
    agent_result: CommandResult,
    verification_results: list[CommandResult],
    exc: BaseException | None = None,
    detect_provider_errors: bool = False,
) -> FailureType:
    """Classify the failure type of an agent execution attempt.

    Priority:
    1. UNRECOVERABLE (security/branch violations)
    2. UNCOMMITTED_CHANGES
    3. PROVIDER_CAPACITY / TRANSIENT (only when ``detect_provider_errors``)
    4. NO_COMMITS
    5. VERIFICATION_FAILED
    6. AGENT_ERROR
    7. SUCCESS

    Args:
        before_sha: SHA before the agent run.
        after_sha: SHA after the agent run.
        has_uncommitted: Whether the worktree has uncommitted changes.
        agent_result: Result of the agent CLI invocation.
        verification_results: Results of verification commands.
        exc: Optional exception raised during the attempt.
        detect_provider_errors: When ``True``, inspect ``exc`` for provider
            capacity / transient network signatures. Only the agent-invocation
            call site sets this; commit and verification failures must not be
            reclassified as transient just because their output mentions a
            network word.

    Returns:
        The classified failure type.
    """
    if exc is not None:
        if isinstance(exc, RuntimeError):
            exc_message = str(exc)
            if "Refusing to publish forbidden paths" in exc_message:
                return FailureType.FORBIDDEN_BLOCKED
            if "Refusing to commit on unexpected branch" in exc_message:
                return FailureType.UNRECOVERABLE
            if is_recoverable_commit_request_error(exc):
                return FailureType.UNCOMMITTED_CHANGES
        if detect_provider_errors:
            if is_provider_capacity_failure(exc):
                return FailureType.PROVIDER_CAPACITY
            if is_transient_failure(exc):
                return FailureType.TRANSIENT
        return FailureType.AGENT_ERROR

    if has_uncommitted:
        return FailureType.UNCOMMITTED_CHANGES

    if before_sha == after_sha:
        return FailureType.NO_COMMITS

    if any(result.return_code != 0 for result in verification_results):
        return FailureType.VERIFICATION_FAILED

    if agent_result.return_code != 0:
        return FailureType.AGENT_ERROR

    return FailureType.SUCCESS


#: Provider capacity / rate-limit signatures. A superset of the usage-limit
#: hint above: these mean the same agent will keep failing until the provider
#: window resets, so the runner should switch agents rather than retry.
#:
#: ``usage limit`` **不加** "exceeded/reached" 限定：codex 的原文是
#: "You've hit your usage limit."，旧写法认不出它，于是同一句额度耗尽在 builder
#: 路径里被判成普通 AGENT_ERROR（只重试不换 agent）、在 verifier 路径里直接把
#: Issue 判死。判定只作用于 agent 调用的异常文本（``detect_provider_errors``
#: 仅在该调用点开启），所以放宽到裸 "usage limit" 不会误伤验证输出。
#: 数字状态码排除 Issue 编号和路径，但保留 ``HTTP-529`` 等原有错误格式。
_PROVIDER_CAPACITY_HINT_PATTERN = re.compile(
    r"usage limit"
    r"|daily count exceeded"
    r"|insufficient_quota"
    r"|request rejected \(429\)"
    r"|(?<!issue-)(?<![\w/#\\])429\b"
    r"|too many requests"
    r"|rate.?limit"
    r"|overloaded"
    r"|(?<!issue-)(?<![\w/#\\])529\b",
    re.IGNORECASE,
)

# mcode 的中文 Token Plan 提示只在自身失败前缀之后才是额度信号；裸中文、
# 工具引用、Issue 编号和成功输出不能触发执行器切换。
_MCODE_TOKEN_PLAN_LIMIT_PATTERN = re.compile(
    r"mcode exec failed:.*?已达到\s*Token Plan\s*用量上限",
    re.IGNORECASE | re.DOTALL,
)

#: Transient network / transport signatures. These are worth retrying with the
#: same agent because re-issuing the request frequently succeeds.
_TRANSIENT_HINT_PATTERN = re.compile(
    r"socket connection (?:was )?closed"
    r"|connection reset"
    r"|connection closed"
    r"|connection refused"
    r"|connection error"
    r"|econnreset"
    r"|broken pipe"
    r"|bad gateway"
    r"|service unavailable"
    r"|gateway time-?out"
    r"|temporarily unavailable"
    r"|\b50[234]\b"
    r"|\b400\b"
    r"|invalid params"
    r"|invalid parameter"
    r"|invalid request"
    r"|bad request"
    r"|malformed request"
    r"|input should be a valid dictionary"
    r"|timed out"
    r"|read timeout"
    r"|network error",
    re.IGNORECASE,
)


def _failure_text(exc: BaseException) -> str:
    """返回可供失败特征匹配的异常文本。

    子进程异常的默认字符串会包含命令行；超时保留其性质，但不读取命令行。
    结构化流式输出为工具调用的每一行都加标记；这些行可能包含工作树路径或
    提示词，不属于失败原因。
    """
    if isinstance(exc, subprocess.TimeoutExpired):
        failure_text_parts = ["timed out"]
    elif isinstance(exc, subprocess.CalledProcessError):
        failure_text_parts = []
    else:
        failure_text_parts = [str(exc)]
    for attribute_name in ("output", "stderr"):
        attribute_value = getattr(exc, attribute_name, None)
        if attribute_value:
            output_text = (
                attribute_value.decode("utf-8", errors="replace")
                if isinstance(attribute_value, bytes)
                else str(attribute_value)
            )
            failure_text_parts.extend(
                line
                for line in output_text.splitlines()
                if not line.lstrip().startswith("[agent tool]")
            )
    return "\n".join(failure_text_parts)


def is_provider_capacity_failure(exc: BaseException) -> bool:
    """Return whether ``exc`` indicates the provider is at capacity.

    Capacity failures (429 usage limit, 529 overloaded, rate limiting) keep
    failing on the same agent until the provider window resets. The escalation
    ladder treats this as a signal to switch agents.

    Args:
        exc: The exception raised by an agent invocation.

    Returns:
        ``True`` when the exception text matches a provider-capacity signature.
    """
    failure_text = _failure_text(exc)
    return (
        _PROVIDER_CAPACITY_HINT_PATTERN.search(failure_text) is not None
        or _MCODE_TOKEN_PLAN_LIMIT_PATTERN.search(failure_text) is not None
    )


def is_transient_failure(exc: BaseException) -> bool:
    """Return whether ``exc`` looks like a transient network/transport error.

    Transient failures (dropped sockets, connection resets, gateway timeouts,
    5xx, and occasional provider-side 400 / invalid-parameter responses) often
    succeed on a simple retry with the same agent. Provider-capacity failures
    are intentionally excluded so capacity errors escalate instead of being
    retried in place.

    Args:
        exc: The exception raised by an agent invocation.

    Returns:
        ``True`` when the exception text matches a transient signature and is
        not a provider-capacity failure.
    """
    if is_provider_capacity_failure(exc):
        return False
    return _TRANSIENT_HINT_PATTERN.search(_failure_text(exc)) is not None


def can_fallback_after_recovery(exc: AgentRunnerAttemptError) -> bool:
    """根据最后一次失败的阶段和类型判断是否允许更换执行器。

    Args:
        exc: 恢复耗尽或停滞异常，携带真实尝试记录。

    Returns:
        仅明确发生于执行器调用的错误允许回退；交付失败和缺失来源均不允许。
    """
    if not isinstance(exc, MaxRetriesExceededError) or not exc.attempt_results:
        return False
    last_attempt = exc.attempt_results[-1]
    return last_attempt.failure_phase == "agent" and last_attempt.failure_type in {
        FailureType.AGENT_ERROR,
        FailureType.TRANSIENT,
        FailureType.PROVIDER_CAPACITY,
    }
