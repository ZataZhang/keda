"""Tests for failure classification and operator-facing failure reports.

Covers ``classify_failure``, transient / provider-capacity predicates,
usage-limit root cause detection, attempt history tables, failure comments
and cross-agent fallback order resolution."""

from __future__ import annotations

import subprocess

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    AttemptResult,
    CommandResult,
    FailureType,
    RunnerConfig,
)
from backend.core.use_cases.run_agent_once import (
    MaxRetriesExceededError,
    classify_failure,
    detect_usage_limit_root_cause,
    format_agent_execution_failure,
    format_attempt_history,
    format_failure_comment,
    format_minimal_failure_comment,
    resolve_agent_fallback_candidate_specs,
    resolve_repair_agent,
)
from backend.core.shared.models.agent_spec import AgentCapacityRules, AgentSpec
from backend.core.use_cases.agent_capacity_signals import (
    ProviderCapacityKind,
    detect_provider_capacity_signal,
)
from backend.core.use_cases.agent_runner_failure import (
    is_provider_capacity_failure,
    is_transient_failure,
)
from backend.infrastructure.config.agent_runner_settings_models import (
    AgentRunnerAgentCapacityRulesSettings,
)
from backend.infrastructure.process_runner import CommandFailedError
from backend.core.use_cases.agent_runner_feedback import (
    format_prd_delivery_detail,
)
from backend.core.use_cases.agent_runner_validation import (
    format_validation_evidence_detail,
)
from tests.support.agent_runner import (
    make_ready_issue,
    transient_command_error,
)


def test_classify_failure_uncommitted() -> None:
    """classify_failure should return UNCOMMITTED_CHANGES when worktree is dirty."""
    agent_result = CommandResult(("codex",), 0, "", "")
    failure_type = classify_failure(
        before_sha="abc",
        after_sha="abc",
        has_uncommitted=True,
        agent_result=agent_result,
        verification_results=[],
        exc=None,
    )
    assert failure_type == FailureType.UNCOMMITTED_CHANGES


def test_classify_failure_no_commits() -> None:
    """classify_failure should return NO_COMMITS when SHA did not change."""
    agent_result = CommandResult(("codex",), 0, "", "")
    failure_type = classify_failure(
        before_sha="abc",
        after_sha="abc",
        has_uncommitted=False,
        agent_result=agent_result,
        verification_results=[],
        exc=None,
    )
    assert failure_type == FailureType.NO_COMMITS


@pytest.mark.parametrize("after_sha", ["abc", "def"])
def test_classify_failure_verification_failed(after_sha: str) -> None:
    """classify_failure should return VERIFICATION_FAILED when a check fails."""
    agent_result = CommandResult(("codex",), 0, "", "")
    verification_results = [
        CommandResult(("just", "test"), 1, "", "tests failed"),
    ]
    failure_type = classify_failure(
        before_sha="abc",
        after_sha=after_sha,
        has_uncommitted=False,
        agent_result=agent_result,
        verification_results=verification_results,
        exc=None,
    )
    assert failure_type == FailureType.VERIFICATION_FAILED


def test_classify_failure_agent_error() -> None:
    """classify_failure should return AGENT_ERROR when agent exits non-zero."""
    agent_result = CommandResult(("codex",), 1, "", "API error")
    failure_type = classify_failure(
        before_sha="abc",
        after_sha="def",
        has_uncommitted=False,
        agent_result=agent_result,
        verification_results=[CommandResult(("just", "test"), 0, "", "")],
        exc=None,
    )
    assert failure_type == FailureType.AGENT_ERROR


def test_classify_failure_forbidden_blocked_paths() -> None:
    """classify_failure should return FORBIDDEN_BLOCKED for forbidden path violations."""
    agent_result = CommandResult(("codex",), 0, "", "")
    exc = RuntimeError("Refusing to publish forbidden paths: .env")
    failure_type = classify_failure(
        before_sha="abc",
        after_sha="abc",
        has_uncommitted=False,
        agent_result=agent_result,
        verification_results=[],
        exc=exc,
    )
    assert failure_type == FailureType.FORBIDDEN_BLOCKED


def test_classify_failure_success() -> None:
    """classify_failure should return SUCCESS when everything passes."""
    agent_result = CommandResult(("codex",), 0, "", "")
    failure_type = classify_failure(
        before_sha="abc",
        after_sha="def",
        has_uncommitted=False,
        agent_result=agent_result,
        verification_results=[CommandResult(("just", "test"), 0, "", "")],
        exc=None,
    )
    assert failure_type == FailureType.SUCCESS


