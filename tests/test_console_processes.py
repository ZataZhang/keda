"""Tests for console process control (argv whitelist, dedup, supervisor)."""

from __future__ import annotations

import dataclasses
import json
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import psutil

from backend.core.shared.interfaces.runner_console import (
    RunnerProcessKind,
    RunnerProcessRecord,
)
from backend.core.shared.models.agent_runner import AppConfig, RepositoryRunContext
from backend.core.use_cases.console_processes import (
    ConsoleProcessError,
    build_runner_argv,
    start_runner_process,
    stop_repository_persistent_processes,
    stop_runner_process,
    tail_runner_log,
)
from backend.infrastructure.console.process_supervisor import (
    PidfileProcessSupervisor,
    _find_own_command_index,
    _parse_repo_id_from_argv,
    _parse_unmanaged_kind,
    _resolve_repo_id_from_cwd,
)


def _make_context(repo_id: str = "keda-main") -> RepositoryRunContext:
    return RepositoryRunContext(
        repo_id=repo_id,
        display_name=repo_id,
        repo_path=Path("/tmp/repo"),
        config=AppConfig(),
    )


# ── argv 白名单 ──────────────────────────────────────────────────────────────


def test_build_runner_argv_daemon() -> None:
    """daemon kind should map to `kc daemon --repo-id <id>`."""
    argv = build_runner_argv(
        runner_command=["uv", "run", "kc"],
        kind=RunnerProcessKind.DAEMON,
        repo_id="keda-main",
    )
    assert argv == ("uv", "run", "kc", "daemon", "--repo-id", "keda-main")


def test_build_runner_argv_blocked_continue_requires_issue() -> None:
    """blocked_continue without an issue number must be rejected."""
    with pytest.raises(ConsoleProcessError):
        build_runner_argv(
            runner_command=["kc"],
            kind=RunnerProcessKind.BLOCKED_CONTINUE,
            repo_id="keda-main",
        )


def test_build_runner_argv_blocked_continue_with_issue() -> None:
    """blocked_continue maps to `kc blocked-continue --issue N --repo-id`."""
    argv = build_runner_argv(
        runner_command=["kc"],
        kind=RunnerProcessKind.BLOCKED_CONTINUE,
        repo_id="keda-main",
        issue_number=19,
    )
    assert argv == (
        "kc",
        "blocked-continue",
        "--issue",
        "19",
        "--repo-id",
        "keda-main",
    )


def test_build_runner_argv_rejects_empty_prefix() -> None:
    """An empty runner_command must be rejected."""
    with pytest.raises(ConsoleProcessError):
        build_runner_argv(
            runner_command=[],
            kind=RunnerProcessKind.DAEMON,
            repo_id="keda-main",
        )


# ── 真实 subprocess 生命周期 ─────────────────────────────────────────────────


def _make_supervisor(tmp_path: Path) -> PidfileProcessSupervisor:
    return PidfileProcessSupervisor(
        registry_path=tmp_path / "processes.json",
        log_dir=tmp_path / "logs",
    )


def _sleeper_argv(seconds: float = 30) -> list[str]:
    return [
        sys.executable,
        "-u",
        "-c",
        f"import time; print('runner started', flush=True); time.sleep({seconds})",
    ]


def _print_env_argv(variable_name: str) -> list[str]:
    """打印一个环境变量的子进程 argv（用于断言 spawn 注入的 env）。"""
    return [
        sys.executable,
        "-c",
        ("import os; " f"print(os.environ.get({variable_name!r}, '<unset>'), end='')"),
    ]


def _collect_log(
    supervisor: PidfileProcessSupervisor, process_id: str, timeout_seconds: float = 10
) -> str:
    """轮询读到子进程写过内容为止，返回累计日志。"""
    deadline = time.monotonic() + timeout_seconds
    collected = ""
    offset = 0
    while time.monotonic() < deadline:
        chunk = supervisor.read_log(process_id, offset=offset, max_bytes=4096)
        collected += chunk.content
        offset = chunk.next_offset
        if collected:
            break
        time.sleep(0.05)
    return collected


