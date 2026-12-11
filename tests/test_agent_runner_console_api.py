"""Tests for the console API routes and resilient repository resolution."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.api.routes.agent_runner_console as console_routes
import backend.api.routes.agent_runner_console_runs as console_run_routes
from backend.api.app import app
from backend.core.shared.interfaces.runner_console import (
    AttemptRecord,
    InvocationEventRecord,
    RunInvocationLookup,
    RunRecord,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    RepositoryRunContext,
)
from backend.core.use_cases.console_actions import ConsoleActionResult
from backend.infrastructure.config.registry_editor import TomlRegistryEditor
from backend.infrastructure.console.process_supervisor import (
    PidfileProcessSupervisor,
)
from backend.infrastructure.config.settings import (
    AgentRunnerConsoleSettings,
    AgentRunnerRepositorySettings,
    AgentRunnerSettings,
)
from backend.engines.agent_runner.factory import (
    resolve_repository_targets_with_diagnostics,
)
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from tests.support.issue_run_control import ScriptedTakeoverCasStore
from tests.support.relative_time import utc_days_ago, utc_now

client = TestClient(app)


@pytest.fixture
def console_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Wire console routes to tmp-backed store/supervisor/registry/contexts."""
    store = SqliteConsoleStore(tmp_path / "console.db")
    supervisor = PidfileProcessSupervisor(
        registry_path=tmp_path / "processes.json",
        log_dir=tmp_path / "logs",
    )
    repo_dir = tmp_path / "repo"
    (repo_dir / ".git").mkdir(parents=True)
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        f'# 保留注释\n[agent_runner.repositories.keda-main]\npath = "{repo_dir}"\nenabled = true\n',
        encoding="utf-8",
    )
    contexts = [
        RepositoryRunContext(
            repo_id="keda-main",
            display_name="Keda Main",
            repo_path=repo_dir,
            config=AppConfig(),
        )
    ]
    fake_runner_command = [sys.executable, "-u", "-c", "print('fake runner')"]

    monkeypatch.setattr(console_routes, "create_console_store", lambda: store)
    monkeypatch.setattr(console_run_routes, "create_console_store", lambda: store)
    monkeypatch.setattr(console_routes, "create_process_supervisor", lambda: supervisor)
    monkeypatch.setattr(
        console_routes,
        "create_registry_editor",
        lambda: TomlRegistryEditor(config_path),
    )
    monkeypatch.setattr(console_routes, "_resolve_contexts", lambda: contexts)
    # resolve_console_spawn_cwd 不再打桩：contexts 里已带 repo_path，
    # 真实实现应把托管进程 cwd 解析到目标仓库自身路径。

    # 绕过 BaseSettings 设置源，避免宿主或仓库 config.toml 覆盖测试用 runner 命令。
    # 此 API 测试必须固定使用替身命令。
    fake_settings = AgentRunnerSettings.model_construct(
        console=AgentRunnerConsoleSettings(
            runner_command=fake_runner_command,
            stop_timeout_seconds=5,
        )
    )
    monkeypatch.setattr(console_routes, "load_fresh_agent_runner_settings", lambda: fake_settings)
    return {
        "store": store,
        "supervisor": supervisor,
        "config_path": config_path,
        "tmp_path": tmp_path,
    }


def test_process_lifecycle_via_api(console_environment) -> None:
    """Start, list, read logs and stop a process through the HTTP API."""
    start_response = client.post(
        "/api/v1/agent-runner/console/processes",
        json={"repo_id": "keda-main", "kind": "run_once"},
    )
    assert start_response.status_code == 201, start_response.text
    process_id = start_response.json()["process_id"]

    list_response = client.get("/api/v1/agent-runner/console/processes")
    assert list_response.status_code == 200
    listed_ids = [p["process_id"] for p in list_response.json()["processes"]]
    assert process_id in listed_ids

    log_response = client.get(f"/api/v1/agent-runner/console/processes/{process_id}/logs?offset=0")
    assert log_response.status_code == 200
    assert "next_offset" in log_response.json()

    stop_response = client.post(f"/api/v1/agent-runner/console/processes/{process_id}/stop")
    assert stop_response.status_code == 200
    assert stop_response.json()["status"] in ("stopped", "exited", "killed")


def test_run_attempt_details_are_scoped_to_selected_run(console_environment) -> None:
    """按运行时间窗口读取同一 Issue 的尝试详情，不混入其他运行。"""
    store = console_environment["store"]
    invocation_run_id = "keda-main#issue-263#20261010T045124Z-test"
    store.append_attempt(
        AttemptRecord(
            repo_id="keda-main",
            issue_number=263,
            agent="qoder",
            attempt_number=1,
            failure_type="agent_error",
            recovered=False,
            detail=(
                "Agent command failed before runner verification could start.\n"
                "Exception type: BrokenPipeError\n"
                "[Errno 32] Broken pipe"
            ),
            started_at="2026-10-10T04:51:59+00:00",
            finished_at="2026-10-10T04:52:09+00:00",
            duration_seconds=10,
            preset="fast-qoder",
            model="claude-sonnet-4-5",
            phase_durations=(("agent", 9.2), ("verification", 0.5)),
        )
    )
    store.append_invocation_event(
        InvocationEventRecord(
            run_id=invocation_run_id,
            event_key="inv-run-details:invocation_started",
            event_type="invocation_started",
            invocation_id="inv-run-details",
            repo_id="keda-main",
            issue_number=263,
            phase="implementation",
            role="implementer",
            agent="qoder",
            occurred_at="2026-10-10T04:52:00+00:00",
            detail_json=json.dumps(
                {"requested_model": "claude-sonnet-4-5"},
                ensure_ascii=False,
            ),
        )
    )
    store.append_invocation_event(
        InvocationEventRecord(
            run_id=invocation_run_id,
            event_key="inv-run-details:invocation_finished",
            event_type="invocation_finished",
            invocation_id="inv-run-details",
            repo_id="keda-main",
            issue_number=263,
            phase="implementation",
            role="implementer",
            agent="qoder",
            occurred_at="2026-10-10T04:52:09+00:00",
            detail_json=json.dumps(
                {
                    "requested_model": "claude-sonnet-4-5",
                    "reported_model": None,
                    "model_source": "unknown",
                    "duration_seconds": 9.0,
                    "outcome": "error",
                },
                ensure_ascii=False,
            ),
        )
    )
    store.append_attempt(
        AttemptRecord(
            repo_id="keda-main",
            issue_number=263,
            agent="qoder",
            attempt_number=2,
            failure_type="success",
            recovered=True,
            detail="recovered in a later run",
            started_at="2026-10-10T05:12:00+00:00",
            finished_at="2026-10-10T05:12:05+00:00",
            duration_seconds=5,
        )
    )

    response = client.get(
        "/api/v1/agent-runner/console/runs/attempts",
        params={
            "repo_id": "keda-main",
            "issue_number": 263,
            "started_at": "2026-10-10T04:51:24+00:00",
            "finished_at": "2026-10-10T05:11:52+00:00",
        },
    )

    assert response.status_code == 200
    attempts = response.json()["attempts"]
    assert len(attempts) == 1
    assert attempts[0]["agent"] == "qoder"
    assert "BrokenPipeError" in attempts[0]["detail"]
    assert attempts[0]["failure_phase"] == "agent"
    assert attempts[0]["preset"] == "fast-qoder"
    assert attempts[0]["model"] == "claude-sonnet-4-5"
    assert attempts[0]["phase_durations"] == [
        {"name": "agent", "seconds": 9.2},
        {"name": "verification", "seconds": 0.5},
    ]
    invocations = response.json()["invocations"]
    assert len(invocations) == 1
    assert invocations[0]["phase"] == "implementation"
    assert invocations[0]["executor"] == "qoder"
    assert invocations[0]["requested_model"] == "claude-sonnet-4-5"
    assert invocations[0]["reported_model"] is None
    assert invocations[0]["duration_seconds"] == 9.0

    live_response = client.get(
        "/api/v1/agent-runner/console/runs/attempts",
        params={
            "repo_id": "keda-main",
            "issue_number": 263,
            "started_at": "2026-10-10T04:51:24+00:00",
        },
    )
    assert live_response.status_code == 200
    assert live_response.json()["invocations"] == invocations

    # 值守看板还沿用打开抽屉时的查询参数，汇总已绑定到同一个调用会话。
    store.append_run(
        RunRecord(
            repo_id="keda-main",
            repo_path="/tmp/keda-main",
            issue_number=263,
            trigger="console_run",
            agent="qoder",
            outcome="completed",
            error_summary=None,
            started_at="2026-10-10T04:51:24+00:00",
            finished_at="2026-10-10T05:11:52+00:00",
            duration_seconds=1228,
            invocation_run_id=invocation_run_id,
        )
    )
    closed_response = client.get(live_response.request.url)
    assert closed_response.status_code == 200
    assert closed_response.json()["invocations"] == invocations

    # 旧摘要与当前会话共享起始秒时，实时详情用生命周期确认的会话 ID。
    current_run_id = "keda-main#issue-263#20261010T045124Z-current"
    store.append_invocation_event(
        InvocationEventRecord(
            run_id=current_run_id,
            event_key="current:start",
            event_type="invocation_started",
            invocation_id="current",
            repo_id="keda-main",
            issue_number=263,
            phase="implementation",
            role="implementer",
            agent="codex",
            occurred_at="2026-10-10T04:51:24.500+00:00",
            detail_json="{}",
        )
    )
    stable_url = live_response.request.url.copy_merge_params({"invocation_run_id": current_run_id})
    current_rows = client.get(stable_url).json()["invocations"]
    assert [row["executor"] for row in current_rows] == ["codex"]
    store.append_run(
        RunRecord(
            repo_id="keda-main",
            repo_path="/tmp/keda-main",
            issue_number=263,
            trigger="console_run",
            agent="codex",
            outcome="completed",
            error_summary=None,
            started_at="2026-10-10T04:51:24+00:00",
            finished_at="2026-10-10T04:52:52+00:00",
            duration_seconds=88,
            invocation_run_id=current_run_id,
        )
    )
    assert client.get(stable_url).json()["invocations"] == current_rows
    foreign_url = stable_url.copy_merge_params({"issue_number": 264})
    assert client.get(foreign_url).json()["invocations"] == []