def test_format_attempt_history_empty() -> None:
    """format_attempt_history should return empty string for empty results."""
    assert format_attempt_history([]) == ""


def test_attempt_history_preserves_prd_blocker_before_protocol_failure() -> None:
    """历史表应显示首行验证阻塞，保留其他错误的末行提取规则。"""
    attempt = AttemptResult(
        attempt_number=1,
        failure_type=FailureType.UNCOMMITTED_CHANGES,
        recovered=False,
        detail="PRD Validation blocker: 缺少跨进程续跑证据\n未提供提交请求",
    )
    assert "缺少跨进程续跑证据" in format_attempt_history([attempt])


def test_format_attempt_history_table() -> None:
    """format_attempt_history should render a markdown table."""
    results = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.NO_COMMITS,
            recovered=False,
            detail="No commits produced.",
        ),
        AttemptResult(
            attempt_number=2,
            failure_type=FailureType.SUCCESS,
            recovered=True,
            detail="Agent fixed the issue.",
        ),
    ]
    table = format_attempt_history(results)
    assert (
        "| Attempt | Started (UTC) | Agent | Failure Type | Recovered | Duration | Detail |"
        in table
    )
    assert "| 1 | - | - | no_commits | No | 0.0s | No commits produced. |" in table
    assert "| 2 | - | - | success | Yes | 0.0s | Agent fixed the issue. |" in table


def test_format_attempt_history_includes_agent_column() -> None:
    """Attempts stamped with an agent should render it in the Agent column."""
    results = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.PROVIDER_CAPACITY,
            recovered=False,
            detail="Claude at capacity.",
            agent="claude",
        ),
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.SUCCESS,
            recovered=True,
            detail="Codex finished.",
            agent="codex",
        ),
    ]
    table = format_attempt_history(results)
    assert "| 1 | - | claude | provider_capacity | No | 0.0s | Claude at capacity. |" in table
    assert "| 1 | - | codex | success | Yes | 0.0s | Codex finished. |" in table


def test_format_attempt_history_separates_runs_that_restart_numbering() -> None:
    """Repeated attempt numbers should stay distinguishable via Started + note."""
    results = [
        AttemptResult(
            attempt_number=6,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail="Evidence gate rejected the manifest.",
            agent="claude",
            started_at="2026-07-30T05:31:12.367039+00:00",
        ),
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail="Evidence gate rejected the manifest.",
            agent="kimi",
            started_at="2026-07-30T06:44:03+00:00",
        ),
    ]
    table = format_attempt_history(results)
    assert "| 6 | 2026-07-30 05:31Z | claude |" in table
    assert "| 1 | 2026-07-30 06:44Z | kimi |" in table
    assert "restarts at 1 on every agent switch and every re-claim" in table


def test_format_attempt_history_tolerates_unusable_start_timestamps() -> None:
    """A malformed or naive start timestamp must not break the whole table."""
    results = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.NO_COMMITS,
            recovered=False,
            detail="Naive timestamp is read as UTC.",
            started_at="2026-07-30T05:31:12",
        ),
        AttemptResult(
            attempt_number=2,
            failure_type=FailureType.NO_COMMITS,
            recovered=False,
            detail="Unparseable timestamp is echoed verbatim.",
            started_at="not-a-timestamp",
        ),
    ]
    table = format_attempt_history(results)
    assert "| 1 | 2026-07-30 05:31Z | - |" in table
    assert "| 2 | not-a-timestamp | - |" in table


_USAGE_LIMIT_STDOUT = (
    "\n[agent error] API Error: Request rejected (429) · usage limit exceeded, "
    "5-hour usage limit reached for Token Plan Max (9917000/9917000 used), "
    "resets at 2026-06-10T15:00:00+08:00 (2056)\n"
)

#: codex 的真实额度耗尽输出（2026-09-30 实测原文）。
_CODEX_USAGE_LIMIT_STDOUT = (
    "ERROR: You\u2019ve hit your usage limit. Upgrade to Pro "
    "(https://chatgpt.com/explore/pro), visit https://chatgpt.com/codex/settings/usage "
    "to purchase more credits or try again at Oct 5th, 2026 10:24 AM.\n"
)


