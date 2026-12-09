"""`kc events` 的真实 Typer CLI 与临时 SQLite 集成测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from time import monotonic
from types import SimpleNamespace

from typer.testing import CliRunner

from backend.api import cli_typer_events
from backend.api.cli_typer_app import app
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from backend.infrastructure.persistence.console_store_history import AuditEntry
from backend.infrastructure.persistence.console_store_invocations import InvocationEventRecord
from backend.infrastructure.persistence.console_store_lifecycle import (
    PrdLifecycleEventRecord,
    PrdLifecycleRunRecord,
)


def test_events_cli_pages_filters_and_emits_all_three_sources(tmp_path, monkeypatch) -> None:
    """真实 CLI 输出 NDJSON，支持三源分页与过滤。"""
    sqlite_store = SqliteConsoleStore(tmp_path / "console.db")
    sqlite_store.append_invocation_event(
        InvocationEventRecord(
            run_id="run-1",
            event_key="inv-start",
            event_type="invocation_started",
            invocation_id="inv-1",
            repo_id="org/repo",
            issue_number=42,
            phase="build",
            role="builder",
            agent="codex",
            occurred_at="2026-12-09T10:00:00+00:00",
            detail_json='{"model":"test"}',
        )
    )
    sqlite_store.upsert_lifecycle_run(
        PrdLifecycleRunRecord(
            run_id="prd-run",
            repo_id="org/repo",
            prd_path="tasks/example.md",
            issue_number=42,
            trigger="manual",
            started_at="2026-12-09T10:00:01+00:00",
            finished_at=None,
            outcome=None,
            history_complete=True,
        )
    )
    sqlite_store.append_lifecycle_event(
        PrdLifecycleEventRecord(
            run_id="prd-run",
            event_key="claimed",
            event_type="claimed",
            phase="implementation",
            actor="runner",
            occurred_at="2026-12-09T10:00:01+00:00",
            detail_json="{}",
            status="running",
        )
    )
    sqlite_store.append_audit(
        AuditEntry(
            occurred_at="2026-12-09T10:00:02+00:00",
            actor="operator",
            action="audit_action",
            repo_id="org/repo",
            issue_number=42,
            params_json="{}",
            result="ok",
            detail=None,
        )
    )
    sqlite_store.append_audit(
        AuditEntry(
            occurred_at="2026-12-09T10:00:03+00:00",
            actor="operator",
            action="filtered_action",
            repo_id="another/repo",
            issue_number=9,
            params_json="{}",
            result="ok",
            detail=None,
        )
    )
    monkeypatch.setattr(
        cli_typer_events, "open_read_only_console_store", lambda _path: sqlite_store
    )
    monkeypatch.setattr(
        cli_typer_events,
        "get_agent_runner_settings",
        lambda: SimpleNamespace(
            console=SimpleNamespace(history_db_path=str(tmp_path / "console.db"))
        ),
    )
    cli_runner = CliRunner()

    first_page = cli_runner.invoke(app, ["events", "--limit", "2"])

    assert first_page.exit_code == 0, first_page.stderr
    first_events = [json.loads(line) for line in first_page.stdout.splitlines()]
    assert [event["source"] for event in first_events] == ["invocation", "prd_lifecycle"]
    assert first_events[0]["schema_version"] == "1"
    assert len(first_events) == 2
    followup_page = cli_runner.invoke(app, ["events", "--cursor", first_events[-1]["cursor"]])
    assert followup_page.exit_code == 0, followup_page.stderr
    followup_events = [json.loads(line) for line in followup_page.stdout.splitlines()]
    assert [event["source"] for event in followup_events] == ["audit", "audit"]

    filtered_page = cli_runner.invoke(
        app,
        ["events", "--repo-id", "org/repo", "--issue", "42", "--type", "invocation_started"],
    )
    assert filtered_page.exit_code == 0, filtered_page.stderr
    assert json.loads(filtered_page.stdout)["event_type"] == "invocation_started"
    assert json.loads(filtered_page.stdout)["repo_id"] == "org/repo"
    text_page = cli_runner.invoke(app, ["events", "--limit", "1", "--format", "text"])
    assert text_page.exit_code == 0, text_page.stderr
    assert "invocation_started [invocation]" in text_page.stdout


def test_events_cli_handles_empty_database_and_invalid_cursor(tmp_path, monkeypatch) -> None:
    """空库安静成功，坏游标报错且不写半条 JSON。"""
    sqlite_store = SqliteConsoleStore(tmp_path / "console.db")
    monkeypatch.setattr(
        cli_typer_events, "open_read_only_console_store", lambda _path: sqlite_store
    )
    monkeypatch.setattr(
        cli_typer_events,
        "get_agent_runner_settings",
        lambda: SimpleNamespace(
            console=SimpleNamespace(history_db_path=str(tmp_path / "console.db"))
        ),
    )
    cli_runner = CliRunner()

    empty_result = cli_runner.invoke(app, ["events"])
    invalid_result = cli_runner.invoke(app, ["events", "--cursor", "invalid_token"])
    invalid_limit_result = cli_runner.invoke(app, ["events", "--limit", "0"])

    assert empty_result.exit_code == 0
    assert empty_result.stdout == ""
    assert invalid_result.exit_code != 0
    assert invalid_result.stdout == ""
    assert "无效的事件游标" in invalid_result.stderr
    assert invalid_limit_result.exit_code != 0
    assert invalid_limit_result.stdout == ""


def test_follow_cli_observes_event_written_by_separate_connection(tmp_path) -> None:
    """--follow 从另一 SQLite 连接感知新行并按 max-events 退出。"""
    database_path = tmp_path / "follow.db"
    SqliteConsoleStore(database_path)
    isolated_config_path = tmp_path / "config.toml"
    isolated_config_path.write_text(
        "[agent_runner.console]\nhistory_db_path = " + json.dumps(str(database_path)) + "\n",
        encoding="utf-8",
    )
    write_script = (
        "import sys, time; from pathlib import Path; "
        "from backend.infrastructure.persistence.console_store import SqliteConsoleStore; "
        "from backend.infrastructure.persistence.console_store_history import AuditEntry; "
        "SqliteConsoleStore(sys.argv[1]).append_audit(AuditEntry("
        "'2026-12-09T10:00:00+00:00','writer','follow_probe','repo',42,'{}','ok',None)); "
        "Path(sys.argv[2]).write_text(str(time.monotonic()), encoding='utf-8')"
    )
    process_env = dict(os.environ)
    process_env["KEDACODE_CONFIG"] = str(isolated_config_path)
    written_at_path = tmp_path / "written-at.txt"
    follow_process = subprocess.Popen(
        ["kc", "events", "--follow", "--max-events", "1", "--timeout", "15", "--interval", "0.05"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=process_env,
    )
    try:
        # 先让真实 CLI 完成冷启动，再写入事件，确保计时只覆盖跟随延迟。
        time.sleep(5)
        subprocess.run(
            [sys.executable, "-c", write_script, str(database_path), str(written_at_path)],
            check=True,
            env=process_env,
            capture_output=True,
            text=True,
        )
        follow_stdout, follow_stderr = follow_process.communicate(timeout=3)
        follow_elapsed_seconds = monotonic() - float(written_at_path.read_text(encoding="utf-8"))
    except BaseException:
        follow_process.kill()
        follow_process.communicate()
        raise

    assert follow_process.returncode == 0, follow_stderr
    follow_event = json.loads(follow_stdout)
    assert follow_event["event_type"] == "follow_probe"
    assert follow_event["repo_id"] == "repo"
    assert follow_elapsed_seconds < 2
