"""仅重启当前 CLI 管理的 Console，保留监听端口与桌面应用的进程关系。"""

import os
import sys

import uvicorn

_server: uvicorn.Server | None = None
_restart_requested = False


def can_restart() -> bool:
    """确认当前实例支持在原进程中重新加载。"""
    return os.name == "posix" and _server is not None and not _server.should_exit


def request_restart() -> None:
    """让 Uvicorn 在完成当前请求后优雅退出。"""
    global _restart_requested
    if can_restart() and _server is not None:
        _restart_requested = True
        _server.should_exit = True


def serve_console(app_target: str, *, host: str, port: int) -> None:
    """启动 Console，仅在收到更新请求时原位重启。"""
    global _server, _restart_requested
    _restart_requested = False
    _server = uvicorn.Server(uvicorn.Config(app_target, host=host, port=port))
    try:
        _server.run()
    finally:
        _server = None
    if _restart_requested:
        argv = [sys.executable, *sys.orig_argv[1:]]
        if "--no-browser" not in argv:
            argv.append("--no-browser")
        if not any(arg == "--port" or arg.startswith("--port=") for arg in argv):
            argv.extend(["--port", str(port)])
        os.execv(sys.executable, argv)
