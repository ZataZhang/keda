"""为跨仓候选的构建、服务及任务进程建立操作系统隔离。"""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

_MAC_SANDBOX = Path("/usr/bin/sandbox-exec")
_SERVICE_URL = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})")
_ALLOWED_KEYS = frozenset(
    [
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "VIRTUAL_ENV",
        "PYTHONNOUSERSITE",
        "PYTHONPATH",
        "NODE_PATH",
        "npm_config_prefix",
        "npm_config_cache",
        "npm_config_update_notifier",
        "npm_config_audit",
        "npm_config_fund",
        "npm_config_loglevel",
        "GIT_CONFIG_NOSYSTEM",
        "GIT_CONFIG_GLOBAL",
        "GIT_TERMINAL_PROMPT",
        "PIP_NO_INDEX",
        "PIP_DISABLE_PIP_VERSION_CHECK",
        "PIP_NO_CACHE_DIR",
        "UV_NO_CONFIG",
        "UV_CACHE_DIR",
        "KC_STACK_CANDIDATE_MODE",
        "KC_STACK_FINAL_MERGE_SHA",
        "KC_STACK_SERVICE_URL",
        "KC_RUN_ID",
        "KC_REPO_ID",
    ]
)


class CandidateIsolationError(RuntimeError):
    """当前宿主或运行目录不能提供候选隔离。"""