def _usage_limit_agent_error() -> subprocess.CalledProcessError:
    return subprocess.CalledProcessError(
        1,
        ["claude", "--dangerously-skip-permissions", "-p", "HUGE_RECOVERY_PROMPT"],
        output=_USAGE_LIMIT_STDOUT,
        stderr="",
    )


def test_format_attempt_history_keeps_error_tail() -> None:
    """The Detail column should surface the actual error, not boilerplate."""
    detail = format_agent_execution_failure(_usage_limit_agent_error())
    table = format_attempt_history(
        [
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.AGENT_ERROR,
                recovered=False,
                detail=detail,
            )
        ]
    )
    assert "usage limit exceeded" in table
    assert "resets at 2026-06-10T15:00:00+08:00" in table
    assert "Agent command failed before runner verification" not in table


def test_format_attempt_history_surfaces_validation_reason() -> None:
    """RV evidence failures must show the real reason, not recovery boilerplate.

    Regression for the case where the Detail column only showed "Run the
    validation plan for real…" and hid the actual command exit-code failure.
    """
    reason = (
        "Realistic Validation item 2 failed when keda re-ran its command: "
        "`uv run python -m iar.evidence.run_realistic_validation (item 2)` exited 2."
    )
    table = format_attempt_history(
        [
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.AGENT_ERROR,
                recovered=False,
                detail=format_validation_evidence_detail(reason),
            )
        ]
    )
    assert "exited 2" in table
    assert "Run the validation plan for real" not in table


def test_format_attempt_history_surfaces_prd_delivery_reason() -> None:
    """PRD delivery failures must show the real reason, not recovery boilerplate."""
    reason = "Acceptance Checklist has 3 unchecked items before archival."
    attempts = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail=format_prd_delivery_detail(reason),
            failure_phase="prd_delivery",
        )
    ]
    table = format_attempt_history(attempts)
    failure = MaxRetriesExceededError(attempts)
    assert str(failure).startswith(f"PRD 交付检查未通过。{reason}")
    attempts.append(AttemptResult(2, FailureType.AGENT_ERROR, False, "private output"))
    assert str(failure) == "Failed after 2 attempts."
    assert "3 unchecked items" in table
    assert "Update the canonical PRD" not in table


def test_format_attempt_history_escapes_table_pipes() -> None:
    """Pipes in the detail must not break the Markdown table."""
    table = format_attempt_history(
        [
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.AGENT_ERROR,
                recovered=False,
                detail="left | right",
            )
        ]
    )
    assert "left \\| right" in table


def test_detect_usage_limit_root_cause() -> None:
    """Usage-limit errors should yield a summary with the reset time."""
    summary = detect_usage_limit_root_cause(_USAGE_LIMIT_STDOUT)
    assert summary is not None
    assert "usage limit" in summary.lower()
    assert "2026-06-10T15:00:00+08:00" in summary
    assert detect_usage_limit_root_cause("just lint failed with exit code 1") is None


def test_detect_usage_limit_root_cause_reads_codex_wording() -> None:
    """codex 的措辞（"hit your usage limit" / "try again at …"）也要认得出。

    旧判定要求 "usage limit exceeded|reached"，于是同一句额度耗尽在 builder 路径
    只被判成普通 AGENT_ERROR（重试而不换 agent）、在 verifier 路径直接把 Issue 判死。
    """
    summary = detect_usage_limit_root_cause(_CODEX_USAGE_LIMIT_STDOUT)
    assert summary is not None
    assert "Oct 5th, 2026 10:24 AM" in summary


def test_is_transient_failure_matches_400_invalid_params() -> None:
    """400 / invalid-parameter provider errors are retried like network errors."""
    transient_cases = [
        RuntimeError("API Error: 400 invalid params"),
        RuntimeError("InvalidParameter: input should be a valid dictionary"),
        RuntimeError("BadRequest: malformed request"),
        subprocess.CalledProcessError(
            1, ["claude"], output="Error: 400 invalid request", stderr=""
        ),
    ]
    for exc in transient_cases:
        assert is_transient_failure(exc), f"{exc} should be transient"


def test_is_transient_failure_still_excludes_provider_capacity() -> None:
    """429 / usage-limit errors are not transient so the runner switches agents."""
    capacity_exc = RuntimeError("API Error: 429 usage limit exceeded")
    assert not is_transient_failure(capacity_exc)


