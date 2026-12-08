"""结构化中途补充要求与改派指令（``kc handoff``）用例。

以 GitHub Issue 评论中的 HTML marker 作为唯一事实源，不新增本地状态表，
也不打断运行中的非交互子进程。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import os
import re
import socket
import uuid

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.use_cases.agent_runner_claim_arbitration import (
    parse_claim_marker_detail,
)
from backend.core.use_cases.run_target_admission import _claim_is_active


def _is_pid_alive(pid: int) -> bool:
    """探测本机指定 PID 进程是否仍存活。"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


_HANDOFF_INSTRUCTION_RE = re.compile(
    r"<!--\s*kc:handoff-instruction\s+"
    r'id="(?P<id>[0-9a-zA-Z_-]+)"'
    r'(?:\s+agent="(?P<agent>[^"]*)")?'
    r'(?:\s+preset="(?P<preset>[^"]*)")?'
    r'(?:\s+created_at="(?P<created_at>[^"]*)")?'
    r"\s*-->"
)
_HANDOFF_CONSUMED_RE = re.compile(
    r'<!--\s*kc:handoff-consumed\s+ids="(?P<ids>[^"]+)"\s+commit="(?P<commit>[^"]+)"\s*-->'
)
_HANDOFF_MESSAGE_BLOCK_RE = re.compile(
    r"<!--\s*kc:handoff-message:start\s*-->\s*(?P<body>.*?)\s*<!--\s*kc:handoff-message:end\s*-->",
    re.DOTALL,
)
_MAX_HANDOFF_PROMPT_CHARS = 6000


class HandoffError(RuntimeError):
    """``kc handoff`` 参数校验或目标 Issue 读取失败时抛出的错误。"""

    def __init__(
        self,
        message: str,
        *,
        code_kind: str = "error",
        suggestion: str | None = None,
    ) -> None:
        """初始化交接错误。

        Args:
            message: 面向调用方的错误说明。
            code_kind: 错误类别（``"usage"``、``"not_found"`` 或 ``"error"``）。
            suggestion: 可选的修复建议命令。
        """
        super().__init__(message)
        self.code_kind = code_kind
        self.suggestion = suggestion


@dataclass(frozen=True)
class HandoffInstruction:
    """单条结构化中途交接或改派指令。"""

    handoff_id: str
    message: str
    agent: str | None = None
    preset: str | None = None
    created_at: str = ""


@dataclass(frozen=True)
class HandoffActiveClaim:
    """当前 Issue 上处于活跃状态的认领持有者摘要。"""

    host: str
    pid: int
    agent: str | None = None


@dataclass(frozen=True)
class HandoffWriteResult:
    """``kc handoff`` 写入或预览结果。"""

    issue_number: int
    issue_url: str
    issue_state: str
    handoff_id: str
    message: str
    agent: str | None
    preset: str | None
    effective_at: str
    dry_run: bool
    active_claim: HandoffActiveClaim | None

    def to_dict(self) -> dict[str, object]:
        """转换为适合 JSON 序列化的字典。"""
        return asdict(self)


@dataclass(frozen=True)
class PendingHandoffBatch:
    """按时间顺序汇总的未消费交接指令批次。"""

    instructions: tuple[HandoffInstruction, ...] = ()
    agent_override: str | None = None
    preset_override: str | None = None

    @property
    def has_pending(self) -> bool:
        """是否存在至少一条未消费的交接指令。"""
        return bool(self.instructions)

    @property
    def handoff_ids(self) -> tuple[str, ...]:
        """返回本批未消费指令的 ID 列表。"""
        return tuple(item.handoff_id for item in self.instructions)


def _escape_attr(value: str | None) -> str:
    """转义 HTML marker 属性中的双引号与换行。"""
    if not value:
        return ""
    return value.replace('"', "'").replace("\n", " ").strip()