def test_spawn_list_stop_real_process(tmp_path: Path) -> None:
    """A spawned process is listed as running and SIGTERM-stopped."""
    supervisor = _make_supervisor(tmp_path)
    record = supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.DAEMON,
        argv=_sleeper_argv(),
        cwd=tmp_path,
    )
    assert record.status == "running"

    listed = supervisor.list_processes()
    assert [entry.process_id for entry in listed] == [record.process_id]
    assert listed[0].status == "running"

    stopped = supervisor.stop(record.process_id, timeout_seconds=5)
    assert stopped.status in ("stopped", "exited")
    assert stopped.stopped_at is not None


def test_stop_escalates_to_sigkill_when_sigterm_ignored(tmp_path: Path) -> None:
    """A SIGTERM-ignoring process must be SIGKILLed after the timeout."""
    supervisor = _make_supervisor(tmp_path)
    record = supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.DAEMON,
        argv=[
            sys.executable,
            "-u",
            "-c",
            (
                "import signal, time; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "print('ignoring SIGTERM', flush=True); "
                "time.sleep(60)"
            ),
        ],
        cwd=tmp_path,
    )
    # 等待子进程装好 SIGTERM handler，避免竞态。
    deadline = time.monotonic() + 10
    collected = ""
    offset = 0
    while time.monotonic() < deadline and "ignoring" not in collected:
        chunk = supervisor.read_log(record.process_id, offset=offset, max_bytes=1024)
        collected += chunk.content
        offset = chunk.next_offset
        time.sleep(0.05)

    stopped = supervisor.stop(record.process_id, timeout_seconds=1)
    assert stopped.status == "killed"
    assert stopped.stopped_at is not None


def test_memory_worker_stop_terminates_inherited_process_group(tmp_path: Path) -> None:
    """停止全局 worker 时也要回收继承其专属会话组的后代。"""
    supervisor = _make_supervisor(tmp_path)
    child_process_code = "import time; time.sleep(60)"
    root_process_code = (
        "import subprocess, sys, time; "
        f"child=subprocess.Popen([sys.executable, '-c', {child_process_code!r}]); "
        "print(child.pid, flush=True); time.sleep(60)"
    )
    record = supervisor.spawn(
        repo_id="__global__",
        kind=RunnerProcessKind.MEMORY_WORKER,
        argv=[sys.executable, "-u", "-c", root_process_code],
        cwd=tmp_path,
    )
    child_pid = int(_collect_log(supervisor, record.process_id).strip())
    assert psutil.pid_exists(child_pid)

    stopped = supervisor.stop(record.process_id, timeout_seconds=5)
    assert stopped.status in ("stopped", "killed", "exited")

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            child_process = psutil.Process(child_pid)
        except psutil.NoSuchProcess:
            break
        if child_process.status() == psutil.STATUS_ZOMBIE:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"memory worker left its child alive (pid={child_pid})")


def test_registry_survives_supervisor_restart(tmp_path: Path) -> None:
    """A new supervisor instance must revive records from the pidfile."""
    first_supervisor = _make_supervisor(tmp_path)
    record = first_supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.DAEMON,
        argv=_sleeper_argv(),
        cwd=tmp_path,
    )
    # 模拟后端重启：新建监管器实例读取同一 pidfile。
    second_supervisor = _make_supervisor(tmp_path)
    revived = second_supervisor.get_process(record.process_id)
    assert revived is not None
    assert revived.status == "running"
    second_supervisor.stop(record.process_id, timeout_seconds=5)


def test_exited_process_detected(tmp_path: Path) -> None:
    """A short-lived process should be reported as exited after it ends."""
    supervisor = _make_supervisor(tmp_path)
    record = supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.RUN_ONCE,
        argv=[sys.executable, "-c", "print('done')"],
        cwd=tmp_path,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        refreshed = supervisor.get_process(record.process_id)
        assert refreshed is not None
        if refreshed.status == "exited":
            break
        time.sleep(0.1)
    else:
        pytest.fail("process never reported as exited")


