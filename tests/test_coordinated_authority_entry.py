"""产品协调服务独立进程的显式启用与认证边界。"""

from __future__ import annotations

import http.client
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import threading

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _config(tmp_path: Path, *, enabled: bool) -> Path:
    path = tmp_path / "authority.toml"
    database = (tmp_path / "authority.sqlite").as_posix()
    path.write_text(
        f"""[coordinated_authority]
enabled = {str(enabled).lower()}
database_path = "{database}"
listen_port = 0
authority_id = "authority-1"
policy_version = "policy-1"
writer_app_id = 77
writer_actor_id = 117
principal = "operator"
repository_nodes = ["NODE_A"]
can_approve = true
can_execute = true
client_token_env = "AUTH_FIXTURE_CLIENT"
github_token_env = "AUTH_FIXTURE_GITHUB"
""",
        encoding="utf-8",
    )
    if os.name != "nt":
        path.chmod(0o600)
    return path


def _environment() -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "PYTHONPATH": str(ROOT / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "AUTH_FIXTURE_CLIENT": "c" * 40,
        "AUTH_FIXTURE_GITHUB": "g" * 40,
    }


def test_default_disabled_creates_no_database_or_listener(tmp_path: Path) -> None:
    """未显式启用时服务退出，不创建持久账本。"""
    config = _config(tmp_path, enabled=False)
    process = subprocess.run(
        [sys.executable, "-m", "backend.api.coordinated_authority_server", "--config", str(config)],
        env=_environment(),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert process.returncode != 0
    assert "disabled" in process.stderr.lower()
    assert not (tmp_path / "authority.sqlite").exists()
    assert "c" * 40 not in process.stdout + process.stderr
    assert "g" * 40 not in process.stdout + process.stderr


def test_explicit_service_process_accepts_only_authenticated_requests(tmp_path: Path) -> None:
    """显式启用后使用真实进程与 HTTP，凭据不会出现在输出。"""
    config = _config(tmp_path, enabled=True)
    process = subprocess.Popen(
        [sys.executable, "-m", "backend.api.coordinated_authority_server", "--config", str(config)],
        env=_environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    lines: queue.Queue[str] = queue.Queue()
    reader = threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True)
    reader.start()
    try:
        line = lines.get(timeout=15)
        assert line.startswith("coordinated authority listening on 127.0.0.1:"), line
        port = int(line.rsplit(":", 1)[1])
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        headers = {"Authorization": "Bearer wrong", "Content-Type": "application/json"}
        connection.request("POST", "/v1/coordinate/status", '{"plan_id":"missing"}', headers)
        response = connection.getresponse()
        assert response.status == 401
        response.read()
        connection.close()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        headers["Authorization"] = "Bearer " + "c" * 40
        connection.request("POST", "/v1/coordinate/status", '{"plan_id":"missing"}', headers)
        response = connection.getresponse()
        assert response.status == 409
        response.read()
        connection.close()
        with sqlite3.connect(tmp_path / "authority.sqlite") as connection:
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        process.terminate()
        stdout, stderr = process.communicate(timeout=10)
        reader.join(timeout=3)
    assert "c" * 40 not in line + stdout + stderr
    assert "g" * 40 not in line + stdout + stderr


@pytest.mark.parametrize("credential_problem", ["missing", "same"])
def test_bad_credentials_refuse_start_without_creating_database(
    tmp_path: Path, credential_problem: str
) -> None:
    """凭据缺失或客户端令牌与 GitHub 令牌相同均拒绝启动。"""
    config = _config(tmp_path, enabled=True)
    environment = _environment()
    if credential_problem == "missing":
        environment.pop("AUTH_FIXTURE_GITHUB")
    else:
        environment["AUTH_FIXTURE_GITHUB"] = environment["AUTH_FIXTURE_CLIENT"]
    process = subprocess.run(
        [sys.executable, "-m", "backend.api.coordinated_authority_server", "--config", str(config)],
        env=environment,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert process.returncode != 0
    assert "unavailable" in process.stderr.lower()
    assert "c" * 40 not in process.stdout + process.stderr
    assert not (tmp_path / "authority.sqlite").exists()
