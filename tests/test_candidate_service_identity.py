"""候选服务就绪绑定、恢复核验和清理失败的负控。"""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import psutil
import pytest

from backend.core.shared.models.candidate_service_identity import CandidateServiceHandle
from backend.infrastructure import candidate_service as service


@pytest.mark.parametrize("scenario", ["ready", "versioned", "changed_argument", "timeout"])
def test_framework_launcher_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    """仅在启动时接受框架解释器路径变化，恢复时严格核对完整身份。"""
    launcher = tmp_path / ("python3.13" if scenario == "versioned" else "python")
    if scenario == "versioned":
        monkeypatch.setattr(service.sys, "executable", str(launcher))
    launcher.touch()
    framework = tmp_path / "Resources/Python.app/Contents/MacOS/Python"
    framework.parent.mkdir(parents=True)
    framework.touch()
    process = Mock(pid=123)
    process.poll.return_value = None
    process.exe.return_value = str(framework)
    process.cmdline.return_value = [
        str(framework),
        "other.py" if scenario == "changed_argument" else "service.py",
    ]
    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(service, "supports_posix_process_groups", lambda: True)
    monkeypatch.setattr(service, "_allocate_loopback_port", lambda: 9090)
    monkeypatch.setattr(service, "_http_probe", lambda *_: "ready")
    monkeypatch.setattr(service, "_loopback_listener_owned", lambda *_: True)
    monkeypatch.setattr(service, "process_start_time", lambda _: 42.0)
    monkeypatch.setattr(service.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(service.psutil, "Process", Mock(return_value=process))
    monkeypatch.setattr(service.psutil, "pid_exists", lambda _: True)
    monkeypatch.setattr(service.os, "getpgid", lambda _: 123, raising=False)
    signal_spy = Mock()
    monkeypatch.setattr(service.os, "killpg", signal_spy, raising=False)
    request = service.CandidateServiceRequest(
        (str(launcher), "service.py"), tmp_path, {}, "/health", 1, tmp_path / "service.log"
    )
    manager = service.CandidateServiceManager()
    monkeypatch.setattr(service.signal, "SIGKILL", 9, raising=False)
    if scenario == "timeout":
        monkeypatch.setattr(service.time, "monotonic", Mock(side_effect=[0, 2]))
        with pytest.raises(service.CandidateServiceError, match="service_ready_timeout"):
            manager.start(request)
        signal_spy.assert_called_once_with(process.pid, service.signal.SIGKILL)
        process.wait.assert_called_once_with(timeout=5)
        return
    if scenario == "changed_argument":
        with pytest.raises(service.CandidateServiceError, match="identity_unconfirmed"):
            manager.start(request)
        return
    handle, marker = manager.start(request)
    assert marker == "ready" and handle.argv == tuple(process.cmdline())
    assert manager.is_owned(handle)
    for stale in (
        replace(handle, argv=request.argv),
        replace(handle, process_started_at=41.0),
        replace(handle, pid=124),
    ):
        assert manager.stop_or_retain(stale) == stale
    signal_spy.assert_not_called()
    monkeypatch.setattr(service.psutil, "pid_exists", lambda _: False)
    assert manager.stop_or_retain(handle) is None


@pytest.mark.skipif(not service.supports_posix_process_groups(), reason="需要 POSIX 进程组")
@pytest.mark.parametrize(
    "interpreter",
    [
        sys.executable,
        pytest.param(
            "/usr/bin/python3",
            marks=pytest.mark.skipif(sys.platform != "darwin", reason="macOS 系统启动器"),
        ),
    ],
)
def test_venv_service_survives_manager_recreation(tmp_path: Path, interpreter: str) -> None:
    """用系统解释器创建真实虚拟环境，再由新管理器核实并回收回环服务。"""
    venv = tmp_path / "venv"
    subprocess.run(
        [interpreter, "-m", "venv", "--without-pip", str(venv)],
        check=True,
        timeout=30,
    )
    # 身份测试仅依赖真实回环 HTTP，避免目录列表和宿主反向 DNS 影响就绪判定。
    (tmp_path / "health").write_text("ready", encoding="utf-8")
    server = tmp_path / "service.py"
    server.write_text(
        "import http.server, socketserver, sys\n"
        "with socketserver.TCPServer(('127.0.0.1', int(sys.argv[1])), "
        "http.server.SimpleHTTPRequestHandler) as server:\n"
        "    server.serve_forever()\n",
        encoding="utf-8",
    )
    command = (str(venv / "bin/python"), str(server), "{port}")
    request = service.CandidateServiceRequest(
        command,
        tmp_path,
        {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        "/health",
        10,
        tmp_path / "service.log",
    )
    handle, marker = service.CandidateServiceManager().start(request)
    handle = CandidateServiceHandle.from_dict(handle.to_dict())
    manager = service.CandidateServiceManager()
    try:
        assert marker == "ready"
        assert manager.is_owned(handle)
        assert handle.argv == tuple(psutil.Process(handle.pid).cmdline())
        assert not manager.stop(replace(handle, process_started_at=0))
        assert manager.is_owned(handle)
    finally:
        assert manager.stop(handle)
    assert not psutil.pid_exists(handle.pid)