def test_spawn_injects_parent_config_path(tmp_path: Path) -> None:
    """托管子进程必须继承父进程生效的 ``config.toml``（注入 ``KEDACODE_CONFIG``）。

    子进程 cwd 是目标仓库，cwd 向上查找会命中该仓库自己的应用级
    ``config.toml``；不注入就会与面板展示的机器级配置（生命周期矩阵等）失配——
    面板显示 implementation=codebuddy、实际领活却是 claude 的根因。
    """
    config_path = tmp_path / "config.toml"
    config_path.write_text("[agent_runner]\n", encoding="utf-8")
    supervisor = PidfileProcessSupervisor(
        registry_path=tmp_path / "processes.json",
        log_dir=tmp_path / "logs",
        config_path=config_path,
    )
    record = supervisor.spawn(
        repo_id="zata-codes-template",
        kind=RunnerProcessKind.RUN_ONCE,
        argv=_print_env_argv("KEDACODE_CONFIG"),
        cwd=tmp_path,
    )

    assert _collect_log(supervisor, record.process_id) == str(config_path)


def test_spawn_without_config_path_leaves_env_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """未给 ``config_path`` 时不注入 ``KEDACODE_CONFIG``（子进程按自身 cwd 解析）。"""
    monkeypatch.delenv("KEDACODE_CONFIG", raising=False)
    supervisor = _make_supervisor(tmp_path)
    record = supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.RUN_ONCE,
        argv=_print_env_argv("KEDACODE_CONFIG"),
        cwd=tmp_path,
    )

    assert _collect_log(supervisor, record.process_id) == "<unset>"


def test_read_log_offset_resume(tmp_path: Path) -> None:
    """Log reads must resume from the returned offset."""
    supervisor = _make_supervisor(tmp_path)
    record = supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.RUN_ONCE,
        argv=[sys.executable, "-u", "-c", "print('alpha'); print('beta')"],
        cwd=tmp_path,
    )
    deadline = time.monotonic() + 10
    collected = ""
    offset = 0
    while time.monotonic() < deadline:
        chunk = supervisor.read_log(record.process_id, offset=offset, max_bytes=4)
        collected += chunk.content
        offset = chunk.next_offset
        if "beta" in collected:
            break
        time.sleep(0.05)
    assert "alpha" in collected
    assert "beta" in collected


# ── use case 层校验 ──────────────────────────────────────────────────────────


def test_start_rejects_unknown_repo(tmp_path: Path) -> None:
    """Starting a process for an unknown repo_id must be rejected."""
    supervisor = _make_supervisor(tmp_path)
    with pytest.raises(ConsoleProcessError):
        start_runner_process(
            repo_id="ghost",
            kind=RunnerProcessKind.DAEMON,
            contexts=[_make_context("keda-main")],
            supervisor=supervisor,
            runner_command=[sys.executable, "-c", "pass"],
            spawn_cwd=tmp_path,
        )


def test_start_dedupes_persistent_kind(tmp_path: Path) -> None:
    """A second daemon for the same repo must be rejected while running."""
    supervisor = _make_supervisor(tmp_path)
    contexts = [_make_context("keda-main")]
    # runner_command 前缀指向 sleeper；额外的子命令参数会被忽略。
    runner_command = [
        sys.executable,
        "-u",
        "-c",
        "import time, sys; print('fake runner', sys.argv[1:], flush=True); time.sleep(30)",
    ]
    record = start_runner_process(
        repo_id="keda-main",
        kind=RunnerProcessKind.DAEMON,
        contexts=contexts,
        supervisor=supervisor,
        runner_command=runner_command,
        spawn_cwd=tmp_path,
    )
    try:
        with pytest.raises(ConsoleProcessError, match="already exists"):
            start_runner_process(
                repo_id="keda-main",
                kind=RunnerProcessKind.DAEMON,
                contexts=contexts,
                supervisor=supervisor,
                runner_command=runner_command,
                spawn_cwd=tmp_path,
            )
    finally:
        stop_runner_process(
            process_id=record.process_id,
            supervisor=supervisor,
            stop_timeout_seconds=5,
        )