def test_format_failure_comment_surfaces_usage_limit_root_cause() -> None:
    """The comment should lead with a root-cause line for usage limit failures."""
    attempt_history = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail=format_agent_execution_failure(_usage_limit_agent_error()),
        )
    ]
    body = format_failure_comment(MaxRetriesExceededError(attempt_history), attempt_history)
    root_cause_index = body.index("**Root cause:**")
    assert "2026-06-10T15:00:00+08:00" in body
    assert root_cause_index < body.index("### Attempt History")


def test_format_failure_comment_omits_agent_prompt_from_cause() -> None:
    """A CalledProcessError cause must not echo the full agent prompt."""
    attempt_history = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail="Agent command failed.",
        )
    ]
    failure = MaxRetriesExceededError(attempt_history)
    failure.__cause__ = _usage_limit_agent_error()
    body = format_failure_comment(failure, attempt_history)
    assert "HUGE_RECOVERY_PROMPT" not in body
    assert "Command: `claude`" in body
    assert "usage limit exceeded" in body


def test_format_failure_comment_summarizes_timeout_instead_of_echoing_prompt() -> None:
    """超时异常的 str() 会回显整条命令(含完整 prompt),评论里必须换成摘要。

    verifier 的 prompt 有几千行；以前一次 verifier 超时会把它整份贴进 Issue
    评论，真正有用的"谁超时了、超时前输出了什么"反而被埋掉。
    """
    timeout_failure = subprocess.TimeoutExpired(
        cmd=["kimi", "--prompt", "HUGE_VERIFIER_PROMPT" * 200],
        timeout=1800,
        output="I checked rv-1 and rv-2, then started rv-3",
        stderr="",
    )

    body = format_failure_comment(timeout_failure)

    assert "HUGE_VERIFIER_PROMPT" not in body
    assert "Command `kimi` timed out after 1800s" in body
    assert "I checked rv-1 and rv-2, then started rv-3" in body


def test_format_failure_comment_timeout_without_output_says_so() -> None:
    """没有任何部分输出时要说明清楚,而不是留一段空 code block。"""
    body = format_failure_comment(
        subprocess.TimeoutExpired(cmd=["kimi", "--prompt", "x"], timeout=60)
    )

    assert "No output was captured before the kill." in body


def test_format_agent_execution_failure_summarizes_timeout() -> None:
    """attempt Detail 走的是另一条分支,同样不能回显 prompt。"""
    detail = format_agent_execution_failure(
        subprocess.TimeoutExpired(
            cmd=["kimi", "--prompt", "HUGE_VERIFIER_PROMPT" * 200],
            timeout=1800,
            output="partial finding",
        )
    )

    assert "HUGE_VERIFIER_PROMPT" not in detail
    assert "Command `kimi` timed out after 1800s" in detail
    assert "partial finding" in detail


def test_format_failure_comment_includes_recovery_guidance() -> None:
    """With an issue number, the comment must end with relabel recovery steps."""
    attempt_history = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail="Agent command failed.",
        )
    ]
    failure = MaxRetriesExceededError(attempt_history)
    body = format_failure_comment(failure, attempt_history, issue_number=53)
    assert "### How To Recover" in body
    assert "gh issue edit 53 --add-label agent/ready --remove-label agent/failed" in body
    assert "docs/guides/agent-runner.md" in body
    assert body.index("### How To Recover") > body.index("### Attempt History")


def test_format_failure_comment_without_issue_number_unchanged() -> None:
    """Without an issue number, no recovery guidance is appended."""
    attempt_history = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.AGENT_ERROR,
            recovered=False,
            detail="Agent command failed.",
        )
    ]
    body = format_failure_comment(MaxRetriesExceededError(attempt_history))
    assert "gh issue edit" not in body
    assert "How To Recover" not in body


def test_format_failure_comment_transition_to_supervising_recovery() -> None:
    """A failed transition to supervising should suggest retrying that transition."""
    exc = subprocess.CalledProcessError(
        returncode=1,
        cmd=[
            "gh",
            "issue",
            "edit",
            "104",
            "--add-label",
            "agent/supervising",
            "--remove-label",
            "agent/running",
        ],
    )
    body = format_failure_comment(exc, issue_number=104)
    assert "### How To Recover" in body
    assert "gh issue edit 104 --add-label agent/supervising --remove-label agent/failed" in body
    assert "finished its work" in body
    assert "without re-running the agent" in body
    assert "agent/ready" not in body