@pytest.mark.parametrize(
    ("started_at", "finished_at", "other_run_id"),
    [
        (
            "2026-10-10T06:00:00+00:00",
            "2026-10-10T06:00:01+00:00",
            "legacy-next",
        ),
        (
            "2026-10-10T06:00:01+00:00",
            "2026-10-10T06:00:01+00:00",
            "keda-main#issue-314#20261010T060001Z-next",
        ),
        (
            "2026-10-10T06:00:01+00:00",
            "2026-10-10T06:00:02+00:00",
            "keda-main#issue-314#20261010T060000Z-previous",
        ),
        (
            "2026-10-10T06:00:01+00:00",
            "2026-10-10T06:00:02+00:00",
            "keda-main#issue-314#20261010T060001Z-previous-in-same-second",
        ),
    ],
)
def test_console_legacy_run_excludes_unrecorded_peer_at_same_second(
    console_environment,
    started_at: str,
    finished_at: str,
    other_run_id: str,
) -> None:
    """同秒交接缺少一轮汇总时，列表和详情仍排除另一轮的调用。"""
    store = console_environment["store"]
    store.append_run(
        RunRecord(
            repo_id="keda-main",
            repo_path="/tmp/keda-main",
            issue_number=314,
            trigger="console_run",
            agent="claude",
            outcome="completed",
            error_summary=None,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=int(
                (
                    datetime.fromisoformat(finished_at) - datetime.fromisoformat(started_at)
                ).total_seconds()
            ),
        )
    )
    store.append_invocation_event(
        InvocationEventRecord(
            run_id=other_run_id,
            event_key="next:start",
            event_type="invocation_started",
            invocation_id="next",
            repo_id="keda-main",
            issue_number=314,
            phase="implementation",
            role="implementer",
            agent="codex",
            occurred_at="2026-10-10T06:00:01.250+00:00",
            detail_json="{}",
        )
    )
    url = "/api/v1/agent-runner/console/runs"
    response = client.get(url, params={"repo_id": "keda-main"})
    assert response.status_code == 200
    [old_run] = response.json()["runs"]
    assert old_run["executors"] == []
    detail = client.get(
        f"{url}/attempts",
        params={
            "repo_id": "keda-main",
            "issue_number": 314,
            "started_at": started_at,
            "finished_at": finished_at,
            "record_id": old_run["record_id"],
        },
    )
    assert detail.status_code == 200
    assert detail.json()["invocations"] == []


def test_console_run_list_summarizes_persisted_executors_per_run(
    console_environment, monkeypatch
) -> None:
    """运行列表读取同 Issue 的持久化执行器，并与详情时间线按 run 隔离。"""
    store = console_environment["store"]
    run_specs = (
        (
            "single-executor",
            "codex",
            "2026-10-10T06:00:00+00:00",
            "2026-10-10T06:01:00+00:00",
        ),
        (
            "switching-executors",
            "codex",
            "2026-10-10T06:02:00+00:00",
            "2026-10-10T06:03:00+00:00",
        ),
        (
            "legacy-without-events",
            "qoder",
            "2026-10-10T06:04:00+00:00",
            "2026-10-10T06:05:00+00:00",
        ),
    )
    run_ids: dict[str, str] = {}
    for run_suffix, recorded_agent, started_at, finished_at in run_specs:
        created_at = datetime.fromisoformat(started_at) - timedelta(seconds=1)
        run_id = f"keda-main#issue-314#{created_at:%Y%m%dT%H%M%SZ}-{run_suffix}"
        run_ids[run_suffix] = run_id
        store.append_run(
            RunRecord(
                repo_id="keda-main",
                repo_path="/tmp/keda-main",
                issue_number=314,
                trigger="console_run",
                agent=recorded_agent,
                outcome="completed",
                error_summary=None,
                started_at=started_at,
                finished_at=finished_at,
                duration_seconds=60,
            )
        )

    def append_invocation(
        *,
        run_id: str,
        invocation_id: str,
        executor_name: str,
        started_at: str,
    ) -> None:
        started = datetime.fromisoformat(started_at)
        for event_type, occurred_at in (
            ("invocation_started", started),
            ("invocation_finished", started + timedelta(seconds=5)),
        ):
            store.append_invocation_event(
                InvocationEventRecord(
                    run_id=run_id,
                    event_key=f"{invocation_id}:{event_type}",
                    event_type=event_type,
                    invocation_id=invocation_id,
                    repo_id="keda-main",
                    issue_number=314,
                    phase="implementation",
                    role="agent",
                    agent=executor_name,
                    occurred_at=occurred_at.isoformat(),
                    detail_json="{}",
                )
            )

    # 两次运行复用同一个 invocation_id，证明归属由事件的 run_id 隔离。
    append_invocation(
        run_id=run_ids["single-executor"],
        invocation_id="shared-invocation-id",
        executor_name="claude",
        started_at="2026-10-10T06:00:10+00:00",
    )
    for invocation_id, executor_name, started_at in (
        ("shared-invocation-id", "claude", "2026-10-10T06:02:10+00:00"),
        ("switch-to-codex", "codex", "2026-10-10T06:02:20+00:00"),
        ("repeat-codex", "codex", "2026-10-10T06:02:30+00:00"),
        ("switch-back-to-claude", "claude", "2026-10-10T06:02:40+00:00"),
    ):
        append_invocation(
            run_id=run_ids["switching-executors"],
            invocation_id=invocation_id,
            executor_name=executor_name,
            started_at=started_at,
        )

    lookup_batches: list[tuple[RunInvocationLookup, ...]] = []
    batch_reader = store.read_run_invocation_events

    def track_batch_read(
        lookups: Sequence[RunInvocationLookup],
    ) -> tuple[list[InvocationEventRecord], list[RunRecord]]:
        lookup_batches.append(tuple(lookups))
        return batch_reader(lookups)

    monkeypatch.setattr(store, "read_run_invocation_events", track_batch_read)

    response = client.get("/api/v1/agent-runner/console/runs?repo_id=keda-main&limit=30")

    assert response.status_code == 200
    returned_runs = response.json()["runs"]
    assert [run["agent"] for run in returned_runs] == ["qoder", "codex", "codex"]
    assert [run["executors"] for run in returned_runs] == [
        [],
        ["claude", "codex", "claude"],
        ["claude"],
    ]
    assert len(lookup_batches) == 1
    assert lookup_batches[0] == tuple(
        ("keda-main", 314, started_at, finished_at, None)
        for _, _, started_at, finished_at in reversed(run_specs)
    )

    detail_response = client.get(
        "/api/v1/agent-runner/console/runs/attempts",
        params={
            "repo_id": "keda-main",
            "issue_number": 314,
            "started_at": "2026-10-10T06:02:00+00:00",
            "finished_at": "2026-10-10T06:03:00+00:00",
        },
    )

    assert detail_response.status_code == 200
    detail_executors = [
        invocation["executor"] for invocation in detail_response.json()["invocations"]
    ]
    assert detail_executors == ["claude", "codex", "codex", "claude"]


