"""外部检查失败的结构化阻塞协议与无进展判定。"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from backend.core.shared.models.agent_runner import CommandResult

LEGACY_STALLED_AFTER = 3  # 仅用于未携带节点参数的旧快照。
CHECK_RESULT_PREFIX = "KEDACODE_CHECK_RESULT="
"""外部检查脚本声明人工阻塞结果时使用的单行前缀。"""

_DIRECTIVE_SUMMARY_MAX_LENGTH = 1200
_DIRECTIVE_ACTION_MAX_LENGTH = 800


@dataclass(frozen=True)
class CheckActionDirective:
    """检查脚本或 Runner 要求人工介入时的可读说明。

    Attributes:
        block_type: 阻塞来源，例如 ``human_action_required`` 或 ``recovery_stalled``。
        summary: 阻塞原因摘要。
        next_action: 操作者可以执行的下一步。
    """

    block_type: str
    summary: str
    next_action: str


@dataclass(frozen=True)
class CheckFailureSnapshot:
    """一次检查失败的稳定摘要与工作树快照。

    Attributes:
        failure_fingerprint: 命令、退出码和诊断输出的摘要。
        worktree_fingerprint: 已跟踪与未跟踪工作树内容的摘要；读取失败时为空。
    """

    failure_fingerprint: str
    worktree_fingerprint: str | None


@dataclass(frozen=True)
class CheckFailureAssessment:
    """一次检查失败的判定结果。"""

    snapshot: CheckFailureSnapshot
    directive: CheckActionDirective | None
    normalized: CheckFailureSnapshot | None = None
    failed_cases: frozenset[str] | None = None


CheckFailureInput = subprocess.CalledProcessError | Sequence[CommandResult]


_FailureParts = list[tuple[tuple[str, ...], int, str, str]]
_PYTEST_FAILURE = re.compile(r"^FAILED [^\r\n]+\.py::\S+", re.MULTILINE)
_PYTEST_SUMMARY = re.compile(
    r"^(?:=+ )?[1-9][0-9]* failed(?:, [0-9]+ (?:passed|skipped|deselected|"
    r"xfailed|xpassed|errors?|warnings?))* in "
    r"(?P<duration>(?P<seconds>[0-9]{1,5})\.[0-9]{2}s"
    r"(?: \((?P<clock>[0-9]{1,2}:[0-5][0-9]:[0-5][0-9])\))?)(?: =+)?\Z",
    re.MULTILINE,
)


@dataclass
class CheckFailureHistory:
    """同一执行者的精确快照与最近一段仅耗时变化的连续失败。"""

    snapshots: set[CheckFailureSnapshot] = field(default_factory=set)
    last_timed_failure: tuple[str, CheckFailureSnapshot] | None = None
    last_attempt: int = -1
    streak: int = 0
    stalled_after: int = LEGACY_STALLED_AFTER

    def observe_timing(
        self,
        position: tuple[str, int],
        timed_failure: CheckFailureSnapshot | None,
    ) -> int:
        """按阶段和尝试序号计数，跳过一轮或同轮进入修复都切断连续性。

        Args:
            position: 当前失败阶段及从零开始的尝试序号。
            timed_failure: 仅去除可信耗时的快照；缺少依据时为空。

        Returns:
            当前连续失败次数，无可靠诊断时为零。
        """
        phase, attempt = position
        key = (phase, timed_failure) if timed_failure else None
        if key is not None and key == self.last_timed_failure and attempt == self.last_attempt + 1:
            self.streak += 1
        else:
            self.streak = int(key is not None)
        self.last_attempt = attempt
        self.last_timed_failure = key
        return self.streak


def _without_pytest_duration(output: str) -> str:
    """只消去带失败用例的 pytest 末行摘要中的秒数，断言和其余数字原样保留。"""
    normalized = output.replace("\r\n", "\n").strip()
    summary = _PYTEST_SUMMARY.search(normalized)
    if not summary or not _PYTEST_FAILURE.search(normalized, 0, summary.start()):
        return normalized
    # pytest 的长任务还会显示截断至整秒的时长。两处数值矛盾时保留全部输出。
    seconds = int(summary["seconds"])
    if summary["clock"] and (seconds < 60 or summary["clock"] != str(timedelta(seconds=seconds))):
        return normalized
    start, end = summary.span("duration")
    return normalized[:start] + "<duration>" + normalized[end:]


def _failed_cases(parts: _FailureParts) -> frozenset[str] | None:
    """仅从有完整汇总的同一条命令取得失败用例，不记录原始参数或断言。"""
    if len(parts) != 1:
        return None
    command, _, stdout, stderr = parts[0]
    if not command or stderr.strip():
        return None
    summary = _PYTEST_SUMMARY.search(stdout.rstrip())
    if not summary or "error" in summary.group():
        return None
    names = [match.group() for match in _PYTEST_FAILURE.finditer(stdout)]
    if len(set(names)) != len(names) or str(len(names)) != summary.group().lstrip("= ").split()[0]:
        return None
    return frozenset(hashlib.sha256(repr((command, name)).encode()).hexdigest() for name in names)


def assess_check_failure(
    failure: CheckFailureInput,
    *,
    worktree_fingerprint: str | None,
    history: CheckFailureHistory,
    position: tuple[str, int],
) -> CheckFailureAssessment:
    """识别人工要求、精确重复及仅耗时变化的连续失败，记录本轮历史。

    Args:
        failure: 外部命令异常或验证结果。
        worktree_fingerprint: 工作树内容摘要，读取失败时为空。
        history: 当前执行者独占的检查记录。
        position: 失败阶段与本轮尝试序号。

    Returns:
        本次精确快照及可选的停止指令。
    """
    failure_parts = _failure_parts(failure)
    exact_digest = _fingerprint_failure_parts(failure_parts)
    snapshot = CheckFailureSnapshot(exact_digest, worktree_fingerprint)
    directive = _parse_human_action_directive(failure_parts)
    if directive is not None:
        return CheckFailureAssessment(snapshot, directive)

    timed_failure = normalized = None
    if worktree_fingerprint is not None:
        timed_digest = _fingerprint_failure_parts(failure_parts, ignore_pytest_duration=True)
        normalized = CheckFailureSnapshot(timed_digest, worktree_fingerprint)
        if snapshot in history.snapshots:
            return CheckFailureAssessment(
                snapshot, _build_recovery_stalled_directive(failure_parts), normalized
            )
        history.snapshots.add(snapshot)
        if timed_digest != exact_digest:
            timed_failure = normalized

    streak = history.observe_timing(position, timed_failure)
    if streak >= history.stalled_after:
        directive = _build_recovery_stalled_directive(
            failure_parts,
            reason=f"{position[0]} failed {streak} consecutive times with only pytest duration changing",
        )
    return CheckFailureAssessment(snapshot, directive, normalized, _failed_cases(failure_parts))


def _failure_parts(
    failure: CheckFailureInput,
) -> _FailureParts:
    """把两类子进程失败转成相同的指纹与输出输入形态。"""
    if isinstance(failure, subprocess.CalledProcessError):
        command_value = failure.cmd
        if isinstance(command_value, bytes):
            command_parts = (command_value.decode("utf-8", errors="replace"),)
        elif isinstance(command_value, str):
            command_parts = (command_value,)
        elif isinstance(command_value, Sequence):
            command_parts = tuple(str(command_part) for command_part in command_value)
        else:
            command_parts = (str(command_value),) if command_value is not None else ()
        return [
            (
                command_parts,
                int(failure.returncode),
                _as_text(failure.stdout or failure.output),
                _as_text(failure.stderr),
            )
        ]

    return [
        (
            tuple(str(command_part) for command_part in command_result.command),
            command_result.return_code,
            command_result.stdout,
            command_result.stderr,
        )
        for command_result in failure
        if command_result.return_code != 0
    ]


def _as_text(output_value: object) -> str:
    """把子进程输出转换成稳定的文本输入。"""
    if isinstance(output_value, bytes):
        return output_value.decode("utf-8", errors="replace")
    return output_value if isinstance(output_value, str) else ""


def _fingerprint_failure_parts(
    failure_parts: _FailureParts, *, ignore_pytest_duration: bool = False
) -> str:
    """对命令、退出码和输出计算稳定摘要，不把原始命令写入观测日志。"""

    def canonical_output(output: str) -> str:
        if ignore_pytest_duration:
            return _without_pytest_duration(output)
        return output.replace("\r\n", "\n").strip()

    canonical_parts = [
        {
            "command": command_parts,
            "return_code": return_code,
            "stdout": canonical_output(stdout_text),
            "stderr": canonical_output(stderr_text),
        }
        for command_parts, return_code, stdout_text, stderr_text in failure_parts
    ]
    canonical_json = json.dumps(
        canonical_parts,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def _parse_human_action_directive(
    failure_parts: _FailureParts,
) -> CheckActionDirective | None:
    """解析退出输出中最后一条有效的人工阻塞标记。"""
    for _, code, stdout_text, stderr_text in reversed(failure_parts):
        if not code:
            continue
        output_lines = f"{stdout_text}\n{stderr_text}".splitlines()
        for output_line in reversed(output_lines):
            if not output_line.startswith(CHECK_RESULT_PREFIX):
                continue
            try:
                payload = json.loads(output_line[len(CHECK_RESULT_PREFIX) :])
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            version_value = payload.get("version")
            if (
                isinstance(version_value, bool)
                or not isinstance(version_value, int)
                or version_value != 1
            ):
                continue
            if payload.get("disposition") != "human_action_required":
                continue
            summary_text = _bounded_text(payload.get("summary"), _DIRECTIVE_SUMMARY_MAX_LENGTH)
            if not summary_text:
                continue
            action_text = _bounded_text(payload.get("next_action"), _DIRECTIVE_ACTION_MAX_LENGTH)
            return CheckActionDirective(
                block_type="environment_blocked"
                if payload.get("failure_type") == "environment_blocked"
                else "human_action_required",
                summary=summary_text,
                next_action=action_text or "处理该检查要求的人工作用后再继续任务。",
            )
    return None


def _build_recovery_stalled_directive(
    failure_parts: _FailureParts,
    *,
    reason: str = "the same failure recurred",
) -> CheckActionDirective:
    """为重复且工作树无进展的检查失败准备人工交接说明。"""
    _, return_code, _, _ = failure_parts[-1] if failure_parts else ((), 1, "", "")
    return CheckActionDirective(
        block_type="recovery_stalled",
        summary=(
            f"An external check exited with status {return_code}; {reason} "
            "without worktree changes. Inspect the earlier attempt details for output."
        ),
        next_action=(
            "Inspect the failed command and resolve or update the check before continuing; "
            "then run `kc blocked-continue --issue <number>`."
        ),
    )


def _bounded_text(value: object, limit: int) -> str:
    """把协议字段压成单行并限制长度。"""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]
