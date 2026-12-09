"""注册 `kc events` 只读事实流命令。"""

from __future__ import annotations

import logging
from typing import Annotated, Literal

import typer

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, render_cli_error
from backend.api.cli_output import emit_ndjson
from backend.api.cli_typer_app import app
from backend.api.cli_utils import format_local_display_time
from backend.core.shared.models.fact_events import FactEventQuery
from backend.core.use_cases.agent_runner_factory import (
    get_agent_runner_settings,
    open_read_only_console_store,
)
from backend.core.use_cases.fact_events import follow_fact_events, list_fact_events

_logger = logging.getLogger(__name__)


@app.command("events", help="以 NDJSON 或紧凑文本读取本地只读事实流。")
def events_command(
    cursor: Annotated[str | None, typer.Option("--cursor", help="从上次输出的游标续读。")] = None,
    repo_id: Annotated[str | None, typer.Option("--repo-id", help="按仓库标识过滤。")] = None,
    issue: Annotated[int | None, typer.Option("--issue", help="按 Issue 编号过滤。")] = None,
    run_id: Annotated[str | None, typer.Option("--run-id", help="按执行 run 标识过滤。")] = None,
    event_type: Annotated[str | None, typer.Option("--type", help="按事件类型精确过滤。")] = None,
    since: Annotated[
        str | None, typer.Option("--since", help="只读此 UTC 时间及之后事件。")
    ] = None,
    limit: Annotated[int, typer.Option("--limit", min=1, help="最大输出条数。")] = 50,
    output_format: Annotated[
        Literal["ndjson", "text"], typer.Option("--format", help="ndjson 或 text。")
    ] = "ndjson",
    follow: Annotated[bool, typer.Option("--follow", help="轮询并输出新增事件。")] = False,
    interval: Annotated[
        float, typer.Option("--interval", min=0.000001, help="跟随轮询间隔秒数。")
    ] = 1.0,
    max_events: Annotated[
        int | None, typer.Option("--max-events", min=1, help="跟随模式最大事件数。")
    ] = None,
    timeout: Annotated[
        float | None, typer.Option("--timeout", min=0.000001, help="跟随模式超时秒数。")
    ] = None,
) -> int:
    """输出本地已落盘的调用、生命周期和审计事实。

    Args:
        cursor: 可选不透明断点游标。
        repo_id: 可选仓库过滤值。
        issue: 可选 Issue 编号。
        run_id: 可选执行会话标识。
        event_type: 可选事件类型。
        since: 可选 ISO-8601 时间下界。
        limit: 单页最大行数。
        output_format: NDJSON 机器流或本地时区文本。
        follow: 是否轮询新事件。
        interval: 轮询间隔秒数。
        max_events: 可选总事件上限。
        timeout: 可选总等待时限。

    Returns:
        int: 成功返回 0。
    """
    query = FactEventQuery(
        repo_id=repo_id,
        issue_number=issue,
        run_id=run_id,
        event_type=event_type,
        since=since,
        limit=limit,
    )
    try:
        console_settings = get_agent_runner_settings().console
        store = open_read_only_console_store(console_settings.history_db_path)
        if follow:
            event_stream = follow_fact_events(
                store=store,
                cursor=cursor,
                query=query,
                interval=interval,
                max_events=max_events,
                timeout=timeout,
            )
        else:
            if max_events is not None or timeout is not None:
                raise ValueError("--max-events 和 --timeout 只能与 --follow 一起使用")
            event_stream = iter(list_fact_events(store=store, cursor=cursor, query=query))
        for event in event_stream:
            event_payload = event.as_payload()
            if output_format == "ndjson":
                emit_ndjson([event_payload])
            else:
                event_local_time = format_local_display_time(event.occurred_at)
                issue_label = f"#{event.issue_number}" if event.issue_number is not None else "—"
                typer.echo(
                    f"{event_local_time} {event.repo_id or '—'} {issue_label} "
                    f"{event.event_type} [{event.source}]"
                )
        return 0
    except (ValueError, OSError) as error:
        exit_code = render_cli_error(
            CliError(f"kc events 参数或账本错误：{error}", code=ExitCode.USAGE),
            fmt="text",
        )
        raise typer.Exit(code=exit_code) from error
    except Exception as error:  # noqa: BLE001 - CLI 错误不输出 traceback 或部分事件。
        _logger.exception("读取本地事件账本失败")
        exit_code = render_cli_error(
            CliError("读取本地事件账本失败。", code=ExitCode.GENERAL), fmt="text"
        )
        raise typer.Exit(code=exit_code) from error
    except KeyboardInterrupt:
        return 0