def test_format_failure_comment_transition_to_review_recovery() -> None:
    """A failed transition to review should suggest retrying that transition."""
    exc = subprocess.CalledProcessError(
        returncode=1,
        cmd=[
            "gh",
            "issue",
            "edit",
            "99",
            "--add-label",
            "agent/automated-review-passed",
            "--remove-label",
            "agent/supervising",
        ],
    )
    body = format_failure_comment(exc, issue_number=99)
    assert (
        "gh issue edit 99 --add-label agent/automated-review-passed --remove-label agent/failed"
        in body
    )
    assert "finished its work" in body
    assert "agent/ready" not in body


def test_format_failure_comment_non_completion_transition_recovery() -> None:
    """A failed transition to a non-completion label still falls back to ready."""
    exc = subprocess.CalledProcessError(
        returncode=1,
        cmd=[
            "gh",
            "issue",
            "edit",
            "77",
            "--add-label",
            "agent/running",
            "--remove-label",
            "agent/ready",
        ],
    )
    body = format_failure_comment(exc, issue_number=77)
    assert "gh issue edit 77 --add-label agent/ready --remove-label agent/failed" in body
    assert "finished its work" not in body


def test_format_minimal_failure_comment_transition_to_supervising_recovery() -> None:
    """The fallback comment also suggests retrying a completed transition."""
    exc = subprocess.CalledProcessError(
        returncode=1,
        cmd=[
            "gh",
            "issue",
            "edit",
            "104",
            "--add-label",
            "agent/supervising",
            "--remove-label",
            "agent/running",
        ],
    )
    body = format_minimal_failure_comment(exc, issue_number=104)
    assert "### How To Recover" in body
    assert "gh issue edit 104 --add-label agent/supervising --remove-label agent/failed" in body
    assert "finished its work" in body
    assert "agent/ready" not in body


@pytest.mark.parametrize(
    "message",
    [
        "The socket connection was closed unexpectedly",
        "connection reset by peer",
        "upstream connect error 503 service unavailable",
        "Read timed out",
        "502 bad gateway",
    ],
)
def test_is_transient_failure_matches_network_errors(message: str) -> None:
    """Network/transport signatures are classified as transient."""
    assert is_transient_failure(RuntimeError(message))


@pytest.mark.parametrize(
    "message",
    [
        "5-hour usage limit reached",
        "Request rejected (429)",
        "Error 529 overloaded",
        "too many requests",
        "rate limit exceeded",
        "Billing daily count exceeded",
        "You've reached your daily usage limit for Chat. Come back tomorrow.",
    ],
)
def test_is_provider_capacity_failure_matches_capacity_errors(message: str) -> None:
    """Capacity / rate-limit signatures are classified as provider capacity."""
    assert is_provider_capacity_failure(RuntimeError(message))


def test_is_provider_capacity_failure_matches_mcode_insufficient_balance() -> None:
    """mcode 报出 insufficient balance (1008) 时应归为余额不足，不再原地重试。"""
    error = subprocess.CalledProcessError(
        4,
        ["mcode", "exec"],
        output="[agent error] failed\n",
        stderr=(
            "mcode exec failed: The run failed: insufficient balance (1008). "
            "Retry after the connection recovers.\n"
        ),
    )

    signal = detect_provider_capacity_signal(
        "mcode exec failed: The run failed: insufficient balance (1008).",
        agent_name="mcode",
    )
    assert signal is not None
    assert signal.kind is ProviderCapacityKind.BALANCE_EXHAUSTED
    assert signal.reset_at is None
    assert is_provider_capacity_failure(error, agent_name="mcode")
    assert not is_transient_failure(error)
    root_cause = detect_usage_limit_root_cause(
        "mcode exec failed: The run failed: insufficient balance (1008)."
    )
    assert root_cause is not None
    assert "insufficient balance" in root_cause.lower()