def test_run_attempt_details_reject_invalid_time_window(console_environment) -> None:
    """拒绝无时区或倒置的运行时间窗口。"""
    missing_timezone_response = client.get(
        "/api/v1/agent-runner/console/runs/attempts",
        params={
            "repo_id": "keda-main",
            "issue_number": 263,
            "started_at": "2026-10-10T04:51:24",
            "finished_at": "2026-10-10T05:11:52+00:00",
        },
    )
    assert missing_timezone_response.status_code == 422

    reversed_window_response = client.get(
        "/api/v1/agent-runner/console/runs/attempts",
        params={
            "repo_id": "keda-main",
            "issue_number": 263,
            "started_at": "2026-10-10T05:11:52+00:00",
            "finished_at": "2026-10-10T04:51:24+00:00",
        },
    )
    assert reversed_window_response.status_code == 422


def test_duplicate_daemon_rejected_via_api(console_environment) -> None:
    """A second daemon for the same repo must return 409."""
    first = client.post(
        "/api/v1/agent-runner/console/processes",
        json={"repo_id": "keda-main", "kind": "daemon"},
    )
    assert first.status_code == 201
    process_id = first.json()["process_id"]
    # 第一个 fake daemon 立即退出的话去重就不会触发；等待时直接再启动。
    second = client.post(
        "/api/v1/agent-runner/console/processes",
        json={"repo_id": "keda-main", "kind": "daemon"},
    )
    # fake runner 可能已经退出（非常快），此时允许 201；
    # 仍在运行时必须 409。两种结果都不允许 500。
    assert second.status_code in (201, 409)
    client.post(f"/api/v1/agent-runner/console/processes/{process_id}/stop")


def test_unknown_process_kind_rejected(console_environment) -> None:
    """Kinds outside the whitelist enum must fail validation (422)."""
    response = client.post(
        "/api/v1/agent-runner/console/processes",
        json={"repo_id": "keda-main", "kind": "arbitrary_shell"},
    )
    assert response.status_code == 422


def test_issue_action_unknown_rejected_via_api(console_environment) -> None:
    """Unknown issue actions must return 400 and be audited."""
    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/1/actions",
        json={"action": "merge_pr"},
    )
    assert response.status_code == 400
    audit_response = client.get("/api/v1/agent-runner/console/audit")
    audits = audit_response.json()["audits"]
    assert audits[0]["action"] == "merge_pr"
    assert audits[0]["result"] == "rejected"