def test_tail_unknown_process_rejected(tmp_path: Path) -> None:
    """Reading logs of an unregistered process must raise ConsoleProcessError."""
    supervisor = _make_supervisor(tmp_path)
    with pytest.raises(ConsoleProcessError):
        tail_runner_log(process_id="nope", offset=0, supervisor=supervisor)


# ── 按仓库停止常驻进程 ───────────────────────────────────────────────────────


class _RecordingSupervisor:
    """内存 supervisor 桩：记录 stop 调用，可指定失败进程。"""

    def __init__(
        self,
        records: list[RunnerProcessRecord],
        failing_process_ids: set[str] | None = None,
    ) -> None:
        self._records = records
        self._failing_process_ids = failing_process_ids or set()
        self.stopped_process_ids: list[str] = []

    def list_processes(self) -> list[RunnerProcessRecord]:
        return list(self._records)

    def stop(self, process_id: str, *, timeout_seconds: int) -> RunnerProcessRecord:
        if process_id in self._failing_process_ids:
            raise RuntimeError("stop failed")
        self.stopped_process_ids.append(process_id)
        record = next(item for item in self._records if item.process_id == process_id)
        return dataclasses.replace(record, status="stopped")


def _process_record(
    process_id: str,
    repo_id: str,
    kind: RunnerProcessKind,
    status: str,
) -> RunnerProcessRecord:
    """构造一条记录；kind 用字符串值，与 infrastructure 层一致。"""
    return RunnerProcessRecord(
        process_id=process_id,
        repo_id=repo_id,
        kind=kind.value,
        pid=4242,
        status=status,
        exit_code=None,
        log_path="/tmp/log",
        command=("kc", "daemon", "--repo-id", repo_id),
        started_at="2026-09-20T00:00:00+00:00",
        stopped_at=None,
    )


def test_stop_repository_persistent_processes_filters_records() -> None:
    """只停目标仓库仍在运行的 daemon / review_daemon。"""
    supervisor = _RecordingSupervisor(
        [
            _process_record("p1", "repo-target", RunnerProcessKind.DAEMON, "running"),
            _process_record("p2", "repo-target", RunnerProcessKind.REVIEW_DAEMON, "running"),
            _process_record("p3", "repo-target", RunnerProcessKind.RUN_ONCE, "running"),
            _process_record("p4", "repo-target", RunnerProcessKind.DAEMON, "exited"),
            _process_record("p5", "repo-other", RunnerProcessKind.DAEMON, "running"),
            _process_record("p6", "__global__", RunnerProcessKind.MEMORY_WORKER, "running"),
        ]
    )

    stop_result = stop_repository_persistent_processes(
        repo_id="repo-target",
        supervisor=supervisor,
        stop_timeout_seconds=5,
    )

    assert supervisor.stopped_process_ids == ["p1", "p2"]
    assert [record.process_id for record in stop_result.stopped] == ["p1", "p2"]
    assert stop_result.failures == ()


def test_stop_repository_persistent_processes_reports_failures() -> None:
    """单个进程停止失败不阻断其余进程，失败信息随结果返回。"""
    supervisor = _RecordingSupervisor(
        [
            _process_record("p1", "repo-target", RunnerProcessKind.DAEMON, "running"),
            _process_record("p2", "repo-target", RunnerProcessKind.REVIEW_DAEMON, "running"),
        ],
        failing_process_ids={"p1"},
    )

    stop_result = stop_repository_persistent_processes(
        repo_id="repo-target",
        supervisor=supervisor,
        stop_timeout_seconds=5,
    )

    assert [record.process_id for record in stop_result.stopped] == ["p2"]
    assert stop_result.failures == (("p1", "stop failed"),)


# ── 未托管进程扫描辅助函数 ─────────────────────────────────────────────────────


def test_find_own_command_index() -> None:
    """三个自有命令名都可能出现在包装器之后或绝对路径形式的位置。"""
    assert _find_own_command_index(("uv", "run", "kc", "daemon")) == 2
    assert _find_own_command_index(("/Users/x/.local/bin/kc", "daemon")) == 0
    assert _find_own_command_index(("kc", "daemon", "--repo-id", "keda")) == 0
    assert _find_own_command_index(("/opt/bin/kedacode", "review")) == 0
    assert _find_own_command_index(("python", "-m", "backend.api.cli")) is None
    assert _find_own_command_index(("kiar", "daemon")) is None