def format_handoff_instruction_comment(instruction: HandoffInstruction) -> str:
    """渲染人可读且带机器 marker 的交接指令评论。

    Args:
        instruction: 结构化交接指令。

    Returns:
        待发布到 GitHub Issue 的 Markdown 评论正文。
    """
    created_at = instruction.created_at or datetime.now(timezone.utc).isoformat()
    marker = (
        f'<!-- kc:handoff-instruction id="{_escape_attr(instruction.handoff_id)}" '
        f'agent="{_escape_attr(instruction.agent)}" '
        f'preset="{_escape_attr(instruction.preset)}" '
        f'created_at="{_escape_attr(created_at)}" -->'
    )
    meta_lines = [
        "## Agent Runner Handoff Instruction",
        "",
        marker,
        "",
        f"- Handoff ID: `{instruction.handoff_id}`",
        "- Effective at: `next_handoff`",
    ]
    if instruction.agent:
        meta_lines.append(f"- Agent override: `{instruction.agent}`")
    if instruction.preset:
        meta_lines.append(f"- Preset override: `{instruction.preset}`")
    meta_lines.extend(
        [
            "",
            "<!-- kc:handoff-message:start -->",
            instruction.message.strip(),
            "<!-- kc:handoff-message:end -->",
        ]
    )
    return "\n".join(meta_lines)


def parse_handoff_instruction_comment(comment_body: str) -> HandoffInstruction | None:
    """从 Issue 评论正文解析结构化交接指令。

    Args:
        comment_body: GitHub 评论正文。

    Returns:
        匹配到 ``kc:handoff-instruction`` 时返回指令对象，否则返回 ``None``。
    """
    header_match = _HANDOFF_INSTRUCTION_RE.search(comment_body)
    if header_match is None:
        return None
    message_match = _HANDOFF_MESSAGE_BLOCK_RE.search(comment_body)
    if message_match is None:
        return None
    body = message_match.group("body").strip()
    if not body:
        return None
    agent_val = (header_match.group("agent") or "").strip() or None
    preset_val = (header_match.group("preset") or "").strip() or None
    created_at = (header_match.group("created_at") or "").strip()
    return HandoffInstruction(
        handoff_id=header_match.group("id"),
        message=body,
        agent=agent_val,
        preset=preset_val,
        created_at=created_at,
    )


def format_handoff_consumed_comment(
    handoff_ids: Sequence[str],
    commit_sha: str,
) -> str:
    """渲染交接指令已消费的回执评论。

    Args:
        handoff_ids: 本次提交落实的交接指令 ID 序列。
        commit_sha: 落实改动对应的提交 SHA。

    Returns:
        带 ``kc:handoff-consumed`` marker 的评论正文。
    """
    cleaned_ids = [item.strip() for item in handoff_ids if item.strip()]
    ids_csv = ",".join(cleaned_ids)
    safe_sha = _escape_attr(commit_sha)
    marker = f'<!-- kc:handoff-consumed ids="{ids_csv}" commit="{safe_sha}" -->'
    rendered_ids = ", ".join(f"`{item}`" for item in cleaned_ids)
    return "\n".join(
        [
            "## Agent Runner Handoff Consumed",
            "",
            marker,
            "",
            f"- Consumed handoff IDs: {rendered_ids}",
            f"- Commit: `{safe_sha}`",
        ]
    )


def parse_handoff_consumed_ids(comment_body: str) -> tuple[str, ...]:
    """从评论正文解析已消费的交接指令 ID 集合。"""
    consumed: list[str] = []
    for match in _HANDOFF_CONSUMED_RE.finditer(comment_body):
        raw_ids = match.group("ids")
        for item in raw_ids.split(","):
            cleaned = item.strip()
            if cleaned:
                consumed.append(cleaned)
    return tuple(consumed)


def collect_pending_handoffs(comments: Sequence[str]) -> PendingHandoffBatch:
    """按时间顺序筛选所有未消费的交接指令，并计算最新非空路由覆盖。

    Args:
        comments: 按时间顺序排列的 Issue 评论正文序列。

    Returns:
        包含未消费指令与最新非空 ``agent_override`` / ``preset_override`` 的批次对象。
    """
    instructions: list[HandoffInstruction] = []
    consumed_ids: set[str] = set()
    for comment_body in comments:
        parsed_instruction = parse_handoff_instruction_comment(comment_body)
        if parsed_instruction is not None:
            instructions.append(parsed_instruction)
        consumed_ids.update(parse_handoff_consumed_ids(comment_body))

    pending = [item for item in instructions if item.handoff_id not in consumed_ids]
    agent_override: str | None = None
    preset_override: str | None = None
    for item in pending:
        if item.agent:
            agent_override = item.agent
        if item.preset:
            preset_override = item.preset
    return PendingHandoffBatch(
        instructions=tuple(pending),
        agent_override=agent_override,
        preset_override=preset_override,
    )


