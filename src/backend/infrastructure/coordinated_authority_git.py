"""协调服务的只读 Git 差异读取器。"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from backend.core.shared.models.cross_repo_candidate import is_immutable_commit_sha

_MAX_PATH_BYTES = 2 * 1024 * 1024


class CoordinatedGitDiffReader:
    """只读取服务端登记仓库的提交对象，不 fetch 或接受客户端命令。"""

    def changed_paths(self, repository: Path, base: str, head: str) -> tuple[str, ...] | None:
        """获取差异两端的文件路径；对象或输出不完整时返回未知。"""
        if (
            not isinstance(base, str)
            or not isinstance(head, str)
            or not is_immutable_commit_sha(base)
            or not is_immutable_commit_sha(head)
        ):
            return None
        environment = {
            name: os.environ[name]
            for name in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP")
            if name in os.environ
        }
        environment.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_NO_REPLACE_OBJECTS="1",
            GIT_OPTIONAL_LOCKS="0",
            GIT_TERMINAL_PROMPT="0",
        )
        command = [
            "git",
            "--no-lazy-fetch",
            "--no-replace-objects",
            "-c",
            "core.fsmonitor=false",
            "diff",
            "--name-only",
            "-z",
            "--no-renames",
            "--ignore-submodules=none",
            "--no-ext-diff",
            "--no-textconv",
            f"{base}...{head}",
            "--",
        ]
        try:
            process = subprocess.Popen(  # noqa: S603 - 固定 Git 命令及经校验的提交。
                command,
                cwd=repository,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None
        output = bytearray()
        failed = threading.Event()

        def read_output() -> None:
            try:
                assert process.stdout is not None
                while chunk := process.stdout.read(65536):
                    if len(output) + len(chunk) > _MAX_PATH_BYTES:
                        failed.set()
                        process.kill()
                        break
                    output.extend(chunk)
            except OSError:
                failed.set()

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        try:
            return_code = process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            return_code = -1
        finally:
            reader.join(timeout=2)
            if process.stdout is not None and not reader.is_alive():
                process.stdout.close()
        if return_code != 0 or failed.is_set() or reader.is_alive():
            return None
        if output and not output.endswith(b"\0"):
            return None
        try:
            paths = tuple(raw.decode("utf-8") for raw in bytes(output).split(b"\0")[:-1])
        except UnicodeDecodeError:
            return None
        if any(
            not path
            or path.startswith("/")
            or "\\" in path
            or any(part in {"", ".", ".."} for part in path.split("/"))
            or any(ord(char) < 32 or ord(char) == 127 for char in path)
            for path in paths
        ):
            return None
        return paths