def test_parse_unmanaged_kind() -> None:
    """Detect daemon and review-daemon subcommands, ignoring options."""
    assert _parse_unmanaged_kind(("uv", "run", "kc", "daemon", "--repo-id", "keda")) == "daemon"
    assert (
        _parse_unmanaged_kind(("kc", "review-daemon", "--repo-id", "keda", "--agent", "claude"))
        == "review_daemon"
    )
    assert _parse_unmanaged_kind(("kc", "run", "--repo-id", "keda")) is None
    assert _parse_unmanaged_kind(("python", "-m", "backend.api.cli")) is None


def test_parse_repo_id_from_argv() -> None:
    """Extract --repo-id value from command line."""
    assert _parse_repo_id_from_argv(("kc", "daemon", "--repo-id", "keda-main")) == "keda-main"
    assert _parse_repo_id_from_argv(("kc", "daemon")) is None


def test_resolve_repo_id_from_cwd(tmp_path: Path) -> None:
    """Match process cwd against registry entry paths."""
    from dataclasses import dataclass

    @dataclass(frozen=True)
    class _Entry:
        repo_id: str
        path: str

    repo_dir = tmp_path / "repo-a"
    repo_dir.mkdir()
    entries = [_Entry(repo_id="repo-a", path=str(repo_dir))]
    assert _resolve_repo_id_from_cwd(str(repo_dir), entries) == "repo-a"
    assert _resolve_repo_id_from_cwd(str(tmp_path), entries) is None
    assert _resolve_repo_id_from_cwd(None, entries) is None


def test_probe_pid_never_signals_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows 上 ``os.kill(pid, 0)`` 会真的 TerminateProcess，探活必须走 psutil。"""
    from backend.infrastructure.console import process_supervisor

    monkeypatch.setattr(process_supervisor.os, "name", "nt")
    monkeypatch.setattr(process_supervisor.psutil, "pid_exists", lambda _pid: True)

    def _explode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("liveness probe must not call os.kill on Windows")

    monkeypatch.setattr(process_supervisor.os, "kill", _explode)

    assert process_supervisor._probe_pid(424242) == (True, None)


def test_list_unmanaged_processes_skips_managed_pids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pid already present in processes.json must not be reported as unmanaged."""
    supervisor = _make_supervisor(tmp_path)
    fake_cmdline = ["kc", "daemon", "--repo-id", "keda-main"]

    class _FakeProc:
        pid = 12345

        def cmdline(self) -> list[str]:
            return fake_cmdline

        def username(self) -> str:
            return "testuser"

        def create_time(self) -> float:
            return 1_700_000_000.0

        def cwd(self) -> str:
            return str(tmp_path)

    fake_current_user = "testuser"
    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.Process",
        lambda: type("_FakeCurrent", (), {"username": lambda self: fake_current_user})(),
    )
    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.process_iter",
        lambda attrs: [_FakeProc()],
    )

    # First, register the same pid as a managed process.
    managed_record = supervisor.spawn(
        repo_id="keda-main",
        kind=RunnerProcessKind.DAEMON,
        argv=_sleeper_argv(),
        cwd=tmp_path,
    )
    # Force the managed record to use the same pid as the fake scanner.
    registry = json.loads(tmp_path.joinpath("processes.json").read_text(encoding="utf-8"))
    registry[managed_record.process_id]["pid"] = 12345
    tmp_path.joinpath("processes.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    registry_entries = [type("_Entry", (), {"repo_id": "keda-main", "path": str(tmp_path)})()]
    unmanaged = supervisor.list_unmanaged_processes(registry_entries)
    assert unmanaged == []
    supervisor.stop(managed_record.process_id, timeout_seconds=5)


def test_list_unmanaged_processes_discards_partial_scan_on_permission_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """系统进程表扫描被拒时不返回不完整的未托管进程列表。"""
    supervisor = _make_supervisor(tmp_path)

    class _FakeProcess:
        """扫描中先成功读取到的未托管 runner 进程。"""

        pid = 12345

        def cmdline(self) -> list[str]:
            """返回可识别的 runner 命令行。"""
            return ["kc", "daemon", "--repo-id", "keda-main"]

        def username(self) -> str:
            """返回固定的测试用户名。"""
            return "testuser"

        def create_time(self) -> float:
            """返回固定的创建时间。"""
            return 1_700_000_000.0

    class _FakeCurrentProcess:
        """返回测试用户，避免依赖宿主进程权限。"""

        def username(self) -> str:
            """返回固定的测试用户名。"""
            return "testuser"

    class _DeniedProcessIterator:
        """模拟进程表迭代中途被系统拒绝。"""

        def __iter__(self) -> Iterator[_FakeProcess]:
            yield _FakeProcess()
            raise PermissionError("sysctl access denied")

    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.Process",
        lambda: _FakeCurrentProcess(),
    )
    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.process_iter",
        lambda _attributes: _DeniedProcessIterator(),
    )

    unmanaged_records = supervisor.list_unmanaged_processes([])

    assert unmanaged_records == []
    assert "系统进程表扫描失败" in caplog.text


