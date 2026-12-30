"""跨仓候选回环服务的隔离进程托管（infrastructure 层）。

安全约束与预览进程一致并进一步收紧到回环监听：
- 仅以精确 argv（无 shell）和 ``start_new_session=True`` 启动独立进程组。
- 健康地址固定为 ``127.0.0.1`` 动态端口，且核对监听 socket 绑定地址为回环、
  监听进程属于本次启动的进程组树。
- 停止前核对 pid、pgid、进程创建时刻与 argv；任一不符拒绝发信号，绝不按进程名杀进程。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from backend.core.shared.models.candidate_service_identity import CandidateServiceHandle
from backend.core.shared.models.platform_support import supports_posix_process_groups
from backend.infrastructure.candidate_sandbox import CandidateSandbox
from backend.infrastructure.process_identity import process_start_time

_LOOPBACK_IPS = frozenset({"127.0.0.1", "::1"})


class CandidateServiceError(RuntimeError):
    """回环候选服务无法安全启动或身份无法核实。"""


@dataclass(frozen=True)
class CandidateServiceRequest:
    """一次候选回环服务启动请求。

    Attributes:
        argv: 精确 argv，参数中的 ``{port}`` 会替换为分配到的回环端口。
        cwd: 服务工作目录（候选只读检出目录）。
        env: 已按白名单过滤且带任务本地 HOME 的环境字典。
        health_path: 健康检查路径（必须以 ``/`` 开头）。
        ready_timeout_seconds: 就绪等待上限秒数。
        sandbox_root: 跨仓服务的隔离运行目录。独立托管场景不传。
        log_path: 服务 stdout/stderr 日志文件路径（位于任务自有目录内）。
    """

    argv: tuple[str, ...]
    cwd: Path
    env: Mapping[str, str]
    health_path: str
    ready_timeout_seconds: float
    log_path: Path
    sandbox_root: Path | None = None


def _allocate_loopback_port() -> int:
    """向操作系统申请一个当前空闲的回环 TCP 端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _loopback_listener_owned(process_pid: int, process_group: int, port: int) -> bool:
    """确认端口由该进程组内进程监听且绑定地址严格为回环地址。"""
    try:
        root_process = psutil.Process(process_pid)
        try:
            descendants = root_process.children(recursive=True)
        except (psutil.Error, OSError):
            # 系统限制枚举时仍可直接核对组长自己的监听套接字。
            descendants = []
        process_tree = (root_process, *descendants)
    except (psutil.Error, OSError):
        return False
    for process in process_tree:
        try:
            if os.getpgid(process.pid) != process_group:
                continue
            connections = process.net_connections(kind="inet")
        except (psutil.Error, OSError):
            continue
        for connection in connections:
            if (
                connection.status == psutil.CONN_LISTEN
                and connection.laddr
                and connection.laddr.port == port
                and connection.laddr.ip in _LOOPBACK_IPS
            ):
                return True
    return False


def _http_probe(url: str, health_path: str) -> str | None:
    """直连回环健康端点并返回非空版本标识；绕过所有代理环境变量。"""
    connection = HTTPConnection("127.0.0.1", urlsplit(url).port, timeout=0.5)
    try:
        connection.request("GET", health_path)
        with connection.getresponse() as response:
            if response.status != 200:
                return None
            body = response.read(8192).decode("utf-8").strip()
    except (HTTPException, OSError, ValueError, UnicodeError):
        return None
    finally:
        connection.close()
    if not body:
        return None
    try:
        parsed = json.loads(body)
    except ValueError:
        return body
    if isinstance(parsed, dict):
        marker = parsed.get("marker") or parsed.get("version") or parsed.get("id")
        return str(marker) if marker else None
    return None