def render_pending_handoffs_prompt_section(batch: PendingHandoffBatch) -> str:
    """将未消费交接指令渲染为可拼入执行/返工 prompt 的章节。

    Args:
        batch: 未消费交接指令批次。

    Returns:
        非空 Markdown 文本；无未消费指令时返回空字符串。
    """
    if not batch.has_pending:
        return ""
    lines = [
        "## Additional Handoff Instructions (Must Apply In This Pass)",
        "",
        "The operator or coordinator appended the following requirements/reassignment "
        "instructions after the initial Issue description. Preserve existing valid "
        "changes and apply every item below:",
        "",
    ]
    for idx, item in enumerate(batch.instructions, start=1):
        lines.append(f"{idx}. [{item.handoff_id}] {item.message}")
    rendered = "\n".join(lines)
    if len(rendered) <= _MAX_HANDOFF_PROMPT_CHARS:
        return rendered
    return "\n".join(
        [
            rendered[:_MAX_HANDOFF_PROMPT_CHARS].rstrip(),
            "",
            "[handoff instructions truncated; read the latest `kc:handoff-instruction` "
            "Issue comments for full details]",
        ]
    )


def _find_active_claim(
    comments: Sequence[str],
    *,
    this_host: str,
    pid_alive: Callable[[int], bool],
) -> HandoffActiveClaim | None:
    """从评论序列中查找当前仍存活的认领持有者。"""
    for comment_body in reversed(comments):
        detail = parse_claim_marker_detail(comment_body)
        if detail is None:
            continue
        if _claim_is_active(detail, this_host=this_host, pid_alive=pid_alive):
            return HandoffActiveClaim(
                host=detail.host,
                pid=detail.pid,
                agent=getattr(detail, "agent", None),
            )
        return None
    return None


def load_pending_handoffs_for_issue(
    issue_number: int,
    github_client: IGitHubClient,
) -> PendingHandoffBatch:
    """从 GitHub Issue 评论中加载当前未消费的交接指令批次。"""
    try:
        comments = github_client.list_issue_comments(issue_number)
    except (RuntimeError, OSError, ValueError):
        return PendingHandoffBatch()
    return collect_pending_handoffs(comments)


def resolve_execution_handoff_context(
    issue_number: int,
    selected_agent: str,
    github_client: IGitHubClient | None,
) -> tuple[str, str]:
    """解析本轮执行生效的 Agent 与待注入的交接指令提示词片段。"""
    if github_client is None:
        return selected_agent, ""
    pending_batch = load_pending_handoffs_for_issue(issue_number, github_client)
    effective_agent = pending_batch.agent_override or selected_agent
    return effective_agent, render_pending_handoffs_prompt_section(pending_batch)


def build_handoff_rework_prompt(
    issue_number: int,
    issue_title: str,
    batch: PendingHandoffBatch,
) -> str:
    """为同轮阶段交接点或 PR supervisor 构造局部返工提示词。"""
    section = render_pending_handoffs_prompt_section(batch)
    if not section:
        return ""
    return "\n\n".join(
        [
            f"Apply mid-run handoff instructions for Issue #{issue_number}: {issue_title}.",
            "Keep all existing valid changes intact and only perform targeted rework "
            "for the new instructions below, then run relevant verification.",
            section,
        ]
    )


