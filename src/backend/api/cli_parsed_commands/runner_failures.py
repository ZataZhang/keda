"""Runner 失败诊断的命令行窗口解析和呈递。"""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone

from rich.table import Table
from rich.text import Text

from backend.api.cli_console import console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.use_cases.agent_runner_factory import open_read_only_console_store
from backend.core.use_cases.console_stats import FailureDiagnostics, build_failure_diagnostics


def _parse_failure_date(date_text: str | None) -> date | None:
    """严格解析 ISO 日历日期。"""
    if date_text is None:
        return None
    parsed_date = date.fromisoformat(date_text)
    if parsed_date.isoformat() != date_text:
        raise ValueError(f"Expected YYYY-MM-DD: {date_text}")
    return parsed_date


def _summarize_cell(text: str | None, max_length: int = 100) -> str:
    """将多行错误信息压缩为适合终端表格阅读的单行摘要。"""
    if not text:
        return ""
    compact_text = " ".join(text.split())
    if len(compact_text) <= max_length:
        return compact_text
    return compact_text[: max_length - 1] + "…"


def _render_failure_diagnostics(diagnostics: FailureDiagnostics) -> None:
    """展示同一诊断结果的人读表格。"""
    overview = Table("Total", "Completed", "Failed", "Blocked", "Completion", title="Runs")
    overview.add_row(
        str(diagnostics.total_runs),
        str(diagnostics.completed),
        str(diagnostics.failed),
        str(diagnostics.blocked),
        f"{diagnostics.completion_rate:.1%}",
    )
    console.print(overview)
    if not diagnostics.causes:
        console.print("No failed or blocked runs in this window.")
    else:
        causes = Table("Cause", "Count", "Example", title="Failure and blocker causes")
        for cause in diagnostics.causes:
            causes.add_row(
                cause.cause, str(cause.count), Text(_summarize_cell(cause.example, max_length=90))
            )
        console.print(causes)

    repeated = Table(
        "Repository",
        "Issue",
        "Runs",
        "Non-completed",
        "Failed",
        "Blocked",
        "Latest error",
        title="Repeatedly non-completed Issues",
    )
    for issue in diagnostics.repeated_issues:
        repeated.add_row(
            Text(issue.repo_id),
            f"#{issue.issue_number}",
            str(issue.total_runs),
            str(issue.non_completed),
            str(issue.failed),
            str(issue.blocked),
            Text(_summarize_cell(issue.latest_error_summary, max_length=100)),
        )
    console.print(repeated)

    agents = Table(
        "Agent",
        "Attempts",
        "Failed",
        "Failure rate",
        "Provider",
        "Network",
        "Provider / network",
        title="Agent failures",
    )
    for agent in diagnostics.agents:
        agents.add_row(
            Text(agent.agent),
            str(agent.total_attempts),
            str(agent.failed_attempts),
            f"{agent.failure_rate:.1%}",
            str(agent.provider_capacity_failures),
            str(agent.network_failures),
            str(agent.provider_or_network_failures),
        )
    console.print(agents)


def run_daemon_failures_command(ctx: ParsedCommandContext) -> int:
    """读取本地账本并呈递指定 UTC 窗口的失败诊断。

    Args:
        ctx: CLI 参数和全局 Runner 配置。

    Returns:
        成功时返回 0。

    Raises:
        CliError: 查询窗口或阈值无效。
    """
    parsed = ctx.parsed
    try:
        if parsed.days < 1 or parsed.repeat_threshold < 1:
            raise ValueError("--days and --repeat-threshold must be positive integers.")
        since, until = _parse_failure_date(parsed.since), _parse_failure_date(parsed.until)
        if since is not None and until is not None and since > until:
            raise ValueError("--since must be on or before --until.")
        if since is None and until is None:
            now_utc = datetime.now(timezone.utc).replace(microsecond=0)
            started_from = (now_utc - timedelta(days=parsed.days)).isoformat()
            started_before = (now_utc + timedelta(seconds=1)).isoformat()
        else:
            started_from = f"{since}T00:00:00+00:00" if since else None
            started_before = (
                f"{until + timedelta(days=1)}T00:00:00+00:00"
                if until is not None and until < date.max
                else None
            )
    except (ValueError, OverflowError) as exc:
        raise CliError(
            f"Invalid failure diagnostics window: {exc}",
            code=ExitCode.USAGE,
            suggestion="kc daemon failures --help",
        ) from exc

    store = open_read_only_console_store(ctx.runner_settings.console.history_db_path)
    run_records, attempt_records = (
        store.list_failure_diagnostic_records(
            repo_id=ctx.repo_override,
            started_from=started_from,
            started_before=started_before,
        )
        if store is not None
        else ([], [])
    )
    diagnostics = build_failure_diagnostics(
        run_records,
        attempt_records,
        days=parsed.days,
        repeat_threshold=parsed.repeat_threshold,
    )
    payload = {
        **asdict(diagnostics),
        "repo_id": ctx.repo_override,
        "started_from": started_from,
        "started_before": started_before,
    }
    emit(
        payload,
        fmt=ctx.output_format,
        human_renderer=lambda: _render_failure_diagnostics(diagnostics),
    )
    return 0