class CandidateServiceManager:
    """候选回环服务的启动、身份核对与精确停止实现。"""

    def start(self, request: CandidateServiceRequest) -> tuple[CandidateServiceHandle, str]:
        """启动回环服务并等待健康检查、回环绑定与进程归属同时成立。

        Args:
            request: 候选服务启动请求。

        Returns:
            tuple[CandidateServiceHandle, str]: 已核实身份凭证与消费端读到的标识。

        Raises:
            CandidateServiceError: 平台不支持、启动即退出、非回环监听、超时或身份不可证实。
        """
        if not supports_posix_process_groups():
            raise CandidateServiceError("platform_process_groups_unsupported")
        if not request.health_path.startswith("/") or any(
            char.isspace() for char in request.health_path
        ):
            raise CandidateServiceError("invalid_health_path")
        port = _allocate_loopback_port()
        argv = tuple(token.replace("{port}", str(port)) for token in request.argv)
        launch_command = list(argv)
        launch_env = dict(request.env)
        if request.sandbox_root is not None:
            sandbox = CandidateSandbox(request.sandbox_root, port=port, server=True)
            launch_command = sandbox.command(argv)
            launch_env = sandbox.environment(request.env)
        request.log_path.parent.mkdir(parents=True, exist_ok=True)
        with request.log_path.open("xb" if request.sandbox_root else "wb") as log_handle:
            child_process = subprocess.Popen(
                launch_command,
                cwd=str(request.cwd),
                env=launch_env,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        process_group = os.getpgid(child_process.pid)
        started_at = process_start_time(child_process.pid)
        if process_group != child_process.pid or started_at is None:
            self._kill_unconfirmed_child(child_process)
            raise CandidateServiceError("service_process_identity_unconfirmed")

        url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + request.ready_timeout_seconds
        handle = CandidateServiceHandle(
            pid=child_process.pid,
            process_group=process_group,
            process_started_at=started_at,
            argv=argv,
            url=url,
            port=port,
            log_path=str(request.log_path),
        )
        while time.monotonic() < deadline:
            if child_process.poll() is not None:
                raise CandidateServiceError("service_exited_before_ready")
            marker = _http_probe(url, request.health_path)
            if marker and _loopback_listener_owned(child_process.pid, process_group, port):
                try:
                    # macOS 框架 Python 会重写 argv[0]。只在直系子进程就绪时
                    # 绑定系统实测值，之后的租约复查仍逐项精确匹配。
                    process = psutil.Process(handle.pid)
                    observed = tuple(process.cmdline())
                    if (
                        sys.platform == "darwin"
                        and observed
                        and observed[1:] == argv[1:]
                        and observed[0] != argv[0]
                        and Path(observed[0]).is_absolute()
                        and Path(observed[0]).samefile(process.exe())
                        and (
                            Path(observed[0]).samefile(argv[0])
                            or (
                                (
                                    Path(argv[0]).name == "python"
                                    or Path(argv[0]).samefile(sys.executable)
                                )
                                and Path(observed[0])
                                .as_posix()
                                .endswith("/Resources/Python.app/Contents/MacOS/Python")
                            )
                        )
                    ):
                        handle = replace(handle, argv=observed)
                    if self.is_owned(handle):
                        return handle, marker
                except (psutil.Error, OSError, ValueError):
                    pass
                self._kill_unconfirmed_child(child_process)
                raise CandidateServiceError("service_process_identity_unconfirmed")
            time.sleep(0.1)
        if not self.stop(handle):
            # 框架解释器可能在就绪前改写启动路径，此处仍握有直接子进程。
            self._kill_unconfirmed_child(child_process)
        raise CandidateServiceError("service_ready_timeout")

    def is_owned(self, handle: CandidateServiceHandle) -> bool:
        """核对句柄指向的仍是当初登记的那个进程组领导者。

        Args:
            handle: 落盘或内存中的进程身份凭证。

        Returns:
            bool: pid、pgid、创建时刻、argv 与存活状态全部匹配时为 True。
        """
        try:
            process = psutil.Process(handle.pid)
            if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                return False
            started_at = process_start_time(handle.pid)
            if started_at is None or started_at != handle.process_started_at:
                return False
            if handle.process_group != handle.pid or os.getpgid(handle.pid) != handle.process_group:
                return False
            return tuple(process.cmdline()) == handle.argv
        except (psutil.Error, OSError):
            return False

    def stop(self, handle: CandidateServiceHandle) -> bool:
        """仅在身份完全匹配时终止自有进程组；身份不符绝不发信号。

        Args:
            handle: 待停止进程的身份凭证。

        Returns:
            bool: 已完成信号清理或进程已不存在且非外部占用时为 True；身份不符为 False。
        """
        if not supports_posix_process_groups():
            return False
        try:
            if not psutil.pid_exists(handle.pid):
                return True
        except (psutil.Error, OSError):
            return False
        if not self.is_owned(handle):
            return False
        try:
            os.killpg(handle.process_group, signal.SIGTERM)
        except ProcessLookupError:
            return self._reap_until_gone(handle.pid, 0.5)
        except PermissionError:
            return False
        if self._reap_until_gone(handle.pid, 3.0):
            return True
        if self.is_owned(handle):
            try:
                os.killpg(handle.process_group, signal.SIGKILL)
            except ProcessLookupError:
                return self._reap_until_gone(handle.pid, 1.0)
            except PermissionError:
                return False
        return self._reap_until_gone(handle.pid, 2.0)

    def stop_or_retain(
        self, handle: CandidateServiceHandle | None
    ) -> CandidateServiceHandle | None:
        """停止服务，无法确认停止时保留原身份供后续复核。

        Args:
            handle: 当前服务的身份凭证，未启动服务时为 None。

        Returns:
            清理完成时返回 None，否则返回需要保留的原凭证。
        """
        return handle if handle is not None and not self.stop(handle) else None

    def _reap_until_gone(self, process_pid: int, seconds: float) -> bool:
        """在限定期限内回收直接子进程或等待其退出，确认 PID 不再作为活进程存在。"""
        deadline = time.monotonic() + seconds
        while True:
            try:
                os.waitpid(process_pid, os.WNOHANG)
            except ChildProcessError:
                pass
            except OSError:
                pass
            try:
                process = psutil.Process(process_pid)
                if not process.is_running() or process.status() == psutil.STATUS_ZOMBIE:
                    # 再尝试一次 waitpid 清掉僵尸记录
                    try:
                        os.waitpid(process_pid, os.WNOHANG)
                    except (ChildProcessError, OSError):
                        pass
                    return True
            except psutil.NoSuchProcess:
                return True
            except psutil.Error:
                return False
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)

    def _kill_unconfirmed_child(self, child_process: subprocess.Popen) -> None:
        """仅对刚 spawn 且 pgid 自证的子进程做失败兜底回收。"""
        if child_process.poll() is not None:
            return
        try:
            if os.getpgid(child_process.pid) == child_process.pid:
                os.killpg(child_process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        child_process.wait(timeout=5)


__all__ = ["CandidateServiceError", "CandidateServiceManager", "CandidateServiceRequest"]