def test_custom_agent_spec_capacity_rules_and_reset_at_extraction() -> None:
    """新增 agent 在 AgentSpec.capacity_rules 声明规则后可直接生效并提取恢复时间。"""
    custom_specs = {
        "custom-cli": AgentSpec(
            bin="custom-cli",
            label="agent/custom-cli",
            label_color="1F6FEB",
            label_description="Custom CLI",
            capacity_rules=AgentCapacityRules(
                quota_limit_patterns=(r"custom-cli:\s*window cap reached",),
                reset_at_patterns=(r"next window:\s*(?P<reset_at>[^\n]+)",),
            ),
        ),
    }

    signal = detect_provider_capacity_signal(
        "custom-cli: window cap reached; next window: 2026-12-18T00:00:00Z.",
        agent_name="custom-cli",
        agent_specs=custom_specs,
    )
    assert signal is not None
    assert signal.kind is ProviderCapacityKind.QUOTA_LIMIT
    assert signal.reset_at == "2026-12-18T00:00:00Z"

    # 未匹配该 agent 规则的普通报错不能被误判。
    assert (
        detect_provider_capacity_signal(
            "custom-cli: syntax error in patch",
            agent_name="custom-cli",
            agent_specs=custom_specs,
        )
        is None
    )


def test_capacity_rules_settings_rejects_invalid_regex() -> None:
    """配置加载期应拒绝语法错误的 capacity_rules 正则。"""
    with pytest.raises(ValueError, match="invalid capacity_rules regex"):
        AgentRunnerAgentCapacityRulesSettings(quota_limit_patterns=["[unclosed"])


def test_is_provider_capacity_failure_matches_mcode_token_plan_error() -> None:
    """mcode 明确报出的中文 Token Plan 用量上限属于额度错误。"""
    error = subprocess.CalledProcessError(
        1,
        ["mcode", "exec"],
        output="mcode exec failed: The run failed: 已达到 Token Plan 用量上限 (2056)",
    )

    assert is_provider_capacity_failure(error)
    assert not is_transient_failure(error)


@pytest.mark.parametrize(
    "output",
    [
        "[agent tool] output: mcode exec failed: 已达到 Token Plan 用量上限 (2056)",
        "mcode exec failed: request failed with code 2056",
        "ordinary process failure: 已达到 Token Plan 用量上限 (2056)",
    ],
)
def test_mcode_token_plan_detection_rejects_noise_and_bare_code(output: str) -> None:
    """工具引用、裸错误码及缺少 mcode 失败语境的提示不触发切换。"""
    error = subprocess.CalledProcessError(1, ["mcode", "exec"], output=output)

    assert not is_provider_capacity_failure(error)


def test_provider_capacity_takes_precedence_over_transient() -> None:
    """A 429 must classify as capacity, never as a retryable transient error."""
    exc = RuntimeError("429 too many requests")
    assert is_provider_capacity_failure(exc)
    assert not is_transient_failure(exc)


def test_provider_capacity_detection_ignores_subprocess_command_path() -> None:
    """CalledProcessError 的工作树路径不能被误判为 provider capacity。"""
    exc = subprocess.CalledProcessError(
        returncode=1,
        cmd=["codex", "--add-dir", "/repo/.git/worktrees/issue-529"],
        output="API Error: 400 Invalid request Error",
        stderr="",
    )

    assert not is_provider_capacity_failure(exc)
    assert is_transient_failure(exc)


@pytest.mark.parametrize("issue_number", [429, 529])
def test_provider_capacity_detection_ignores_paths_and_tool_calls(issue_number: int) -> None:
    """日志里的 Issue 路径和工具调用不能覆盖真实的 400 失败。"""
    exc = subprocess.CalledProcessError(
        1,
        ["codex"],
        output=f"[agent tool] command: gh issue view {issue_number}\n[agent error] 400 bad request",
        stderr=f"working directory: /repo/.git/worktrees/issue-{issue_number}",
    )

    assert not is_provider_capacity_failure(exc)
    assert is_transient_failure(exc)


@pytest.mark.parametrize(
    "message", ["HTTP 429.", "HTTP 529.", "HTTP 429", "HTTP 529", "HTTP-429", "HTTP-529"]
)
def test_provider_capacity_detection_keeps_numeric_error_statuses(message: str) -> None:
    """纯状态码以及句尾标点后的状态码仍可识别。"""
    exc = subprocess.CalledProcessError(1, ["codex"], stderr=message)

    assert is_provider_capacity_failure(exc)


def test_timeout_does_not_classify_command_path_as_provider_capacity() -> None:
    """超时命令包含工作树编号时仍是超时；部分输出中的真实限流仍优先。"""
    command = ["codex", "--cd", "/repo/.git/worktrees/issue-529"]
    timeout = subprocess.TimeoutExpired(command, 30)
    limited_timeout = subprocess.TimeoutExpired(command, 30, output=b"HTTP 529")

    assert not is_provider_capacity_failure(timeout)
    assert is_transient_failure(timeout)
    assert is_provider_capacity_failure(limited_timeout)
    assert not is_transient_failure(limited_timeout)


