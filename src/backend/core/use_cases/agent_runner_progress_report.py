"""识别实现会话的未完成报告。报告只影响恢复，不能作为发布或关闭依据。"""

from __future__ import annotations

import json
from dataclasses import dataclass

from backend.core.shared.interfaces.agent_output_protocol import CLAUDE_STREAM_JSON_PROTOCOL_ID
from backend.core.shared.models.agent_runner import CommandResult, FailureType
from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.agent_runner_events import sanitize_recovery_diagnostic

PROGRESS_RULE = (
    "Keep working while a safe next step is available. If interrupted with no changes, "
    "finish with one unindented line KC_PROGRESS followed by a space and a JSON object. "
    "Required strings: status (investigating, environment_blocked, verification_failed, "
    "human_required or no_change), reason (specific blocker), evidence (latest completed "
    "check and result, unchanged if no new evidence), next (concrete action). "
    "Do not include secrets. For environment failures check prerequisites and retry the "
    "blocked step within budget. Do not manufacture commits. A no_change report alone "
    "never completes a task. Follow the Issue's authorized closeout procedure."
)

_KINDS = {
    "investigating": (FailureType.INVESTIGATION_INCOMPLETE, "调查未完成"),
    "environment_blocked": (FailureType.ENVIRONMENT_BLOCKED, "环境阻塞"),
    "verification_failed": (FailureType.VERIFICATION_FAILED, "验证失败"),
    "human_required": (FailureType.HUMAN_ACTION_REQUIRED, "需要人工协助"),
    "no_change": (FailureType.INVESTIGATION_INCOMPLETE, "无改动收尾尚未确认"),
}


@dataclass(frozen=True)
class ProgressReport:
    """单次调用的脱敏交接信息。"""

    kind: FailureType
    summary: str
    evidence: str
    next_action: str

    @property
    def detail(self) -> str:
        """供尝试历史、恢复提示和监督诊断复用的摘要。"""
        return f"{self.summary}。检查结果：{self.evidence}。下一步：{self.next_action}"


def read_progress_report(result: CommandResult | None) -> ProgressReport | None:
    """仅接受正常退出且末行协议完整的报告，旧执行器继续原有流程。"""
    if not result or result.return_code:
        return None
    line = extract_agent_response_text(result).rstrip().rpartition("\n")[2]
    if result.output_protocol == CLAUDE_STREAM_JSON_PROTOCOL_ID:
        line = line.removeprefix("[agent result] ")
    if not line.startswith("KC_PROGRESS ") or len(line) > 4096:
        return None
    try:
        report = json.loads(line.removeprefix("KC_PROGRESS "))
    except (ValueError, RecursionError):
        return None
    if not isinstance(report, dict) or not isinstance(report.get("status"), str):
        return None
    kind = _KINDS.get(report["status"])
    if not kind:
        return None
    fields = []
    for key in ("reason", "evidence", "next"):
        value = report.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        safe = sanitize_recovery_diagnostic(redact_sensitive_values(value))
        fields.append(" ".join(safe.split())[:350])
    reason, evidence, action = fields
    return ProgressReport(kind[0], f"{kind[1]} · {reason}", evidence, action)
