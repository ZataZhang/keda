"""真实入口回归：``scripts/shared/view/zview`` 不得再向 ``launch.py`` 传未定义的 ``--global``。

#598：``zview`` 曾无条件把 ``--global`` 传给 keda 的 ``launch.py``，而后者没有这个
参数（“全局目录查看”是模板侧后来演进的模式，keda 只按仓库登记常驻实例），真实入口
``zview --no-open`` 因此直接以 argparse 错误退出 2。本用例在临时项目布局里还原
``scripts/shared/view/`` + ``.venv/bin/python`` 的真实入口形态，从真实 Git 仓库运行
``zview --no-open --port <空闲端口>``，断言它走启动路径、打印可访问的 URL，而不是被
参数解析拒绝。
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT_PATH = Path(__file__).resolve().parents[1]
_VIEW_SCRIPTS_PATH = _PROJECT_ROOT_PATH / "scripts" / "shared" / "view"

if str(_VIEW_SCRIPTS_PATH) not in sys.path:
    sys.path.insert(0, str(_VIEW_SCRIPTS_PATH))

import instance  # noqa: E402


def _find_free_port() -> int:
    """取一个本机回环上空闲的端口号。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation_socket:
        reservation_socket.bind((instance.LOOPBACK_HOST, 0))
        return int(reservation_socket.getsockname()[1])


def _is_port_listening(port: int) -> bool:
    """端口当前能否在回环地址上建立 TCP 连接。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe_socket:
        probe_socket.settimeout(1.0)
        return probe_socket.connect_ex((instance.LOOPBACK_HOST, port)) == 0


def _run_git(repository_path: Path, *git_arguments: str) -> None:
    """在指定目录执行 git 命令，失败即抛错。"""
    subprocess.run(
        ["git", *git_arguments],
        cwd=repository_path,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _build_temporary_zview_project(tmp_path: Path) -> Path:
    """搭一个与原仓库同布局的临时项目，返回其中 ``zview`` 脚本路径。

    ``zview`` 发现 ``<项目根>/.venv/bin/python`` 可执行时走 ``-S`` 快路径；这里放一个
    可执行的 shell 包装脚本转发到当前测试解释器，让用例不依赖宿主机是否已有 ``.venv``
    或 ``uv``。
    """
    project_directory = tmp_path / "zview-project"
    copied_view_directory = project_directory / "scripts" / "shared" / "view"
    shutil.copytree(
        _VIEW_SCRIPTS_PATH,
        copied_view_directory,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    python_shim_directory = project_directory / ".venv" / "bin"
    python_shim_directory.mkdir(parents=True)
    python_shim_path = python_shim_directory / "python"
    python_executable = sys.executable.replace("\\", "/")
    python_shim_path.write_bytes(f'#!/bin/sh\nexec "{python_executable}" "$@"\n'.encode())
    python_shim_path.chmod(0o755)
    return copied_view_directory / "zview"


def _stop_recorded_instance(repository_root: Path) -> None:
    """兜底收掉登记在案的查看器服务进程并清理登记。"""
    recorded_instance = instance.read_instance_record(repository_root)
    if recorded_instance is not None:
        try:
            os.kill(recorded_instance.process_id, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    instance.clear_instance_record(repository_root)


@pytest.mark.skipif(
    os.name == "nt",
    reason="zview 是 POSIX sh 入口，Windows 上的受支持入口是 just view recipe",
)
def test_zview_no_open_starts_viewer_and_prints_url(tmp_path: Path) -> None:
    """``zview --no-open`` 必须进入启动并打印 URL 的路径，而不是被 argparse 拒绝。"""
    zview_script_path = _build_temporary_zview_project(tmp_path)

    repository_root = tmp_path / "viewer-repository"
    repository_root.mkdir()
    _run_git(repository_root, "init", "-b", "main")
    _run_git(repository_root, "config", "user.email", "zview-entry@example.com")
    _run_git(repository_root, "config", "user.name", "zview-entry-test")
    (repository_root / "README.md").write_text("# viewer fixture\n", encoding="utf-8")
    _run_git(repository_root, "add", "README.md")
    _run_git(repository_root, "commit", "-m", "initial")

    viewer_port = _find_free_port()
    command = ["sh", str(zview_script_path), "--no-open", "--port", str(viewer_port)]
    subprocess_environment = {
        **os.environ,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    try:
        zview_result = subprocess.run(
            command,
            cwd=repository_root,
            env=subprocess_environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )

        assert zview_result.returncode == 0, (
            f"zview 退出码 {zview_result.returncode}\n"
            f"stdout:\n{zview_result.stdout}\nstderr:\n{zview_result.stderr}"
        )
        assert "unrecognized arguments" not in zview_result.stderr
        assert "已启动查看器实例" in zview_result.stdout
        expected_url = f"http://{instance.LOOPBACK_HOST}:{viewer_port}/?view=diff"
        assert f"打开：{expected_url}" in zview_result.stdout
        assert _is_port_listening(viewer_port)
    finally:
        _stop_recorded_instance(repository_root)