def test_transient_predicate_reads_subprocess_output() -> None:
    """Signatures captured in subprocess output must be detected."""
    assert is_transient_failure(transient_command_error())


def test_transient_predicate_ignores_unrelated_errors() -> None:
    """A plain verification failure is not a transient error."""
    assert not is_transient_failure(RuntimeError("verification failed: 3 tests"))


def test_classify_failure_detects_provider_capacity_when_enabled() -> None:
    """classify_failure flags provider capacity only when asked to."""
    exc = CommandFailedError(1, ["claude"], output="usage limit reached", stderr="")
    failure_type = classify_failure(
        before_sha="a",
        after_sha="a",
        has_uncommitted=False,
        agent_result=CommandResult(("",), 0, "", ""),
        verification_results=[],
        exc=exc,
        detect_provider_errors=True,
    )
    assert failure_type == FailureType.PROVIDER_CAPACITY


def test_classify_failure_detects_transient_when_enabled() -> None:
    """classify_failure flags transient errors when detection is enabled."""
    failure_type = classify_failure(
        before_sha="a",
        after_sha="a",
        has_uncommitted=False,
        agent_result=CommandResult(("",), 0, "", ""),
        verification_results=[],
        exc=transient_command_error(),
        detect_provider_errors=True,
    )
    assert failure_type == FailureType.TRANSIENT


def test_classify_failure_ignores_provider_errors_by_default() -> None:
    """Without detection, an agent error mentioning capacity stays AGENT_ERROR.

    Guards against commit/verification failures being reclassified as transient
    just because their output mentions a network word.
    """
    exc = CommandFailedError(1, ["claude"], output="usage limit reached", stderr="")
    failure_type = classify_failure(
        before_sha="a",
        after_sha="a",
        has_uncommitted=False,
        agent_result=CommandResult(("",), 0, "", ""),
        verification_results=[],
        exc=exc,
    )
    assert failure_type == FailureType.AGENT_ERROR


def _fallback_agent_names(issue, config, override_agent: str) -> list[str]:
    """按**生产入口**取候选链并折叠成 agent 名序列。

    阶梯消费的是 :func:`resolve_agent_fallback_candidate_specs` 的 ``(agent, preset)``
    spec；这里只做名字投影，保证测试钉的是真正被调用的那条链，而不是某个平行实现。
    """
    names: list[str] = []
    for candidate_spec in resolve_agent_fallback_candidate_specs(issue, config, override_agent):
        if candidate_spec.agent not in names:
            names.append(candidate_spec.agent)
    return names


def test_fallback_ladder_default_includes_primary_then_chain() -> None:
    """With the default fallback chain, primary agent comes first, then defaults."""
    issue = make_ready_issue()
    assert _fallback_agent_names(issue, AppConfig(), "auto") == ["codex", "claude", "kimi"]


def test_fallback_ladder_dedupes_and_preserves_order() -> None:
    """The primary agent is de-duplicated and configured order is preserved."""
    issue = make_ready_issue()
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("codex", "claude", "kimi")))
    assert _fallback_agent_names(issue, config, "auto") == ["codex", "claude", "kimi"]


def test_fallback_ladder_honors_override_primary() -> None:
    """An explicit --agent override becomes the primary agent."""
    issue = make_ready_issue()
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=("claude", "codex")))
    assert _fallback_agent_names(issue, config, "claude") == ["claude", "codex"]


def test_fallback_ladder_empty_disables_fallback() -> None:
    """Setting the fallback chain to empty disables cross-agent switching."""
    issue = make_ready_issue()
    config = AppConfig(runner=RunnerConfig(agent_fallback_order=()))
    assert _fallback_agent_names(issue, config, "auto") == ["codex"]