def create_handoff_instruction(
    *,
    issue_number: int,
    message: str,
    github_client: IGitHubClient,
    agent: str | None = None,
    preset: str | None = None,
    dry_run: bool = False,
    running_label: str = "agent/running",
    this_host: str | None = None,
    pid_alive: Callable[[int], bool] | None = None,
) -> HandoffWriteResult:
    """校验目标 Issue 并写入结构化中途交接/改派指令。

    Args:
        issue_number: 目标 GitHub Issue 编号。
        message: 补充要求或改派说明，不能为空白。
        github_client: GitHub 客户端。
        agent: 可选的执行 Agent 覆盖名称。
        preset: 可选的模型预设覆盖名称。
        dry_run: 为 ``True`` 时只校验并预览，不写入 GitHub 评论。
        this_host: 测试可注入的当前主机名。
        pid_alive: 测试可注入的进程存活探测函数。

    Returns:
        结构化写入/预览回执。

    Raises:
        HandoffError: 参数非法或目标 Issue 不存在/已关闭。
    """
    cleaned_message = message.strip()
    if not cleaned_message:
        raise HandoffError(
            "Handoff --message cannot be empty.",
            code_kind="usage",
            suggestion=f'kc handoff --issue {issue_number} --message "<requirement>"',
        )
    if issue_number <= 0:
        raise HandoffError(
            f"Issue number must be positive, got {issue_number}.",
            code_kind="usage",
        )

    try:
        issue = github_client.get_issue(issue_number)
    except Exception as exc:
        raise HandoffError(
            f"Issue #{issue_number} could not be read: {exc}",
            code_kind="not_found",
            suggestion="kc issue list",
        ) from exc

    issue_state = getattr(issue, "state", "OPEN") or "OPEN"
    if str(issue_state).upper() != "OPEN":
        raise HandoffError(
            f"Issue #{issue_number} is {issue_state}; handoff instructions require an open Issue.",
            code_kind="not_found",
            suggestion="kc issue list",
        )

    comments = github_client.list_issue_comments(issue_number)
    issue_labels = tuple(getattr(issue, "labels", ()) or ())
    active_claim: HandoffActiveClaim | None = None
    if not running_label or running_label in issue_labels:
        active_claim = _find_active_claim(
            comments,
            this_host=this_host or socket.gethostname(),
            pid_alive=pid_alive or _is_pid_alive,
        )

    cleaned_agent = (agent or "").strip() or None
    if cleaned_agent == "auto":
        cleaned_agent = None
    cleaned_preset = (preset or "").strip() or None
    handoff_id = f"ho-{uuid.uuid4().hex[:10]}"
    instruction = HandoffInstruction(
        handoff_id=handoff_id,
        message=cleaned_message,
        agent=cleaned_agent,
        preset=cleaned_preset,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    if not dry_run:
        github_client.comment_issue(
            issue_number,
            format_handoff_instruction_comment(instruction),
        )

    return HandoffWriteResult(
        issue_number=issue_number,
        issue_url=issue.url,
        issue_state=str(issue_state),
        handoff_id=handoff_id,
        message=cleaned_message,
        agent=cleaned_agent,
        preset=cleaned_preset,
        effective_at="next_handoff",
        dry_run=dry_run,
        active_claim=active_claim,
    )


def mark_handoffs_consumed(
    *,
    issue_number: int,
    handoff_ids: Sequence[str],
    commit_sha: str,
    github_client: IGitHubClient,
) -> None:
    """在 GitHub Issue 上记录本轮已消费的交接指令与对应提交 SHA。"""
    cleaned_ids = [item.strip() for item in handoff_ids if item.strip()]
    if not cleaned_ids:
        return
    github_client.comment_issue(
        issue_number,
        format_handoff_consumed_comment(cleaned_ids, commit_sha),
    )


__all__ = [
    "HandoffActiveClaim",
    "HandoffError",
    "HandoffInstruction",
    "HandoffWriteResult",
    "PendingHandoffBatch",
    "build_handoff_rework_prompt",
    "collect_pending_handoffs",
    "create_handoff_instruction",
    "format_handoff_consumed_comment",
    "format_handoff_instruction_comment",
    "load_pending_handoffs_for_issue",
    "mark_handoffs_consumed",
    "parse_handoff_consumed_ids",
    "parse_handoff_instruction_comment",
    "render_pending_handoffs_prompt_section",
]