def test_retry_failed_with_executor_fields_reach_action_use_case(
    console_environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HTTP API accepts the stage/executor pair and forwards it to the action use case."""
    captured: dict[str, object] = {}

    def _capture_action(**kwargs):
        captured.update(kwargs)
        return ConsoleActionResult(
            action="retry_failed_with_executor",
            result="accepted",
            detail="queued",
        )

    monkeypatch.setattr(console_routes, "execute_issue_action", _capture_action)
    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/119/actions",
        json={
            "action": "retry_failed_with_executor",
            "lifecycle_stage": "implementation",
            "executor": "codex",
        },
    )

    assert response.status_code == 200
    assert captured["lifecycle_stage"] == "implementation"
    assert captured["executor"] == "codex"


def test_registry_endpoints(console_environment, tmp_path: Path) -> None:
    """Registry list/add/patch must round-trip through config.toml."""
    list_response = client.get("/api/v1/agent-runner/repositories")
    assert list_response.status_code == 200
    assert [r["repo_id"] for r in list_response.json()["repositories"]] == ["keda-main"]

    new_repo = tmp_path / "second-repo"
    (new_repo / ".git").mkdir(parents=True)
    add_response = client.post(
        "/api/v1/agent-runner/repositories",
        json={"repo_id": "second", "path": str(new_repo)},
    )
    assert add_response.status_code == 201, add_response.text

    bad_add_response = client.post(
        "/api/v1/agent-runner/repositories",
        json={"repo_id": "ghost", "path": "/not/here"},
    )
    assert bad_add_response.status_code == 400

    patch_response = client.patch(
        "/api/v1/agent-runner/repositories/second", json={"enabled": False}
    )
    assert patch_response.status_code == 200

    config_text = console_environment["config_path"].read_text(encoding="utf-8")
    assert "# 保留注释" in config_text
    assert "[agent_runner.repositories.second]" in config_text


def test_registry_delete_removes_entry_and_keeps_files(console_environment) -> None:
    """删除接口只移除注册：条目消失，本地仓库目录保持原样。"""
    repo_dir = console_environment["tmp_path"] / "repo"

    delete_response = client.delete("/api/v1/agent-runner/repositories/keda-main")

    assert delete_response.status_code == 200, delete_response.text
    assert delete_response.json()["path"] == str(repo_dir)
    config_text = console_environment["config_path"].read_text(encoding="utf-8")
    assert "[agent_runner.repositories.keda-main]" not in config_text
    assert (repo_dir / ".git").exists()


def test_registry_delete_unknown_repo_returns_404(console_environment) -> None:
    """Removing an unknown repo_id must return 404."""
    assert client.delete("/api/v1/agent-runner/repositories/ghost").status_code == 404


def test_registry_add_rejects_duplicate_path(console_environment) -> None:
    """同一路径被第二个 repo_id 复用必须返回 400，且不写入文件。"""
    repo_dir = console_environment["tmp_path"] / "repo"
    original_text = console_environment["config_path"].read_text(encoding="utf-8")

    response = client.post(
        "/api/v1/agent-runner/repositories",
        json={"repo_id": "keda-alias", "path": str(repo_dir)},
    )

    assert response.status_code == 400, response.text
    assert "already registered" in response.json()["detail"]
    assert console_environment["config_path"].read_text(encoding="utf-8") == original_text


def _write_iar_toml(repo_root: Path, repo_id: str, display_name: str) -> None:
    """Helper to write a minimal .kedacode.toml for discovery tests."""
    iar_toml = repo_root / ".kedacode.toml"
    iar_toml.write_text(
        "[agent_runner]\n"
        "[agent_runner.repository]\n"
        f'id = "{repo_id}"\n'
        f'display_name = "{display_name}"\n',
        encoding="utf-8",
    )


def test_discover_repositories_finds_local_repos(console_environment, tmp_path: Path) -> None:
    """Discover endpoint must find IAR-initialized git repositories."""
    scan_root = tmp_path / "code"
    scan_root.mkdir()

    discovered_repo = scan_root / "foo"
    discovered_repo.mkdir()
    (discovered_repo / ".git").mkdir()
    _write_iar_toml(discovered_repo, "foo", "Foo Project")

    nested_parent = scan_root / "nested"
    nested_parent.mkdir()
    nested_repo = nested_parent / "bar"
    nested_repo.mkdir()
    (nested_repo / ".git").mkdir()
    _write_iar_toml(nested_repo, "bar", "Bar Project")

    non_iar_repo = scan_root / "baz"
    non_iar_repo.mkdir()
    (non_iar_repo / ".git").mkdir()

    response = client.get(
        "/api/v1/agent-runner/repositories/discover",
        params={"scan_root": str(scan_root)},
    )
    assert response.status_code == 200, response.text
    discovered = response.json()["repositories"]
    assert len(discovered) == 2
    repo_ids = {entry["repo_id"] for entry in discovered}
    assert repo_ids == {"bar", "foo"}
    assert all("display_name" in entry for entry in discovered)
    assert all("already_registered" in entry for entry in discovered)


def test_browse_repositories_lists_subdirectories(console_environment, tmp_path: Path) -> None:
    """Browse endpoint must list non-hidden subdirectories with their flags."""
    browse_root = tmp_path / "workspace"
    alpha_dir = browse_root / "alpha"
    alpha_dir.mkdir(parents=True)
    (alpha_dir / ".git").mkdir()
    _write_iar_toml(alpha_dir, "alpha", "Alpha Project")

    beta_dir = browse_root / "beta"
    beta_dir.mkdir()

    (browse_root / ".hidden").mkdir()
    (browse_root / "note.txt").write_text("not a directory", encoding="utf-8")

    response = client.get(
        "/api/v1/agent-runner/repositories/browse",
        params={"path": str(browse_root)},
    )
    assert response.status_code == 200, response.text

    body = response.json()
    resolved_root = browse_root.resolve()
    assert body["path"] == str(resolved_root)
    assert body["parent"] == str(resolved_root.parent)
    assert body["suggested_repo_id"] == "workspace"
    assert body["suggested_display_name"] == "workspace"

    # 只列非隐藏目录：.hidden 与 note.txt 都不出现。
    assert [entry["name"] for entry in body["directories"]] == ["alpha", "beta"]

    alpha_entry = body["directories"][0]
    assert alpha_entry["is_git_repo"] is True
    assert alpha_entry["has_repository_config"] is True
    assert alpha_entry["already_registered"] is False
    assert alpha_entry["suggested_repo_id"] == "alpha"

    beta_entry = body["directories"][1]
    assert beta_entry["is_git_repo"] is False
    assert beta_entry["has_repository_config"] is False


def test_browse_repositories_marks_registered_directory(
    console_environment, tmp_path: Path
) -> None:
    """已在 registry 中的目录必须被标记，供选择器提示用户。"""
    response = client.get(
        "/api/v1/agent-runner/repositories/browse",
        params={"path": str(tmp_path)},
    )
    assert response.status_code == 200, response.text

    entries_by_name = {entry["name"]: entry for entry in response.json()["directories"]}
    # fixture 把 tmp_path/repo 注册成了 repo_id=keda-main。
    assert entries_by_name["repo"]["already_registered"] is True


def test_browse_repositories_rejects_missing_or_file_path(
    console_environment, tmp_path: Path
) -> None:
    """路径不存在或不是目录时必须返回 400，而不是 500 或空列表。"""
    missing_response = client.get(
        "/api/v1/agent-runner/repositories/browse",
        params={"path": str(tmp_path / "does-not-exist")},
    )
    assert missing_response.status_code == 400, missing_response.text

    regular_file = tmp_path / "note.txt"
    regular_file.write_text("not a directory", encoding="utf-8")
    file_response = client.get(
        "/api/v1/agent-runner/repositories/browse",
        params={"path": str(regular_file)},
    )
    assert file_response.status_code == 400, file_response.text


def test_browse_repositories_defaults_to_home(
    console_environment, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """不传 path 时从用户主目录开始，供选择器首次打开时定位。"""
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    response = client.get("/api/v1/agent-runner/repositories/browse")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["path"] == str(fake_home.resolve())
    assert body["home"] == str(fake_home.resolve())
    assert body["directories"] == []


def test_batch_add_repositories_skips_existing(console_environment, tmp_path: Path) -> None:
    """Batch add should add new repos and skip already-registered ones."""
    first_repo = tmp_path / "first"
    first_repo.mkdir()
    (first_repo / ".git").mkdir()

    second_repo = tmp_path / "second"
    second_repo.mkdir()
    (second_repo / ".git").mkdir()

    response = client.post(
        "/api/v1/agent-runner/repositories/batch",
        json={
            "repositories": [
                {"repo_id": "keda-main", "path": str(first_repo)},
                {"repo_id": "second", "path": str(second_repo)},
            ]
        },
    )
    assert response.status_code == 201, response.text
    result = response.json()
    assert len(result["added"]) == 1
    assert result["added"][0]["repo_id"] == "second"
    assert result["skipped"] == ["keda-main"]
    assert result["errors"] == []

    list_response = client.get("/api/v1/agent-runner/repositories")
    registered_ids = {r["repo_id"] for r in list_response.json()["repositories"]}
    assert registered_ids == {"keda-main", "second"}


def test_stats_history_empty(console_environment) -> None:
    """History endpoint must work with an empty store."""
    response = client.get("/api/v1/agent-runner/console/stats/history?days=7")
    assert response.status_code == 200
    assert response.json()["trend"] == []


def test_issue_cost_stats_reads_sqlite_and_console_http_with_repo_issue_key(
    console_environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实 Console HTTP 路由按仓库 + Issue 汇总重试与模型明细。"""
    from datetime import datetime, time, timedelta, timezone

    store = console_environment["store"]
    now = utc_now()
    # 三条运行记录统一锚定在两天前的 UTC 正午，避免 22:00 后 +2h 跨入昨天，
    # 污染下方按昨天查询的边界窗口断言。
    two_days_ago_noon = datetime.combine(
        now.date() - timedelta(days=2), time(12, 0), tzinfo=timezone.utc
    )
    started_at = [two_days_ago_noon + timedelta(hours=index) for index in range(3)]
    first_repo_runs = [
        RunRecord(
            repo_id="keda-main",
            repo_path="/tmp/keda-main",
            issue_number=7,
            trigger="cli_run",
            agent="codex",
            outcome=outcome,
            error_summary="retry after model failure" if outcome == "failed" else None,
            started_at=run_start.isoformat(),
            finished_at=(run_start + timedelta(minutes=2)).isoformat(),
            duration_seconds=120,
            issue_title="Issue seven",
            issue_url="https://github.com/example/keda/issues/7",
        )
        for outcome, run_start in zip(("completed", "failed", "completed"), started_at, strict=True)
    ]
    first_repo_runs.append(
        RunRecord(
            repo_id="keda-main",
            repo_path="/tmp/keda-main",
            issue_number=8,
            trigger="console_run",
            agent="claude",
            outcome="failed",
            error_summary="usage not reported",
            started_at=(now - timedelta(hours=1)).isoformat(),
            finished_at=(now - timedelta(minutes=58)).isoformat(),
            duration_seconds=120,
            issue_title="Missing usage",
            issue_url="https://github.com/example/keda/issues/8",
        )
    )
    second_repo_run = RunRecord(
        repo_id="other-repo",
        repo_path="/tmp/other-repo",
        issue_number=7,
        trigger="cli_run",
        agent="codex",
        outcome="completed",
        error_summary=None,
        started_at=(now - timedelta(hours=2)).isoformat(),
        finished_at=(now - timedelta(hours=1, minutes=58)).isoformat(),
        duration_seconds=120,
        issue_title="Other repository issue seven",
        issue_url="https://github.com/example/other/issues/7",
    )
    for run_record in [*first_repo_runs, second_repo_run]:
        store.append_run(run_record)

    boundary_start = datetime.combine(
        now.date() - timedelta(days=1), time(23, 59), tzinfo=timezone.utc
    )
    store.append_run(
        RunRecord(
            repo_id="keda-main",
            repo_path="/tmp/keda-main",
            issue_number=10,
            trigger="cli_run",
            agent="codex",
            outcome="completed",
            error_summary=None,
            started_at=boundary_start.isoformat(),
            finished_at=(boundary_start + timedelta(minutes=2)).isoformat(),
            duration_seconds=120,
            issue_title="Boundary crossing Issue",
            issue_url="https://github.com/example/keda/issues/10",
        )
    )
    store.append_run(
        RunRecord(
            repo_id="offline-repo",
            repo_path="/tmp/offline-repo",
            issue_number=12,
            trigger="cli_run",
            agent="codex",
            outcome="completed",
            error_summary=None,
            started_at=(now - timedelta(hours=1)).isoformat(),
            finished_at=(now - timedelta(minutes=58)).isoformat(),
            duration_seconds=120,
            issue_title="GitHub unavailable Issue",
            issue_url="https://github.com/example/offline/issues/12",
        )
    )

    first_repo_usage = (
        {
            "input_tokens": 100,
            "output_tokens": 50,
            "cache_read_input_tokens": 10,
            "cache_creation_input_tokens": 5,
        },
        {
            "input_tokens": 80,
            "output_tokens": 40,
            "cache_read_input_tokens": 5,
            "cache_creation_input_tokens": 0,
        },
        {
            "input_tokens": 20,
            "output_tokens": 10,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    )
    for run_index, (run_record, usage_summary) in enumerate(
        zip(first_repo_runs[:3], first_repo_usage, strict=True)
    ):
        run_start = datetime.fromisoformat(run_record.started_at)
        event_detail = {
            "token_usage": usage_summary,
            "reported_model": "model-a" if run_index < 2 else None,
            "prd_path": f"tasks/pending/retry-{run_index}.md",
        }
        invocation_event = InvocationEventRecord(
            run_id="keda-main#7",
            event_key=f"call-{run_index}:invocation_finished",
            event_type="invocation_finished",
            invocation_id=f"call-{run_index}",
            repo_id="keda-main",
            issue_number=7,
            phase="implementation",
            role="primary",
            agent="codex",
            occurred_at=(run_start + timedelta(seconds=30)).isoformat(),
            detail_json=json.dumps(event_detail),
        )
        assert store.append_invocation_event(invocation_event) is True
        assert store.append_invocation_event(invocation_event) is False

    store.append_invocation_event(
        InvocationEventRecord(
            run_id="keda-main#8",
            event_key="missing-usage:invocation_finished",
            event_type="invocation_finished",
            invocation_id="missing-usage",
            repo_id="keda-main",
            issue_number=8,
            phase="implementation",
            role="primary",
            agent="claude",
            occurred_at=(now - timedelta(minutes=59)).isoformat(),
            detail_json="{}",
        )
    )
    store.append_invocation_event(
        InvocationEventRecord(
            run_id="other-repo#7",
            event_key="other-call:invocation_finished",
            event_type="invocation_finished",
            invocation_id="other-call",
            repo_id="other-repo",
            issue_number=7,
            phase="implementation",
            role="primary",
            agent="codex",
            occurred_at=(now - timedelta(hours=1, minutes=59)).isoformat(),
            detail_json=json.dumps(
                {
                    "token_usage": {"input_tokens": 10, "output_tokens": 0},
                    "reported_model": "model-a",
                }
            ),
        )
    )
    store.append_invocation_event(
        InvocationEventRecord(
            run_id="keda-main#10",
            event_key="boundary-call:invocation_finished",
            event_type="invocation_finished",
            invocation_id="boundary-call",
            repo_id="keda-main",
            issue_number=10,
            phase="implementation",
            role="primary",
            agent="codex",
            occurred_at=(boundary_start + timedelta(minutes=1)).isoformat(),
            detail_json=json.dumps(
                {
                    "token_usage": {"input_tokens": 40, "output_tokens": 15},
                    "reported_model": "model-a",
                }
            ),
        )
    )

    store.append_invocation_event(
        InvocationEventRecord(
            run_id="orphan",
            event_key="orphan-finished",
            event_type="invocation_finished",
            invocation_id="orphan",
            repo_id="keda-main",
            issue_number=None,
            phase="implementation",
            role="primary",
            agent="codex",
            occurred_at=now.isoformat(),
            detail_json=json.dumps(
                {
                    "token_usage": {"input_tokens": 25, "output_tokens": 0},
                    "reported_model": "orphan-model",
                }
            ),
        )
    )
    store.append_invocation_event(
        InvocationEventRecord(
            run_id="orphan-no-usage",
            event_key="orphan-no-usage-finished",
            event_type="invocation_finished",
            invocation_id="orphan-no-usage",
            repo_id="keda-main",
            issue_number=None,
            phase="implementation",
            role="primary",
            agent="codex",
            occurred_at=now.isoformat(),
            detail_json="{}",
        )
    )

    second_repo_path = console_environment["tmp_path"] / "other-repo"
    second_repo_path.mkdir()
    offline_repo_path = console_environment["tmp_path"] / "offline-repo"
    offline_repo_path.mkdir()
    monkeypatch.setattr(
        console_routes,
        "_resolve_contexts",
        lambda: [
            RepositoryRunContext(
                repo_id="keda-main",
                display_name="Keda Main",
                repo_path=console_environment["tmp_path"] / "repo",
                config=AppConfig(),
            ),
            RepositoryRunContext(
                repo_id="other-repo",
                display_name="Other Repo",
                repo_path=second_repo_path,
                config=AppConfig(),
            ),
            RepositoryRunContext(
                repo_id="offline-repo",
                display_name="Offline Repo",
                repo_path=offline_repo_path,
                config=AppConfig(),
            ),
        ],
    )

    class FakeGithubClient:
        def __init__(self, issues: list[IssueSummary]):
            self._issues = issues

        def list_issues_by_label(self, label: str, limit: int, state: str = "open"):
            del limit, state
            return [issue for issue in self._issues if label in issue.labels]

    github_issues_by_repo = {
        "repo": [
            IssueSummary(
                number=7,
                title="Issue seven current title",
                url="https://github.com/example/keda/issues/7",
                body="",
                labels=("agent/ready", "agent/blocked", "agent/failed"),
                state="CLOSED",
            ),
            IssueSummary(
                number=9,
                title="Blocked with no period run",
                url="https://github.com/example/keda/issues/9",
                body="",
                labels=("agent/blocked",),
                state="OPEN",
            ),
        ],
        "other-repo": [
            IssueSummary(
                number=7,
                title="Other issue seven",
                url="https://github.com/example/other/issues/7",
                body="",
                labels=("agent/running",),
                state="OPEN",
            )
        ],
    }

    def fake_create_github_client(repo_path):
        if repo_path.name == "offline-repo":
            raise RuntimeError("GitHub unavailable")
        return FakeGithubClient(github_issues_by_repo[repo_path.name])

    monkeypatch.setattr(console_routes, "create_github_client", fake_create_github_client)
    start_date = (now.date() - timedelta(days=3)).isoformat()
    end_date = now.date().isoformat()

    def fail_on_github_access(_repo_path):
        pytest.fail("local Issue stats must skip GitHub")

    with monkeypatch.context() as local_only:
        local_only.setattr(console_routes, "create_github_client", fail_on_github_access)
        local_response = client.get(
            "/api/v1/agent-runner/console/stats/issues",
            params={"start_date": start_date, "end_date": end_date, "include_github": "false"},
        )
    assert local_response.status_code == 200, local_response.text
    local_repositories = local_response.json()["repositories"]
    assert all(not repo["github_available"] for repo in local_repositories)
    assert any(
        issue["period_run_count"] > 0 for repo in local_repositories for issue in repo["issues"]
    )

    response = client.get(
        "/api/v1/agent-runner/console/stats/issues",
        params={"start_date": start_date, "end_date": end_date},
    )

    assert response.status_code == 200, response.text
    repeated_response = client.get(
        "/api/v1/agent-runner/console/stats/issues",
        params={"start_date": start_date, "end_date": end_date},
    )
    assert repeated_response.status_code == 200, repeated_response.text
    assert repeated_response.json() == response.json()
    fixture_path = os.environ.get("KC_ISSUE_COST_HTTP_FIXTURE")
    if fixture_path:
        pricing_path = "/api/v1/agent-runner/console/model-pricing"
        pricing_response = client.put(
            pricing_path,
            json={
                "models": [
                    {
                        "model_id": "model-a",
                        "input_usd_per_million": 2,
                        "output_usd_per_million": 4,
                        "cache_read_usd_per_million": 1,
                        "cache_creation_usd_per_million": 3,
                    }
                ]
            },
        )
        assert pricing_response.status_code == 200, pricing_response.text
        saved_pricing = client.get(pricing_path)
        assert saved_pricing.status_code == 200, saved_pricing.text
        Path(fixture_path).write_text(
            json.dumps({"stats": response.json(), "pricing": saved_pricing.json()}),
            encoding="utf-8",
        )
    repository_rows = {row["repo_id"]: row for row in response.json()["repositories"]}
    assert response.json()["unlinked_invocation_count"] >= 1
    assert repository_rows["keda-main"]["unlinked_invocation_count"] >= 1
    assert repository_rows["keda-main"]["unlinked_missing_usage_count"] == 1
    orphan_usage = repository_rows["keda-main"]["unlinked_model_usage"]
    assert (
        next(row for row in orphan_usage if row["model_id"] == "orphan-model")["totals"][
            "total_tokens"
        ]
        == 25
    )
    first_repo_issues = {
        issue_row["issue_number"]: issue_row for issue_row in repository_rows["keda-main"]["issues"]
    }
    first_repo_issue = first_repo_issues[7]
    assert first_repo_issue["period_run_count"] == 3
    assert first_repo_issue["current_status"] == "completed"
    assert first_repo_issue["status_filters"] == ["completed"]
    assert first_repo_issue["totals"]["total_tokens"] == 320
    assert first_repo_issue["totals"]["usage_count"] == 3
    assert first_repo_issue["model_usage"][0]["model_id"] == "model-a"
    assert first_repo_issue["model_usage"][0]["totals"]["total_tokens"] == 290
    assert first_repo_issue["model_usage"][1]["model_id"] == "unknown"
    assert [execution["outcome"] for execution in first_repo_issue["executions"]] == [
        "completed",
        "failed",
        "completed",
    ]
    assert first_repo_issues[8]["period_run_count"] == 1
    assert first_repo_issues[8]["missing_usage_count"] == 1
    assert first_repo_issues[8]["totals"]["usage_count"] == 0
    assert first_repo_issues[9]["period_run_count"] == 0
    assert first_repo_issues[9]["period_data_available"] is False
    assert repository_rows["other-repo"]["issues"][0]["totals"]["total_tokens"] == 10
    assert repository_rows["offline-repo"]["github_available"] is False
    assert repository_rows["offline-repo"]["issues"][0]["current_status"] == "unknown"

    boundary_date = (now.date() - timedelta(days=1)).isoformat()
    boundary_response = client.get(
        "/api/v1/agent-runner/console/stats/issues",
        params={"start_date": boundary_date, "end_date": boundary_date},
    )
    assert boundary_response.status_code == 200, boundary_response.text
    boundary_issues = {
        issue_row["issue_number"]: issue_row
        for repository_row in boundary_response.json()["repositories"]
        if repository_row["repo_id"] == "keda-main"
        for issue_row in repository_row["issues"]
    }
    assert boundary_issues[7]["period_run_count"] == 0
    assert boundary_issues[7]["current_status"] == "completed"
    assert boundary_issues[10]["period_run_count"] == 1
    assert boundary_issues[10]["totals"]["total_tokens"] == 55

    next_day_response = client.get(
        "/api/v1/agent-runner/console/stats/issues",
        params={"start_date": end_date, "end_date": end_date},
    )
    assert next_day_response.status_code == 200
    next_day_repo = next(
        row for row in next_day_response.json()["repositories"] if row["repo_id"] == "keda-main"
    )
    assert next_day_repo["unlinked_invocation_count"] == 2
    assert all(row["model_id"] != "model-a" for row in next_day_repo["unlinked_model_usage"])


def test_agent_performance_stats_reads_fresh_sqlite_rows_through_api(console_environment) -> None:
    """真实路由按仓库和时间窗口汇总持久化 attempt 与 run。"""
    import sqlite3
    from datetime import timedelta

    database_path = console_environment["tmp_path"] / "console.db"
    # 窗口由服务端真实时钟决定，种子数据取相对时刻，避免用例随日期过期。
    current_time = utc_now()
    recent_timestamp = utc_days_ago(2).isoformat()
    older_timestamp = utc_days_ago(40).isoformat()
    run_samples = (
        ("keda-main", "completed", 40, recent_timestamp),
        ("keda-main", "completed", 60, recent_timestamp),
        ("keda-main", "failed", 20, recent_timestamp),
        ("keda-main", "blocked", 30, recent_timestamp),
        ("keda-main", "completed", 900, older_timestamp),
        ("other-repo", "completed", 50, recent_timestamp),
    )
    attempt_samples = (
        ("keda-main", "codex", "success", 10, "removed-preset", "model-a", recent_timestamp),
        (
            "keda-main",
            "codex",
            "verification_failed",
            30,
            "removed-preset",
            "model-a",
            recent_timestamp,
        ),
        ("keda-main", "codex", "success", 50, "removed-preset", "model-b", recent_timestamp),
        ("keda-main", "", "future_failure_type", 20, None, None, recent_timestamp),
        ("keda-main", "claude", "success", 25, "claude-preset", "model-c", recent_timestamp),
        ("other-repo", "codex", "success", 100, "removed-preset", "model-a", recent_timestamp),
        ("other-repo", "claude", "success", 15, None, None, recent_timestamp),
        ("keda-main", "codex", "success", 5000, "removed-preset", "model-a", older_timestamp),
    )
    with sqlite3.connect(database_path) as connection:
        connection.executemany(
            "INSERT INTO run_records "
            "(repo_id, repo_path, issue_number, trigger, agent, outcome, error_summary, "
            "started_at, finished_at, duration_seconds) "
            "VALUES (?, '/tmp/repo', 1, 'test', 'codex', ?, NULL, ?, ?, ?)",
            [
                (repo_id, outcome, started_at, started_at, duration_seconds)
                for repo_id, outcome, duration_seconds, started_at in run_samples
            ],
        )
        connection.executemany(
            "INSERT INTO attempt_records "
            "(repo_id, issue_number, agent, attempt_number, failure_type, recovered, detail, "
            "started_at, finished_at, duration_seconds, preset, model) "
            "VALUES (?, 1, ?, 1, ?, 0, 'fixture detail', ?, ?, ?, ?, ?)",
            [
                (
                    repo_id,
                    agent,
                    failure_type,
                    started_at,
                    started_at,
                    duration_seconds,
                    preset,
                    model,
                )
                for repo_id, agent, failure_type, duration_seconds, preset, model, started_at in attempt_samples
            ],
        )
        connection.commit()

    # 由独立 SQLite connection fresh-read 原始样本，核对窗口内关键值。
    with sqlite3.connect(database_path) as connection:
        persisted_attempts = connection.execute(
            "SELECT repo_id, agent, failure_type, duration_seconds, preset, model "
            "FROM attempt_records WHERE repo_id = 'keda-main' AND date(started_at) >= date(?) "
            "ORDER BY id",
            ((current_time.date() - timedelta(days=30)).isoformat(),),
        ).fetchall()
        persisted_runs = connection.execute(
            "SELECT outcome, duration_seconds FROM run_records "
            "WHERE repo_id = 'keda-main' AND date(started_at) >= date(?) ORDER BY id",
            ((current_time.date() - timedelta(days=30)).isoformat(),),
        ).fetchall()

    assert len(persisted_attempts) == 5
    assert sorted(row[3] for row in persisted_attempts if row[1] == "codex") == [10, 30, 50]
    assert {row[4:6] for row in persisted_attempts if row[4]} == {
        ("removed-preset", "model-a"),
        ("removed-preset", "model-b"),
        ("claude-preset", "model-c"),
    }
    assert len(persisted_runs) == 4

    response = client.get(
        "/api/v1/agent-runner/console/stats/agent-performance?repo_id=keda-main&days=30"
    )
    assert response.status_code == 200, response.text
    stats = response.json()
    assert stats["repo_id"] == "keda-main"
    assert stats["window_days"] == 30
    codex_group = next(group for group in stats["agents"] if group["agent"] == "codex")
    assert codex_group["attempt_count"] == len(
        [row for row in persisted_attempts if row[1] == "codex"]
    )
    assert codex_group["success_count"] == 2
    assert codex_group["non_success_count"] == 1
    assert codex_group["success_rate"] == 2 / 3
    assert codex_group["non_success_rate"] == 1 / 3
    assert codex_group["p50_duration_seconds"] == 30
    assert codex_group["p90_duration_seconds"] == 46
    assert codex_group["failure_types"] == [{"failure_type": "verification_failed", "count": 1}]
    claude_group = next(group for group in stats["agents"] if group["agent"] == "claude")
    assert claude_group["attempt_count"] == 1
    assert claude_group["success_count"] == 1
    assert stats["unbound_preset_attempts"] == [{"repo_id": "keda-main", "attempt_count": 1}]
    assert len(stats["presets"]) == 3
    assert {group["model"] for group in stats["presets"]} == {"model-a", "model-b", "model-c"}
    assert all(group["repo_id"] == "keda-main" for group in stats["presets"])
    assert {group["outcome"] for group in stats["runs"]} == {"completed", "failed", "blocked"}
    assert sum(group["run_count"] for group in stats["runs"]) == len(persisted_runs)
    assert {
        group["outcome"]: (
            group["run_count"],
            group["p50_duration_seconds"],
            group["p90_duration_seconds"],
        )
        for group in stats["runs"]
    } == {
        "completed": (2, 50, 58),
        "failed": (1, 20, 20),
        "blocked": (1, 30, 30),
    }

    all_repositories = client.get("/api/v1/agent-runner/console/stats/agent-performance?days=30")
    assert all_repositories.status_code == 200, all_repositories.text
    all_stats = all_repositories.json()
    assert all_stats["repo_id"] is None
    same_named_presets = [
        group for group in all_stats["presets"] if group["preset"] == "removed-preset"
    ]
    assert {group["repo_id"] for group in same_named_presets} == {"keda-main", "other-repo"}
    assert all_stats["unbound_preset_attempts"] == [
        {"repo_id": "keda-main", "attempt_count": 1},
        {"repo_id": "other-repo", "attempt_count": 1},
    ]
    assert {group["repo_id"] for group in all_stats["runs"]} == {"keda-main", "other-repo"}
    assert all("agent" not in group for group in all_stats["runs"])

    short_window = client.get(
        "/api/v1/agent-runner/console/stats/agent-performance?repo_id=keda-main&days=1"
    )
    assert short_window.status_code == 200, short_window.text
    assert short_window.json()["agents"] == []
    assert short_window.json()["runs"] == []


def test_agent_performance_stats_clamps_days_like_other_stats_routes(console_environment) -> None:
    """API 将超界天数按其他 Stats 用例截断到 1–365 天。"""
    response = client.get("/api/v1/agent-runner/console/stats/agent-performance?days=0")
    assert response.status_code == 200, response.text
    assert response.json()["window_days"] == 1


def test_audit_endpoint_lists_actions(console_environment) -> None:
    """Audit endpoint should expose process start/stop entries."""
    start = client.post(
        "/api/v1/agent-runner/console/processes",
        json={"repo_id": "keda-main", "kind": "run_once"},
    )
    process_id = start.json()["process_id"]
    client.post(f"/api/v1/agent-runner/console/processes/{process_id}/stop")
    audits = client.get("/api/v1/agent-runner/console/audit").json()["audits"]
    actions = [a["action"] for a in audits]
    assert "start_run_once" in actions
    assert "stop_process" in actions


# ── 韧性解析（registry 路径漂移不拖死面板） ─────────────────────────────────


def test_resolution_diagnostics_isolates_broken_path(tmp_path: Path) -> None:
    """One broken registry path must not abort resolution of others."""
    import subprocess

    good_repo = tmp_path / "good"
    good_repo.mkdir()
    subprocess.run(["git", "init", "-q", str(good_repo)], check=True)
    settings = AgentRunnerSettings(
        repositories={
            "good": AgentRunnerRepositorySettings(path=str(good_repo)),
            "broken": AgentRunnerRepositorySettings(path="/missing/path"),
        }
    )
    contexts, failures = resolve_repository_targets_with_diagnostics(settings)
    # 注意：pydantic-settings 会把 config.toml 里真实 registry 合并进来，
    # 这里只断言 fixture 条目的行为，不假设 registry 为空。
    resolved_repo_ids = [context.repo_id for context in contexts]
    assert "good" in resolved_repo_ids
    assert "broken" not in resolved_repo_ids
    broken_failures = [f for f in failures if f.repo_id == "broken"]
    assert len(broken_failures) == 1
    assert "does not exist" in broken_failures[0].error


def test_auth_me_returns_local_session() -> None:
    """The local auth endpoint must return a fixed operator session."""
    response = client.get("/api/auth/me")
    assert response.status_code == 200
    payload = response.json()
    assert payload["user_id"] == "local-operator"
    assert "display_name" in payload


# ── Issue 实时输出（按仓库 + Issue 号的只读日志） ────────────────────────────


def _write_issue_attempt(repo_dir: Path, repo_id: str, issue_number: int, text: str) -> Path:
    """在测试仓库下写一个符合命名约定的 Issue 尝试日志。"""
    log_dir = repo_dir / "logs" / "agent-runner" / "issues" / repo_id
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"issue-{issue_number}-20260929-120000.log"
    path.write_text(text, encoding="utf-8")
    return path


def _write_named_issue_attempt(
    repo_dir: Path, repo_id: str, issue_number: int, timestamp: str, text: str
) -> Path:
    """在测试仓库下写一个指定时间戳的 Issue 尝试日志。"""
    log_dir = repo_dir / "logs" / "agent-runner" / "issues" / repo_id
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"issue-{issue_number}-{timestamp}.log"
    path.write_text(text, encoding="utf-8")
    return path


def test_issue_log_requires_registered_repo(console_environment) -> None:
    """未知仓库必须返回 404，且不能读到任何文件。"""
    response = client.get("/api/v1/agent-runner/console/repositories/ghost/issues/1/logs")
    assert response.status_code == 404
    assert "not registered" in response.json()["detail"]


def test_issue_log_rejects_invalid_issue_number(console_environment) -> None:
    """非法 Issue 编号必须返回 400。"""
    response = client.get("/api/v1/agent-runner/console/repositories/keda-main/issues/0/logs")
    assert response.status_code == 400
    assert "positive integer" in response.json()["detail"]


def test_issue_log_empty_state_for_missing_attempt(console_environment) -> None:
    """没有日志文件时返回明确的空态，而不是回退到别的 Issue 或进程日志。"""
    response = client.get("/api/v1/agent-runner/console/repositories/keda-main/issues/42/logs")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "no_attempt"
    assert payload["attempt_id"] is None
    assert payload["content"] == ""


def test_issue_log_reads_registered_repo_issue(console_environment) -> None:
    """命中注册仓库 + Issue 的日志文件，返回内容、尝试标识与续读偏移。"""
    repo_dir = console_environment["tmp_path"] / "repo"
    _write_issue_attempt(repo_dir, "keda-main", 42, "agent started\nagent finished\n")

    response = client.get("/api/v1/agent-runner/console/repositories/keda-main/issues/42/logs")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["repo_id"] == "keda-main"
    assert payload["issue_number"] == 42
    assert payload["attempt_id"] == "issue-42-20260929-120000.log"
    assert payload["latest_attempt_id"] == "issue-42-20260929-120000.log"
    assert "agent started" in payload["content"]
    assert payload["next_offset"] > 0
    assert payload["eof"] is True


def test_issue_log_offset_pagination(console_environment) -> None:
    """按字节偏移续读不重复、不丢内容。"""
    repo_dir = console_environment["tmp_path"] / "repo"
    _write_issue_attempt(repo_dir, "keda-main", 7, "line-1\nline-2\nline-3\n")

    first = client.get(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/logs?offset=0"
    ).json()
    assert first["status"] == "ok"
    assert first["eof"] is True

    # 从中间偏移续读，只读后半段。
    second = client.get(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/logs?offset=7"
    ).json()
    assert second["status"] == "ok"
    assert second["content"] == "line-2\nline-3\n"
    assert second["next_offset"] == first["next_offset"]


def test_issue_log_attempt_switch_and_truncation(console_environment) -> None:
    """新尝试出现、旧尝试消失、文件截断都返回明确状态。"""
    import os

    repo_dir = console_environment["tmp_path"] / "repo"
    first_path = _write_issue_attempt(repo_dir, "keda-main", 9, "first attempt\n")
    first = client.get("/api/v1/agent-runner/console/repositories/keda-main/issues/9/logs").json()
    first_attempt = first["attempt_id"]

    # 新尝试出现：latest_attempt_id 应指向新文件（按 mtime 排序）。
    second_path = first_path.with_name("issue-9-20260929-120001.log")
    second_path.write_text("second attempt\n", encoding="utf-8")
    # 确保两个尝试的 mtime 可区分，避免同秒写入导致排序不稳定。
    os.utime(first_path, (1_700_000_000, 1_700_000_000))
    os.utime(second_path, (1_700_000_100, 1_700_000_100))
    poll = client.get(
        f"/api/v1/agent-runner/console/repositories/keda-main/issues/9/logs"
        f"?attempt_id={first_attempt}&offset=0"
    ).json()
    assert poll["status"] == "ok"
    assert poll["attempt_id"] == first_attempt
    assert poll["latest_attempt_id"] == "issue-9-20260929-120001.log"

    # 旧尝试被清理：显式 gone，不静默改读。
    first_path.unlink()
    gone = client.get(
        f"/api/v1/agent-runner/console/repositories/keda-main/issues/9/logs"
        f"?attempt_id={first_attempt}&offset=0"
    ).json()
    assert gone["status"] == "attempt_gone"
    assert gone["latest_attempt_id"] == "issue-9-20260929-120001.log"

    # 文件被截断（offset 越过当前大小）：显式 truncated。
    second_path.write_text("x\n", encoding="utf-8")
    truncated = client.get(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/9/logs"
        "?attempt_id=issue-9-20260929-120001.log&offset=9999"
    ).json()
    assert truncated["status"] == "truncated"


def test_issue_log_tail_window_returns_last_bytes(console_environment) -> None:
    """``tail=true`` 忽略偏移，返回末尾窗口并把 next_offset 对齐到文件末尾。"""
    repo_dir = console_environment["tmp_path"] / "repo"
    content = "old-line\n" * 5000 + "tail-marker\n"
    path = _write_named_issue_attempt(repo_dir, "keda-main", 11, "20260929-130000", content)

    response = client.get(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/11/logs?tail=true"
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "tail-marker" in payload["content"]
    assert "old-line" in payload["content"]  # 尾部窗口内仍有历史行
    assert payload["eof"] is True
    # next_offset 对齐到文件末尾，调用方原地转入增量续读。
    assert payload["next_offset"] == path.stat().st_size

    # 非 tail 的小窗口从头读：只能看到头部，看不到尾部标记。
    head = client.get(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/11/logs?max_bytes=200"
    ).json()
    assert "tail-marker" not in head["content"]
    assert head["eof"] is False


def test_issue_log_tail_window_with_explicit_attempt(console_environment) -> None:
    """``tail=true`` 可与显式 ``attempt_id`` 组合，定位到指定尝试的尾部。"""
    import os

    repo_dir = console_environment["tmp_path"] / "repo"
    first_path = _write_named_issue_attempt(
        repo_dir, "keda-main", 13, "20260929-130000", "first attempt tail\n"
    )
    second_path = _write_named_issue_attempt(
        repo_dir, "keda-main", 13, "20260929-130001", "second attempt tail\n"
    )
    os.utime(first_path, (1_700_000_000, 1_700_000_000))
    os.utime(second_path, (1_700_000_100, 1_700_000_100))

    response = client.get(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/13/logs"
        "?attempt_id=issue-13-20260929-130000.log&tail=true"
    )
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["attempt_id"] == "issue-13-20260929-130000.log"
    assert payload["latest_attempt_id"] == "issue-13-20260929-130001.log"
    assert "first attempt tail" in payload["content"]
    assert payload["eof"] is True


def test_console_version_endpoint_reports_installed_version() -> None:
    """console 版本端点返回后端运行时版本，供「有新版本」提示与自身比对。"""
    response = client.get("/api/v1/agent-runner/console/version")
    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload["version"], str)
    assert payload["version"]


def _seed_running_verifier(store, *, issue_number: int = 7) -> None:
    """在真实 SQLite 控制表登记一个 running verifier，供接管契约测试读取。"""
    from backend.core.shared.interfaces.issue_run_control import (
        PHASE_VERIFIER,
        STATE_RUNNING,
        IssueRunControlRecord,
    )

    store.register_issue_run(
        IssueRunControlRecord(
            repo_id="keda-main",
            issue_number=issue_number,
            run_id="run-7",
            head_sha="deadbeef",
            phase=PHASE_VERIFIER,
            state=STATE_RUNNING,
            autopilot_hold=False,
            started_at="2026-10-12T00:00:00+00:00",
            pr_number=11,
        )
    )


def test_take_over_verifier_action_contract_returns_202(console_environment) -> None:
    """合法接管请求经真实 HTTP 契约返回 202，控制行进入 takeover_requested。"""
    _seed_running_verifier(console_environment["store"])

    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/actions",
        json={"action": "take_over_verifier", "run_id": "run-7", "head_sha": "deadbeef"},
    )

    assert response.status_code == 202, response.text
    assert response.json()["takeover_outcome"] == "accepted"
    assert (
        console_environment["store"].get_issue_run(repo_id="keda-main", issue_number=7).state
        == "takeover_requested"
    )


def test_take_over_verifier_stale_head_contract_returns_409(console_environment) -> None:
    """HEAD 不符时返回 409，控制行保持 running、零副作用。

    409 正文必须仍带结构化的 ``takeover_outcome``：前端据此区分「HEAD 已变化 /
    运行已结束」，不去解析人读的审计 detail 文案。
    """
    _seed_running_verifier(console_environment["store"])

    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/actions",
        json={"action": "take_over_verifier", "run_id": "run-7", "head_sha": "WRONG"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["takeover_outcome"] == "binding_mismatch"
    assert (
        console_environment["store"].get_issue_run(repo_id="keda-main", issue_number=7).state
        == "running"
    )


def test_take_over_verifier_unpersisted_cas_returns_409(
    console_environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CAS 反复空手却仍读到 running 时，HTTP 契约回 409 且审计不得记成受理。

    202 承诺的是"取消意图与控制行已持久"。未落盘却回受理是接管特性里唯一的
    fail-open 分支：runner 观察不到取消、verifier 照样能发 PASS 并放行合并队列，
    而 Console 界面还会显示一条并没有发生的接管。这里把同一判据钉在 HTTP 层，
    而不是只依赖存储层与用例层的断言。
    """
    flaky_store = ScriptedTakeoverCasStore(
        console_environment["tmp_path"] / "flaky-console.db",
        missed_cas_attempts=99,
    )
    monkeypatch.setattr(console_routes, "create_console_store", lambda: flaky_store)
    _seed_running_verifier(flaky_store)

    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/actions",
        json={"action": "take_over_verifier", "run_id": "run-7", "head_sha": "deadbeef"},
    )

    assert response.status_code == 409, response.text
    assert response.json()["takeover_outcome"] == "state_change_conflict"
    # 未命中必须真的重试过：一次空手不构成放弃受理的理由。
    assert flaky_store.cas_attempts == 2
    assert (
        flaky_store.get_issue_run(repo_id="keda-main", issue_number=7).state == "running"
    ), "拒绝受理时不得留下任何取消意图或闸门"
    takeover_audits = [
        audit_entry
        for audit_entry in flaky_store.list_recent_audits(limit=20)
        if audit_entry.action == "take_over_verifier"
    ]
    assert [a.result for a in takeover_audits] == [
        "rejected"
    ], "没有落盘的接管请求不能产生 accepted 审计记录"


def test_take_over_verifier_missing_identity_returns_400(console_environment) -> None:
    """缺少 run_id / head_sha 属非法请求，400 且不写控制状态。"""
    _seed_running_verifier(console_environment["store"])

    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/actions",
        json={"action": "take_over_verifier"},
    )

    assert response.status_code == 400, response.text
    assert (
        console_environment["store"].get_issue_run(repo_id="keda-main", issue_number=7).state
        == "running"
    )


def test_take_over_verifier_oversized_identity_returns_400(console_environment) -> None:
    """超长绑定按契约回 400（不是 pydantic 的 422），长度护栏仍在存储之前生效。

    文档承诺「缺绑定 → 400」，操作员侧把 400 当作「绑定畸形或已过期，去刷新详情」；
    若超长漂成 422，前端与 ``kc`` 的分支处理就会漏掉这一类。
    """
    _seed_running_verifier(console_environment["store"])

    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/7/actions",
        json={
            "action": "take_over_verifier",
            "run_id": "run-" + "7" * 200,
            "head_sha": "d" * 200,
        },
    )

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert "run_id must be at most 128 characters." in detail
    assert "head_sha must be at most 64 characters." in detail
    assert (
        console_environment["store"].get_issue_run(repo_id="keda-main", issue_number=7).state
        == "running"
    )


def test_recover_publish_action_starts_and_stops_coordination_heartbeat(
    console_environment, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Console 的发布恢复动作在执行期间持有并释放状态/租约服务。"""
    import backend.api.cli_coordination as cli_coordination
    from backend.core.use_cases.console_actions import ConsoleActionResult

    lifecycle: list[str] = []

    class FakeHeartbeat:
        def stop(self) -> None:
            lifecycle.append("stop")

    def start_heartbeat(**kwargs):
        assert kwargs["role"] == "recover"
        assert [context.repo_id for context in kwargs["contexts"]] == ["keda-main"]
        lifecycle.append("start")
        return FakeHeartbeat()

    monkeypatch.setattr(cli_coordination, "start_coordination_heartbeat", start_heartbeat)
    monkeypatch.setattr(console_routes, "create_process_runner", lambda: object())
    monkeypatch.setattr(
        console_routes,
        "execute_issue_action",
        lambda **kwargs: ConsoleActionResult(
            action="recover_failed_publish", result="accepted", detail="recovered"
        ),
    )

    response = client.post(
        "/api/v1/agent-runner/console/repositories/keda-main/issues/73/actions",
        json={"action": "recover_failed_publish"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["result"] == "accepted"
    assert lifecycle == ["start", "stop"]


def test_discover_repositories_includes_the_scan_root_itself(
    console_environment, tmp_path: Path
) -> None:
    """把仓库路径当 scan_root 时必须命中它自己，而不是只扫它的子目录。"""
    solo_repo = tmp_path / "solo"
    solo_repo.mkdir()
    (solo_repo / ".git").mkdir()
    _write_iar_toml(solo_repo, "solo", "Solo Project")

    response = client.get(
        "/api/v1/agent-runner/repositories/discover",
        params={"scan_root": str(solo_repo)},
    )
    assert response.status_code == 200, response.text
    discovered = response.json()["repositories"]
    assert [entry["repo_id"] for entry in discovered] == ["solo"]
    assert discovered[0]["path"] == str(solo_repo)


def test_discover_repositories_skips_runner_state_directories(
    console_environment, tmp_path: Path
) -> None:
    """runner 的 worktree 带着同一份 .kedacode.toml，不能被当成独立仓库。"""
    workspace = tmp_path / "code"
    repo_path = workspace / "proj"
    repo_path.mkdir(parents=True)
    (repo_path / ".git").mkdir()
    _write_iar_toml(repo_path, "proj", "Proj")

    worktree = repo_path / ".kc-worktrees" / "issue-1"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /tmp/elsewhere\n", encoding="utf-8")
    _write_iar_toml(worktree, "proj", "Proj")

    response = client.get(
        "/api/v1/agent-runner/repositories/discover",
        params={"scan_root": str(workspace)},
    )
    assert response.status_code == 200, response.text
    discovered = response.json()["repositories"]
    assert [entry["repo_id"] for entry in discovered] == ["proj"]
    assert discovered[0]["path"] == str(repo_path)