def test_format_attempt_duration_shows_phase_breakdown() -> None:
    """Duration 列必须摊出耗时最大的几个阶段，否则"卡了很久"定位不到环节。"""
    from backend.core.shared.models.agent_runner import PhaseDuration
    from backend.core.use_cases.agent_runner_failure import format_attempt_duration

    result = AttemptResult(
        attempt_number=4,
        failure_type=FailureType.TRANSIENT,
        recovered=False,
        detail="kimi died",
        agent="kimi",
        duration_seconds=7153.9,
        phase_durations=(
            PhaseDuration(name="agent", seconds=7100.2),
            PhaseDuration(name="verification", seconds=40.1),
            PhaseDuration(name="rv_reexec", seconds=12.4),
            PhaseDuration(name="commit", seconds=1.2),
        ),
    )

    rendered = format_attempt_duration(result)

    assert rendered.startswith("7153.9s (")
    assert "agent 7100.2s" in rendered
    assert "verification 40.1s" in rendered
    assert "rv_reexec 12.4s" in rendered
    # 只摊前三个，避免把表格单元格撑爆。
    assert "commit" not in rendered


def test_format_attempt_duration_without_phases_is_plain_total() -> None:
    """旧记录没有阶段明细时退回纯总时长，不能渲染出空括号。"""
    from backend.core.use_cases.agent_runner_failure import format_attempt_duration

    result = AttemptResult(
        attempt_number=1,
        failure_type=FailureType.NO_COMMITS,
        recovered=False,
        detail="lint failed",
        agent="claude",
        duration_seconds=12.0,
    )

    assert format_attempt_duration(result) == "12.0s"


def test_format_attempt_duration_hides_negligible_phases() -> None:
    """亚秒级阶段不进单元格——它们不是"卡住"的原因，只会挤掉真正的大头。"""
    from backend.core.shared.models.agent_runner import PhaseDuration
    from backend.core.use_cases.agent_runner_failure import format_attempt_duration

    result = AttemptResult(
        attempt_number=2,
        failure_type=FailureType.SUCCESS,
        recovered=False,
        detail="",
        agent="claude",
        duration_seconds=900.4,
        phase_durations=(
            PhaseDuration(name="agent", seconds=900.0),
            PhaseDuration(name="prd_delivery", seconds=0.2),
        ),
    )

    rendered = format_attempt_duration(result)

    assert rendered == "900.4s (agent 900.0s)"


def test_attempt_history_table_carries_phase_breakdown() -> None:
    """表格渲染必须真的把阶段明细带进 Duration 列。"""
    from backend.core.shared.models.agent_runner import PhaseDuration

    table = format_attempt_history(
        [
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.VERIFICATION_FAILED,
                recovered=False,
                detail="just test failed",
                agent="claude",
                duration_seconds=1000.0,
                phase_durations=(
                    PhaseDuration(name="verification", seconds=940.0),
                    PhaseDuration(name="agent", seconds=60.0),
                ),
            )
        ]
    )

    assert "verification 940.0s" in table
    assert "agent 60.0s" in table


def test_resolve_repair_agent_self_returns_reviewing_agent() -> None:
    """``self`` 表示本阶段的审核者/supervisor 自己修（历史行为）。"""
    issue = make_ready_issue()
    assert (
        resolve_repair_agent(
            "self",
            issue=issue,
            config=AppConfig(),
            reviewing_agent="codex",
            executor_agent="claude",
        )
        == "codex"
    )


def test_resolve_repair_agent_executor_uses_explicit_executor_agent() -> None:
    """``executor`` 在调用方知道本次实现者时直接用它，不做标签回落。"""
    issue = make_ready_issue()
    assert (
        resolve_repair_agent(
            "executor",
            issue=issue,
            config=AppConfig(),
            reviewing_agent="claude",
            executor_agent="kimi",
        )
        == "kimi"
    )


def test_resolve_repair_agent_executor_fallback_logs_its_source(caplog) -> None:
    """拿不到本次实现者时按 Issue 标签回落，并把回落来源写进日志。"""
    import logging

    issue = make_ready_issue()
    with caplog.at_level(logging.INFO):
        resolved_agent = resolve_repair_agent(
            "executor",
            issue=issue,
            config=AppConfig(),
            reviewing_agent="claude",
        )

    assert resolved_agent == "codex"
    assert "falling back to Issue-label routing" in caplog.text
    assert "repair_agent='executor'" in caplog.text


def test_resolve_repair_agent_rejects_unregistered_name() -> None:
    """具名取值必须在注册表里，否则 fail-fast 并指名该 agent。"""
    issue = make_ready_issue()
    with pytest.raises(ValueError, match="ghost-agent"):
        resolve_repair_agent(
            "ghost-agent",
            issue=issue,
            config=AppConfig(),
            reviewing_agent="claude",
            executor_agent="codex",
        )
