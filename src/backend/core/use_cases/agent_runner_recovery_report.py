"""工单恢复报告的安全路径、持久化与下一步提示。"""

from __future__ import annotations

from datetime import UTC
from pathlib import Path
from urllib.parse import urlparse

from backend.core.shared.models.agent_runner import (
    IssueSummary,
)
from backend.core.shared.models.runner_recovery import (
    RecoveryFailureCategory,
    RecoveryRunRecord,
)
from backend.core.use_cases.agent_runner_events import sanitize_recovery_diagnostic


def _local_recovery_report_path(
    *,
    repo_path: Path,
    issue_number: int,
    stored_path: str | None = None,
) -> Path | None:
    """只接受仓库内固定位置的报告，防止损坏记录把任意文件作为通知正文。"""
    expected_path = repo_path / ".agent-runner" / "recovery" / f"issue-{issue_number}.md"
    if stored_path:
        candidate_path = Path(stored_path)
        if not candidate_path.is_absolute():
            candidate_path = repo_path / candidate_path
        if candidate_path.resolve(strict=False) != expected_path.resolve(strict=False):
            return None
    try:
        repository_root = repo_path.resolve(strict=True)
        report_parent = expected_path.parent.resolve(strict=False)
        if not report_parent.is_relative_to(repository_root) or expected_path.is_symlink():
            return None
    except OSError:
        return None
    return expected_path


def _write_recovery_report(
    *,
    repo_path: Path,
    issue: IssueSummary,
    issue_kind: str,
    recovery_run: RecoveryRunRecord,
    recovery_store: object,
    storage_error: str | None = None,
) -> tuple[Path, str]:
    """持久化可执行的本地故障交接报告。"""
    issue_path_parts = [part for part in urlparse(issue.url).path.split("/") if part]
    if len(issue_path_parts) >= 4 and issue_path_parts[-2] == "issues":
        operation_repository_id = "/".join(issue_path_parts[-4:-2])
    else:
        operation_repository_id = recovery_run.repository_id
    run_key = f"repo:{operation_repository_id}:issue:{issue.number}"
    unresolved_operations = []
    if storage_error is None:
        list_unresolved = getattr(recovery_store, "list_unresolved_operations", None)
        if callable(list_unresolved):
            unresolved_operations = list_unresolved(run_key)
    report_path = _local_recovery_report_path(
        repo_path=repo_path,
        issue_number=issue.number,
    )
    if report_path is None:
        raise OSError("本地恢复报告路径不在仓库内或经过符号链接。")
    if storage_error is not None:
        status_line = "⏸️ 本地恢复账本不可用；已停止后续外部写入。"
        next_step = (
            "修复本机存储空间或 SQLite 文件后，先核对 GitHub 上的现存对象，"
            f"再使用 `kc run --issue {issue.number}` 继续。"
        )
    elif recovery_run.recovery_state == "needs_human":
        status_line = "⏸️ 自动恢复预算耗尽或需要人工处理；业务写入已停止。"
        next_step = _recovery_next_step(recovery_run.failure_category, issue.number)
    else:
        resume_at_utc = (
            recovery_run.resume_at.astimezone(UTC).isoformat()
            if recovery_run.resume_at
            else "下次 daemon 调度"
        )
        status_line = f"⏳ 暂停至 {resume_at_utc} UTC；现有成果与操作账本已保留。"
        next_step = (
            "daemon 到期后会从失败阶段继续；"
            f"显式运行 `kc run --issue {issue.number}` 也会先对账未决写入。"
        )
    operation_lines = [
        f"- `{record.intent.operation_kind}` `{sanitize_recovery_diagnostic(record.intent.target)}`："
        f"`{record.state.value}`，操作键 `{record.intent.operation_key}`"
        for record in unresolved_operations
    ] or ["- 无未决操作记录；仍需先确认远端目标状态。"]
    if storage_error is not None:
        operation_lines = ["- 恢复账本不可用，未决写入状态未知；请先核对远端。"]
    diagnostic = sanitize_recovery_diagnostic(storage_error or recovery_run.error_summary)
    report_text = "\n".join(
        [
            f"# Agent Runner Issue #{issue.number} 恢复报告",
            "",
            f"- 状态：{status_line}",
            f"- 失败步骤：`{issue_kind}` / `{recovery_run.failure_category.value}`",
            f"- 诊断：{diagnostic}",
            "- 已完成成果：保留故障前已落盘的 worktree、commit 与通过验证的阶段；未持久化的内容不会被视为已完成。",
            "- 未知或未完成的对外写入：",
            *operation_lines,
            "- 已尝试处理：单次 gh 调用最多 5 次 / 60 秒；最多 6 次调度恢复，计时 30 分钟，已知限流等待累计最多额外 60 分钟。",
            f"- 下一步：{next_step}",
            f"- 恢复入口：`kc run --issue {issue.number}`；发布恢复也可用 `kc recover --issue {issue.number}`。",
            "- 通知状态：待投递；本地报告已保存，通知成功前不会标记为已送达。",
        ]
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = report_path.with_suffix(f"{report_path.suffix}.tmp")
    temp_path.write_text(report_text, encoding="utf-8")
    temp_path.replace(report_path)
    return report_path, report_text


def _recovery_next_step(category: RecoveryFailureCategory, issue_number: int) -> str:
    """根据故障类别给出人工可执行的恢复建议。"""
    if category is RecoveryFailureCategory.AUTH:
        return (
            "检查 `gh auth status`、组织 SSO 与仓库写权限；恢复权限后先查看未决操作，"
            f"再运行 `kc run --issue {issue_number}`。"
        )
    if category is RecoveryFailureCategory.OUTCOME_UNKNOWN:
        return (
            "按操作键核对 GitHub 对端对象；确认已创建则保留现状，确认未创建且目标可安全补发后，"
            f"运行 `kc run --issue {issue_number}`。"
        )
    if category is RecoveryFailureCategory.FATAL_STATE:
        return (
            "检查恢复 SQLite 文件和磁盘状态；先备份现场并核对未知写入，修复存储后再运行 "
            f"`kc run --issue {issue_number}`。"
        )
    return (
        "检查 GitHub 服务状态、网络与限流恢复时间；故障恢复后运行 "
        f"`kc run --issue {issue_number}`，runner 会先对账未决操作。"
    )
