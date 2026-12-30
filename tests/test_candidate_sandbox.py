"""候选进程必须在真实启动边界拒绝宿主文件、凭据和未授权网络。"""

from __future__ import annotations

import socket
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest

from backend.core.shared.interfaces.agent_runner import CANDIDATE_CHILD_ENV_PROFILE
from backend.core.use_cases.cross_repo_candidate_store import (
    CandidateStackPausedError,
    CandidateStore,
)
from backend.engines.agent_runner.output_protocols import get_output_protocol_registry
from backend.engines.agent_runner.protocol_routing_runner import ProtocolRoutingProcessRunner
from backend.infrastructure.candidate_sandbox import CandidateIsolationError, CandidateSandbox
from backend.infrastructure.candidate_service import (
    CandidateServiceManager,
    CandidateServiceRequest,
    _http_probe,
)
from backend.infrastructure.process_runner import SubprocessRunner

_PROBE = """
import errno, os, pathlib, socket, subprocess, sys
assert 'GH_TOKEN' not in os.environ and 'PRIVATE_SENTINEL' not in os.environ
for path in sys.argv[1:4]:
    try:
        pathlib.Path(path).read_text(encoding='utf-8')
    except PermissionError:
        continue
    raise AssertionError(path)
for address in ('127.0.0.1', '192.0.2.1'):
    with socket.socket() as sock:
        sock.settimeout(1)
        assert sock.connect_ex((address,int(sys.argv[4]))) in (errno.EPERM,errno.EACCES)
pathlib.Path("allowed").write_text("ok", encoding="utf-8")
"""


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 原生策略")
@pytest.mark.parametrize("protocol", [None, "plain", "codex-json-lines", "claude-stream-json"])
def test_real_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, protocol: str | None
) -> None:
    """覆盖普通执行器、结构化中继以及孙进程继承。"""
    task = tmp_path / "task"
    root = CandidateStore().state_dir(task) / "runs/1-test"
    (root / "home").mkdir(parents=True)
    marker = tmp_path / "outside"
    secret = task / ".env"
    lease = root.parent.parent / "lease.json"
    for path in (marker, secret, lease):
        path.write_text("synthetic", encoding="utf-8")
    (task / "redirect").symlink_to(marker)
    monkeypatch.setenv("PRIVATE_SENTINEL", "synthetic")
    runner = ProtocolRoutingProcessRunner(SubprocessRunner(), get_output_protocol_registry())
    python = str(Path(sys.executable).resolve())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        result = runner.run(
            [
                python,
                "-c",
                "import subprocess,sys;sys.exit(subprocess.call([sys.executable,'-c',*sys.argv[1:]]))",
                _PROBE,
                str(task / "redirect"),
                str(secret),
                str(lease),
                str(listener.getsockname()[1]),
            ],
            cwd=task,
            check=False,
            capture_output=True,
            timeout=10,
            output_protocol=protocol,
            env_profile=CANDIDATE_CHILD_ENV_PROFILE,
            env_overrides={
                "HOME": str(root / "home"),
                "GH_TOKEN": "synthetic",
                "KC_STACK_SERVICE_URL": "http://127.0.0.1:1",
            },
        )
    assert result.return_code == 0, result.stderr
    assert (task / "allowed").read_text(encoding="utf-8") == "ok"


def test_reject_redirected_state(tmp_path: Path) -> None:
    """拒绝状态目录重定向及伪造 HOME。"""
    task = tmp_path / "task"
    task.mkdir()
    (tmp_path / "home").mkdir()
    with pytest.raises(CandidateIsolationError):
        CandidateSandbox.for_process(task, {"HOME": str(tmp_path / "home")})
    (task / ".agent-runner").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(CandidateStackPausedError):
        CandidateStore().state_dir(task)


def test_health_does_not_follow_redirects() -> None:
    """即使重定向到同一服务的其他地址也必须拒绝。"""
    calls = []

    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            calls.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/other")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), RedirectHandler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            assert _http_probe(f"http://127.0.0.1:{server.server_port}", "/health") is None
        finally:
            server.shutdown()
            thread.join()
    assert calls == ["/health"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 原生策略")
@pytest.mark.parametrize("server", [True, False])
def test_build_and_service_boundaries(tmp_path: Path, server: bool) -> None:
    """构建和服务均不可读取任务文件、改写源或携带凭据，允许服务监听。"""
    root = tmp_path / "run"
    source = root / "source"
    source.mkdir(parents=True)
    (root / "home").mkdir()
    marker = tmp_path / "private"
    marker.write_text("synthetic", encoding="utf-8")
    script = source / "probe.py"
    script.write_text(
        """
import errno, os, pathlib, socket, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
assert "GH_TOKEN" not in os.environ
try:
    pathlib.Path(sys.argv[1]).read_bytes()
except PermissionError:
    pass
else:
    raise AssertionError("read")
try:
    pathlib.Path(__file__).write_bytes(b"bad")
except PermissionError:
    pass
else:
    raise AssertionError("write")
with socket.socket() as sock:
    sock.settimeout(1)
    assert sock.connect_ex(("192.0.2.1",443)) in (errno.EPERM,errno.EACCES)
if len(sys.argv)>2:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"isolated")
    HTTPServer(("127.0.0.1",int(sys.argv[2])),Handler).serve_forever()
""",
        encoding="utf-8",
    )
    command = (str(Path(sys.executable).resolve()), str(script), str(marker))
    env = {"HOME": str(root / "home"), "GH_TOKEN": "synthetic"}
    if not server:
        result = SubprocessRunner().run(
            list(command),
            cwd=root,
            env_profile=CANDIDATE_CHILD_ENV_PROFILE,
            env_overrides=env,
            check=False,
            capture_output=True,
            timeout=10,
        )
        assert result.return_code == 0, result.stderr
        return
    manager = CandidateServiceManager()
    handle, version = manager.start(
        CandidateServiceRequest(
            argv=(*command, "{port}"),
            cwd=source,
            env=env,
            health_path="/health",
            ready_timeout_seconds=5,
            log_path=root / "service.log",
            sandbox_root=root,
        )
    )
    try:
        assert version == "isolated"
    finally:
        assert manager.stop(handle)
