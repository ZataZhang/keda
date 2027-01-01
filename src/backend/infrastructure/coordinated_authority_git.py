"""协调服务的只读 Git 差异读取器。"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from pathlib import Path

from backend.core.shared.models.cross_repo_candidate import is_immutable_commit_sha

_MAX_PATH_BYTES = 2 * 1024 * 1024
_PRD_PATH = re.compile(r"tasks/(?:pending|archive)/[A-Za-z0-9_.-]+\.md\Z")


def _git_environment() -> dict[str, str]:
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
    return environment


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
                env=_git_environment(),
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

    def _run(self, repository: Path, args: list[str]) -> subprocess.CompletedProcess[bytes] | None:
        try:
            return subprocess.run(  # noqa: S603 - 参数仅来自固定命令和校验过的 Git 身份。
                [
                    "git",
                    "--no-lazy-fetch",
                    "--no-replace-objects",
                    "-c",
                    "core.fsmonitor=false",
                    *args,
                ],
                cwd=repository,
                env=_git_environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL if "diff" in args else subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    def read_blob(self, repository: Path, head: str, path: str) -> str | None:
        """只读取固定提交内的普通 PRD blob，不跟随符号链接或触发 fetch。"""
        if (
            not is_immutable_commit_sha(head)
            or not isinstance(path, str)
            or not _PRD_PATH.fullmatch(path)
        ):
            return None
        entry = self._run(repository, ["--literal-pathspecs", "ls-tree", "-z", head, "--", path])
        if entry is None or entry.returncode != 0:
            return None
        match = re.fullmatch(rb"100644 blob ([0-9a-f]{40})\t[^\0]+\0", entry.stdout)
        if match is None or entry.stdout.split(b"\t", 1)[1][:-1] != path.encode("utf-8"):
            return None
        blob = match.group(1).decode("ascii")
        size = self._run(repository, ["cat-file", "-s", blob])
        if size is None or size.returncode != 0 or not size.stdout.strip().isdigit():
            return None
        length = int(size.stdout.strip())
        if length > _MAX_PATH_BYTES:
            return None
        content = self._run(repository, ["cat-file", "blob", blob])
        if content is None or content.returncode != 0 or len(content.stdout) != length:
            return None
        try:
            return content.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def diff_check(self, repository: Path, base: str, head: str) -> bool | None:
        """针对不可变提交执行唯一支持的只读验证命令。"""
        if not is_immutable_commit_sha(base) or not is_immutable_commit_sha(head):
            return None
        checked = self._run(
            repository,
            [
                "-c",
                "core.whitespace=blank-at-eol,blank-at-eof,space-before-tab",
                "diff",
                "--check",
                "--no-renames",
                "--no-ext-diff",
                "--no-textconv",
                "--ignore-submodules=none",
                f"{base}...{head}",
                "--",
            ],
        )
        if checked is None or checked.returncode not in (0, 2):
            return None
        return checked.returncode == 0