@dataclass(frozen=True)
class CandidateSandbox:
    """只授权当前运行目录、可选任务工作树及单个回环端口。

    Attributes:
        root: 实际构建目录，必须是任务专有目录。
        worktree: 下游业务工作树。构建与服务不授予此权限。
        port: 仅允许访问这一回环端口，零表示离线。
        server: 服务进程仅允许监听，不能发起连接。
    """

    root: Path
    worktree: Path | None = None
    port: int = 0
    server: bool = False

    @staticmethod
    def available() -> bool:
        """判断是否提供强制隔离后端。"""
        return sys.platform == "darwin" and os.access(_MAC_SANDBOX, os.X_OK)

    @classmethod
    def for_process(cls, cwd: Path, env: Mapping[str, str]) -> CandidateSandbox:
        """从可信工作目录和任务环境交叉核验授权范围。"""
        cwd = cwd.resolve(strict=True)
        home = Path(env.get("HOME", ""))
        root = home.parent
        if not home.is_absolute() or home.name != "home" or root == root.parent:
            raise CandidateIsolationError("candidate_home_invalid")
        if root.resolve(strict=True) != root or home.resolve(strict=True) != home:
            raise CandidateIsolationError("candidate_root_redirected")
        worktree = None
        if cwd not in (root, root / "npm-root", root / "probe-cwd"):
            if root.parent != cwd / ".agent-runner/cross-repo-candidate/runs":
                raise CandidateIsolationError("candidate_root_outside_task")
            worktree = cwd
        url = env.get("KC_STACK_SERVICE_URL", "")
        endpoint = _SERVICE_URL.fullmatch(url)
        if url and not endpoint:
            raise CandidateIsolationError("candidate_endpoint_invalid")
        return cls(root, worktree, int(endpoint[1]) if endpoint else 0)

    def environment(self, env: Mapping[str, str]) -> dict[str, str]:
        """从空环境构建允许的变量，重置所有临时目录并禁用包管理器联网。"""
        temporary = self.root / "tmp"
        temporary.mkdir(exist_ok=True)
        if temporary.resolve() != temporary:
            raise CandidateIsolationError("candidate_tmp_redirected")
        home = self.root / "home"
        path = ["/usr/bin", "/bin"]
        for tool in ("node", "npm", "uv"):
            executable = shutil.which(tool)
            if executable:
                path.insert(0, str(Path(executable).absolute().parent))
        if "VIRTUAL_ENV" in env:
            path[:0] = [
                str(self.root / p) for p in ("cli-bin", "venv/bin", "npm-root/node_modules/.bin")
            ]
        return {
            **{key: value for key, value in env.items() if key in _ALLOWED_KEYS},
            "PATH": os.pathsep.join(dict.fromkeys(path)),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "TMPDIR": str(temporary),
            "TMP": str(temporary),
            "TEMP": str(temporary),
            "UV_OFFLINE": "1",
            "UV_PYTHON_DOWNLOADS": "never",
            "npm_config_offline": "true",
            "NO_PROXY": "127.0.0.1,localhost",
        }

    def launch(
        self, argv: Sequence[str], env: Mapping[str, str]
    ) -> tuple[list[str], dict[str, str]]:
        """为普通进程与流式协议生成同一组隔离参数和环境。"""
        clean = self.environment(env)
        if self.worktree and not os.path.isabs(argv[0]):
            executable = shutil.which(argv[0], path=clean["PATH"]) or shutil.which(argv[0])
            if not executable:
                raise FileNotFoundError(argv[0])
            argv = [executable, *argv[1:]]
        return self.command(argv), clean

    def command(self, argv: Sequence[str]) -> list[str]:
        """生成强制沙箱命令。路径通过参数传入，禁止将其拼入策略源码。"""
        if not self.available():
            raise CandidateIsolationError("candidate_sandbox_unavailable")
        if not 0 <= self.port <= 65535 or (self.server and not self.port):
            raise CandidateIsolationError("candidate_port_invalid")
        if self.root.resolve(strict=True) != self.root or self.root == self.root.parent:
            raise CandidateIsolationError("candidate_root_invalid")
        rules = [
            "(version 1)",
            "(deny default)",
            '(import "dyld-support.sb")',
            "(allow process-exec process-fork sysctl-read file-read-metadata file-map-executable)",
            "(allow signal process-info* (target self))",
            '(allow file-read* (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share") '
            '(subpath "/usr/bin") (subpath "/bin") (subpath "/Library/Developer") '
            '(subpath "/opt/homebrew/Cellar") (literal "/dev/random") (literal "/dev/urandom") '
            '(literal "/private/etc/hosts") (literal "/private/etc/localtime"))',
            '(allow file-read* file-write* (literal "/dev/null") (subpath (param "RUN")))',
        ]
        params = {"RUN": str(self.root), "SOURCE": str(self.root / "source")}
        rules.append('(deny file-write* (subpath (param "SOURCE")))')
        for tool in ("uv", "node", "npm"):
            found = shutil.which(tool)
            if not found:
                continue
            real = Path(found).resolve()
            params[tool] = str(real)
            rules.append(f'(allow file-read* (literal (param "{tool}")))')
            if tool == "npm" and real.parent.name == "bin" and real.parent.parent.name == "npm":
                params["NPM_LIB"] = str(real.parent.parent)
                rules.append('(allow file-read* (subpath (param "NPM_LIB")))')
        prefix = Path(sys.base_prefix).resolve()
        if prefix not in (Path("/"), Path("/usr"), Path("/usr/local")):
            params["PYTHON"] = str(prefix)
            rules.append('(allow file-read* (subpath (param "PYTHON")))')
        else:
            rules.append('(allow file-read* (subpath "/usr/local/lib"))')
        if self.worktree:
            params["TASK"] = str(self.worktree)
            params["PARENT"] = str(self.worktree / ".agent-runner")
            params["STATE"] = str(self.worktree / ".agent-runner/cross-repo-candidate")
            params["GIT"] = str(self.worktree / ".git")
            rules.extend(
                [
                    '(allow file-read* file-write* (require-all (subpath (param "TASK")) '
                    '(require-not (subpath (param "STATE"))) (require-not (subpath (param "GIT")))))',
                    '(deny file-write-unlink (literal (param "TASK")) (literal (param "PARENT")) (literal (param "STATE")))',
                    '(deny file-read-data file-write* (regex #"/(\\.env(\\..*)?|\\.npmrc|\\.netrc|\\.git-credentials|\\.ssh|\\.aws)(/|$)"))',
                ]
            )
            executable = shutil.which(argv[0])
            if executable and not Path(executable).absolute().is_relative_to(self.worktree):
                params["AGENT"] = str(Path(executable).resolve())
                rules.append('(allow file-read* (literal (param "AGENT")))')
        if self.port:
            action = (
                "network-bind network-inbound (local" if self.server else "network-outbound (remote"
            )
            rules.append(f'(allow {action} ip "localhost:{self.port}"))')
        args = [str(_MAC_SANDBOX)]
        for key, value in params.items():
            args.extend(["-D", f"{key}={value}"])
        return [*args, "-p", "\n".join(rules), *argv]