def test_list_unmanaged_processes_only_reads_extra_attributes_for_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无关进程只读 cmdline；username / create_time 不得对全表读取。

    这两个属性在 Windows 上的单次读取要打开进程句柄，macOS 上要额外 sysctl；
    全表读取曾把一次 Console 请求拖到 8–20 秒。
    """
    supervisor = _make_supervisor(tmp_path)
    requested_attributes: list[list[str]] = []

    class _IrrelevantProcess:
        """一个命令行与 kc runner 无关的普通进程。"""

        pid = 23456

        def cmdline(self) -> list[str]:
            """返回与 runner 无关的命令行。"""
            return ["python", "-c", "print(1)"]

        def username(self) -> str:
            """无关进程不应走到这里。"""
            raise AssertionError("username() must not be read for an irrelevant process")

        def create_time(self) -> float:
            """无关进程不应走到这里。"""
            raise AssertionError("create_time() must not be read for an irrelevant process")

    def _fake_process_iter(attributes: list[str]) -> list[_IrrelevantProcess]:
        """记录 process_iter 请求的属性集合并返回无关进程。"""
        requested_attributes.append(list(attributes))
        return [_IrrelevantProcess()]

    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.Process",
        lambda: type("_FakeCurrent", (), {"username": lambda self: "testuser"})(),
    )
    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.process_iter",
        _fake_process_iter,
    )

    unmanaged = supervisor.list_unmanaged_processes([])

    assert unmanaged == []
    assert requested_attributes == [["pid"]]


def test_list_unmanaged_processes_reports_unmanaged_by_repo_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unmanaged kc daemon with --repo-id is reported as running unmanaged."""
    supervisor = _make_supervisor(tmp_path)

    class _FakeProc:
        pid = 12345

        def cmdline(self) -> list[str]:
            return ["kc", "daemon", "--repo-id", "keda-main"]

        def username(self) -> str:
            return "testuser"

        def create_time(self) -> float:
            return 1_700_000_000.0

        def cwd(self) -> str:
            return str(tmp_path)

    fake_current_user = "testuser"
    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.Process",
        lambda: type("_FakeCurrent", (), {"username": lambda self: fake_current_user})(),
    )
    monkeypatch.setattr(
        "backend.infrastructure.console.process_supervisor.psutil.process_iter",
        lambda attrs: [_FakeProc()],
    )

    registry_entries = [type("_Entry", (), {"repo_id": "keda-main", "path": str(tmp_path)})()]
    unmanaged = supervisor.list_unmanaged_processes(registry_entries)
    assert len(unmanaged) == 1
    assert unmanaged[0].process_id == "unmanaged-12345"
    assert unmanaged[0].repo_id == "keda-main"
    assert unmanaged[0].kind == "daemon"
    assert unmanaged[0].status == "running"
