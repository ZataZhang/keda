"""通过真实 kc 子进程验证只读失败诊断。"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.core.shared.interfaces.runner_console import AttemptRecord, RunRecord
from backend.infrastructure.persistence.console_store import SqliteConsoleStore

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def ledger_path(tmp_path: Path) -> Path:
    """为子进程指定与本机配置隔离的账本。"""
    db_path = tmp_path / "console.db"
    (tmp_path / "config.toml").write_text(
        f"[agent_runner.console]\nhistory_db_path = {json.dumps(str(db_path))}\n",
        encoding="utf-8",
    )
    return db_path


@pytest.fixture
def run_failures(ledger_path: Path) -> Callable[..., subprocess.CompletedProcess[str]]:
    """使用真实 console script，无仓库初始化或 GitHub 替身。"""

    def invoke(*options: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "uv",
                "run",
                "--no-sync",
                "--project",
                str(_PROJECT_ROOT),
                "kc",
                "daemon",
                "failures",
                *options,
            ],
            cwd=ledger_path.parent,
            env={
                **os.environ,
                "KEDACODE_CONFIG": str(ledger_path.parent / "config.toml"),
                "COLUMNS": "160",
            },
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=30,
        )

    return invoke


@pytest.fixture
def seeded_ledger(ledger_path: Path) -> tuple[str, str]:
    """跨日期灌入真实运行和尝试账本，包含 UTC 午夜边界。"""
    today = datetime.now(timezone.utc).date()
    late_day = today - timedelta(days=7)
    early_day = late_day - timedelta(days=1)
    store = SqliteConsoleStore(ledger_path)
    run_samples = (
        ("project", 42, "failed", "HTTP 429 rate limit", f"{early_day}T23:59:59.999999Z"),
        ("project", 42, "blocked", "Final verification blocked", f"{late_day}T00:00:00Z"),
        ("project", 42, "failed", "Pre-PR review loop failed", f"{late_day}T00:00:00.250000+00:00"),
        ("project", 43, "completed", None, f"{late_day}T13:00:00Z"),
        ("other", 42, "failed", "Harness gate validation", f"{late_day}T14:00:00Z"),
        ("project", 44, "failed", "Failed after 3 attempts.", f"{early_day}T12:00:00Z"),
        ("project", 44, "failed", "Command not found", f"{early_day}T14:00:00Z"),
        ("project", 44, "failed", "Unknown failure [literal]", f"{early_day}T15:00:00Z"),
    )
    for repo_id, issue_number, outcome, summary, started_at in run_samples:
        store.append_run(
            RunRecord(
                repo_id=repo_id,
                repo_path="/project",
                issue_number=issue_number,
                trigger="cli_daemon",
                agent="codex",
                outcome=outcome,
                error_summary=summary,
                started_at=started_at,
                finished_at=started_at,
                duration_seconds=0.0,
            )
        )
    attempt_samples = (
        ("project", "codex", "provider_capacity", "HTTP 429", f"{early_day}T23:59:59.999999Z"),
        ("project", "codex", "transient", "Socket connection was closed", f"{late_day}T00:00:00Z"),
        ("project", "codex", "success", "", f"{late_day}T01:00:00Z"),
        ("other", "claude", "transient", "400 invalid request", f"{late_day}T02:00:00Z"),
    )
    for repo_id, agent, failure_type, detail, started_at in attempt_samples:
        store.append_attempt(
            AttemptRecord(
                repo_id=repo_id,
                issue_number=42,
                agent=agent,
                failure_type=failure_type,
                detail=detail,
                started_at=started_at,
                finished_at=started_at,
                duration_seconds=0.0,
                attempt_number=1,
                recovered=False,
            )
        )
    return early_day.isoformat(), late_day.isoformat()


def test_failure_diagnostics_in_table_and_json(
    run_failures: Callable[..., subprocess.CompletedProcess[str]],
    seeded_ledger: tuple[str, str],
) -> None:
    """rv-3 通过真实 CLI 检查表格和 JSON 的运行、归因、反复失败和渠道统计。"""
    table_process = run_failures("--days", "14")
    json_process = run_failures("--days", "14", "--json")
    assert table_process.returncode == json_process.returncode == 0, (
        table_process.stderr,
        json_process.stderr,
    )
    diagnostics = json.loads(json_process.stdout)
    assert (
        diagnostics["total_runs"],
        diagnostics["completed"],
        diagnostics["failed"],
        diagnostics["blocked"],
        diagnostics["completion_rate"],
    ) == (8, 1, 6, 1, 0.125)
    assert {cause["cause"]: cause["count"] for cause in diagnostics["causes"]} == {
        "harness_gate_validation": 1,
        "validation_or_review_blocked": 1,
        "pre_pr_review_loop": 1,
        "provider_quota_or_network": 1,
        "runner_or_config_error": 1,
        "exhausted_retries": 1,
        "other": 1,
    }
    assert next(cause for cause in diagnostics["causes"] if cause["cause"] == "other")[
        "example"
    ] == ("Unknown failure [literal]")
    repeated = diagnostics["repeated_issues"]
    assert [issue["issue_number"] for issue in repeated] == [42, 44]
    assert repeated[0] == {
        "repo_id": "project",
        "issue_number": 42,
        "total_runs": 3,
        "failed": 2,
        "blocked": 1,
        "non_completed": 3,
        "latest_error_summary": "Pre-PR review loop failed",
    }
    codex = next(agent for agent in diagnostics["agents"] if agent["agent"] == "codex")
    assert codex == {
        "agent": "codex",
        "total_attempts": 3,
        "failed_attempts": 2,
        "failure_rate": 2 / 3,
        "provider_or_network_failures": 2,
        "provider_capacity_failures": 1,
        "network_failures": 1,
    }
    assert diagnostics["agents"][0]["provider_or_network_failures"] == 0
    for displayed in ("12.5%", "pre_pr_review_loop", "#42", "codex", "66.7%", "Unknown failure"):
        assert displayed in table_process.stdout


def test_failure_diagnostics_date_bounds(
    run_failures: Callable[..., subprocess.CompletedProcess[str]],
    seeded_ledger: tuple[str, str],
) -> None:
    """UTC 窗口排除前一天最后一刻并包含当天第一条记录。"""
    early, late = seeded_ledger
    later_process = run_failures(
        "--since",
        late,
        "--until",
        late,
        "--repo",
        "project",
        "--days",
        "1",
        "--json",
    )
    assert later_process.returncode == 0, later_process.stderr
    later = json.loads(later_process.stdout)
    assert later["total_runs"] == 3
    assert later["repeated_issues"] == []
    assert later["agents"][0]["provider_capacity_failures"] == 0
    assert later["agents"][0]["network_failures"] == 1
    early_process = run_failures("--until", early, "--repo", "project", "--json")
    assert early_process.returncode == 0, early_process.stderr
    earlier = json.loads(early_process.stdout)
    assert earlier["total_runs"] == 4
    assert earlier["agents"][0]["provider_capacity_failures"] == 1
    assert earlier["agents"][0]["network_failures"] == 0
    threshold_process = run_failures(
        "--since",
        late,
        "--repeat-threshold",
        "2",
        "--repo",
        "project",
        "--json",
    )
    assert threshold_process.returncode == 0, threshold_process.stderr
    assert json.loads(threshold_process.stdout)["repeated_issues"][0]["issue_number"] == 42


@pytest.mark.parametrize(
    "options",
    [
        ("--since", "2026-02-30"),
        ("--until", "20261201"),
        ("--since", "2026-12-02", "--until", "2026-12-01"),
    ],
)
def test_failure_diagnostics_rejects_invalid_dates(
    run_failures: Callable[..., subprocess.CompletedProcess[str]],
    options: tuple[str, ...],
) -> None:
    """非法日期和倒序窗口返回用法错误。"""
    failed_process = run_failures(*options, "--json")
    assert failed_process.returncode == 2
    assert "Invalid failure diagnostics window" in failed_process.stderr
    assert not failed_process.stdout


@pytest.mark.parametrize("ledger_kind", ["missing", "blank", "no_matching_repo"])
def test_failure_diagnostics_empty_history(
    run_failures: Callable[..., subprocess.CompletedProcess[str]],
    ledger_path: Path,
    ledger_kind: str,
) -> None:
    """rv-4 缺失账本、空白 SQLite 与无匹配仓库均返回空结果。"""
    if ledger_kind == "blank":
        ledger_path.touch()
    elif ledger_kind == "no_matching_repo":
        store = SqliteConsoleStore(ledger_path)
        timestamp = datetime.now(timezone.utc).isoformat()
        store.append_run(
            RunRecord(
                repo_id="project",
                repo_path="/project",
                issue_number=42,
                trigger="cli_daemon",
                agent="codex",
                outcome="failed",
                error_summary="Verification blocked",
                started_at=timestamp,
                finished_at=timestamp,
                duration_seconds=0.0,
            )
        )
    before = ledger_path.read_bytes() if ledger_path.exists() else None
    completed_process = run_failures("--repo", "nonexistent", "--json")
    assert completed_process.returncode == 0, completed_process.stderr
    diagnostics = json.loads(completed_process.stdout)
    assert diagnostics["total_runs"] == diagnostics["completion_rate"] == 0
    assert diagnostics["causes"] == diagnostics["repeated_issues"] == diagnostics["agents"] == []
    assert (ledger_path.read_bytes() if ledger_path.exists() else None) == before
    human_process = run_failures("--repo", "nonexistent")
    assert human_process.returncode == 0
    assert "No failed or blocked runs in this window." in human_process.stdout
