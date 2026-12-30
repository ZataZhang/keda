"""跨仓候选与正式来源的隔离构建、安装和四类消费者探针。

所有构建与探针都经 ``IProcessRunner`` 的 ``candidate_sandbox`` 强制隔离执行，
不携带 GitHub/模型/云凭据或用户 Git 配置，且强制离线构建与安装。返回的
``ConsumerProof`` 记录消费者实际解析到的路径、标识和制品摘要，而非配置声称值。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    CANDIDATE_CHILD_ENV_PROFILE,
    WORKFLOW_CHILD_ENV_PROFILE,
    IProcessRunner,
)
from backend.core.shared.models.cross_repo_candidate import (
    CANDIDATE_ISOLATION_VERSION,
    ConsumerProof,
)
from backend.core.use_cases.cross_repo_candidate_policy import configured_consumer_kinds
from backend.infrastructure.candidate_service import (
    CandidateServiceManager,
    CandidateServiceRequest,
)

_PY_MODULE_PROBE = (
    "import importlib,json,sys;"
    "m=importlib.import_module(sys.argv[1]);"
    "print(json.dumps({'file':getattr(m,'__file__',''),"
    "'marker':str(getattr(m,'CANDIDATE_MARKER',getattr(m,'MARKER',getattr(m,'__version__',''))))}))"
)
_PY_HTTP_PROBE = (
    "import json,sys,urllib.request;"
    "op=urllib.request.build_opener(urllib.request.ProxyHandler({}));"
    "body=op.open(sys.argv[1],timeout=2).read().decode('utf-8').strip();"
    "d=json.loads(body) if body.startswith('{') else {'marker':body};"
    "print(json.dumps({'marker':str(d.get('marker') or d.get('version') or '')}))"
)
_NODE_PROBE_SOURCE = (
    "const p = process.argv[2]; const m = require(p);"
    "process.stdout.write(JSON.stringify({resolved: require.resolve(p),"
    " marker: String(m.MARKER || m.marker || m.version || '')}));"
)
_SAFE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BUILD_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TMP",
    "TEMP",
    "USER",
    "LOGNAME",
    "SHELL",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
)


class CandidateBuildError(RuntimeError):
    """候选或正式环境构建/消费证明失败；调用方必须失败关闭而非回落共享环境。"""


@dataclass(frozen=True)
class GitCheckoutSpec:
    """一次按不可变提交号做只读检出的参数。

    Attributes:
        git_remote: 可信本地配置给出的远端地址（或测试本地裸仓路径）。
        ref_name: 需核实的远端分支名（候选 head 分支或目标 base 分支）。
        commit_sha: 要求精确检出的 40 位提交号。
        source_dir: 独占的检出目录（尚不存在或为空目录）。
        verify_ancestor_of_base: 正式来源模式下要求提交可从 base 分支到达。
    """

    git_remote: str
    ref_name: str
    commit_sha: str
    source_dir: Path
    verify_ancestor_of_base: bool = False


@dataclass(frozen=True)
class CandidateBuildRequest:
    """在已核实提交上构建四类消费者并生成子进程环境覆盖。

    Attributes:
        source_dir: 已按提交号检出的候选/正式源码目录。
        run_dir: 本次租约独占的运行目录（venv、npm、CLI 包装均写入此目录下）。
        source_policy: 本机可信来源授权字典（``delivery-sources.toml`` 项）。
        mode: ``candidate`` 或 ``final``。
        git_remote: 用于记录解析上下文的远端地址。
    """

    source_dir: Path
    run_dir: Path
    source_policy: dict
    mode: str
    git_remote: str


@dataclass(frozen=True)
class CandidateBuildOutcome:
    """构建探针结果。

    Attributes:
        proofs: 各消费者实际读到的证明。
        child_env: 传给下游子进程的环境覆盖键值对。
        service_handle_dict: 服务进程凭证字典（未启用服务时为 None）。
    """

    proofs: tuple[ConsumerProof, ...]
    child_env: dict[str, str]
    service_handle_dict: dict | None


@dataclass(frozen=True)
class BuildTools:
    """本机受信任构建工具绝对路径。"""

    uv: str
    npm: str
    node: str


def resolve_build_tools() -> BuildTools:
    """解析本机已有的 uv、npm、node 可执行文件绝对路径。

    Returns:
        BuildTools: 三个工具的绝对路径。

    Raises:
        CandidateBuildError: 任一必需工具在本机 PATH 中不存在。
    """
    paths: dict[str, str] = {}
    for name in ("uv", "npm", "node"):
        found = shutil.which(name)
        if not found:
            raise CandidateBuildError(f"tool_missing:{name}")
        paths[name] = found
    return BuildTools(uv=paths["uv"], npm=paths["npm"], node=paths["node"])


def clean_candidate_env(home_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    """构造不含凭据、代理与用户配置的白名单环境变量。

    Args:
        home_dir: 任务独占的空 HOME 目录。
        extra: 追加覆盖的非凭据变量。

    Returns:
        dict[str, str]: 可直接用于子进程的白名单环境字典。
    """
    env = {key: os.environ[key] for key in _BUILD_ENV_KEYS if key in os.environ}
    env.update(
        {
            "HOME": str(home_dir),
            "XDG_CONFIG_HOME": str(home_dir / ".config"),
            "XDG_CACHE_HOME": str(home_dir / ".cache"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "PIP_NO_INDEX": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_NO_CACHE_DIR": "1",
            "npm_config_update_notifier": "false",
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "npm_config_loglevel": "error",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "UV_NO_CONFIG": "1",
        }
    )
    env.update(extra or {})
    return env


@dataclass(frozen=True)
class _ToolRunner:
    """分开绑定宿主 Git 传输与隔离构建的执行环境。"""

    runner: IProcessRunner
    profile: str

    def run(self, command: list[str], cwd: Path, env: dict[str, str]) -> str:
        """执行限时工具命令，非零即停止准备。"""
        result = self.runner.run(
            command,
            cwd=cwd,
            check=False,
            capture_output=True,
            timeout=180,
            env_profile=self.profile,
            env_overrides=env,
        )
        if result.return_code != 0:
            raise CandidateBuildError(
                f"command_failed:{Path(command[0]).name}:{result.return_code}:{result.stderr[-300:]}"
            )
        return result.stdout.strip()


def checkout_verified_commit(
    spec: GitCheckoutSpec, process_runner: IProcessRunner, home_dir: Path
) -> tuple[str, str]:
    """克隆远端并只读检出指定不可变提交，核对远端分支指针与祖先关系。

    Args:
        spec: 检出参数（远端、分支、提交号、目标目录）。
        process_runner: 进程执行端口。
        home_dir: 干净 HOME 目录。

    Returns:
        tuple[str, str]: ``(remote_branch_tip_sha, tree_sha)``。

    Raises:
        CandidateBuildError: 远端指针与绑定提交不一致、提交不在目标 base 或检出失败。
    """
    transport = _ToolRunner(process_runner, WORKFLOW_CHILD_ENV_PROFILE)
    git_bin = shutil.which("git") or "git"
    spec.source_dir.parent.mkdir(parents=True, exist_ok=True)
    ls_remote_out = transport.run(
        [git_bin, "ls-remote", spec.git_remote, f"refs/heads/{spec.ref_name}"],
        spec.source_dir.parent,
        clean_candidate_env(home_dir),
    )
    remote_tip = ls_remote_out.split()[0] if ls_remote_out.split() else ""
    transport.run(
        [git_bin, "clone", "--no-checkout", "--no-tags", spec.git_remote, str(spec.source_dir)],
        spec.source_dir.parent,
        clean_candidate_env(home_dir),
    )
    transport.run(
        [
            git_bin,
            "-C",
            str(spec.source_dir),
            "fetch",
            "--no-tags",
            "origin",
            f"+refs/heads/{spec.ref_name}:refs/remotes/origin/{spec.ref_name}",
        ],
        spec.source_dir,
        clean_candidate_env(home_dir),
    )
    if spec.verify_ancestor_of_base:
        ancestry = process_runner.run(
            [git_bin, "merge-base", "--is-ancestor", spec.commit_sha, "FETCH_HEAD"],
            cwd=spec.source_dir,
            check=False,
            capture_output=True,
            timeout=180,
            env_profile=WORKFLOW_CHILD_ENV_PROFILE,
            env_overrides=clean_candidate_env(home_dir),
        )
        if ancestry.return_code != 0:
            raise CandidateBuildError("merge_commit_not_on_target_base")
    else:
        branch_check = process_runner.run(
            [git_bin, "merge-base", "--is-ancestor", spec.commit_sha, "FETCH_HEAD"],
            cwd=spec.source_dir,
            check=False,
            capture_output=True,
            timeout=180,
            env_profile=WORKFLOW_CHILD_ENV_PROFILE,
            env_overrides=clean_candidate_env(home_dir),
        )
        if branch_check.return_code != 0 or remote_tip != spec.commit_sha:
            raise CandidateBuildError("candidate_head_ref_mismatch")
    transport.run(
        [git_bin, "checkout", "--detach", spec.commit_sha],
        spec.source_dir,
        clean_candidate_env(home_dir),
    )
    head_text = transport.run(
        [git_bin, "rev-parse", "HEAD"],
        spec.source_dir,
        clean_candidate_env(home_dir),
    )
    if head_text != spec.commit_sha:
        raise CandidateBuildError("checkout_sha_mismatch")
    tree_sha = transport.run(
        [git_bin, "rev-parse", "HEAD^{tree}"],
        spec.source_dir,
        clean_candidate_env(home_dir),
    )
    return remote_tip, tree_sha


def _safe_subdir(source_dir: Path, relative: str) -> Path:
    """解析授权配置中的相对子目录并拒绝越出源码树。"""
    candidate_path = Path(relative)
    if candidate_path.is_absolute() or ".." in candidate_path.parts:
        raise CandidateBuildError("unsafe_relative_policy_path")
    resolved = (source_dir / candidate_path).resolve()
    if not resolved.is_relative_to(source_dir.resolve()) or not resolved.is_dir():
        raise CandidateBuildError(f"policy_dir_missing:{relative}")
    return resolved


def _safe_relative_file(source_dir: Path, relative: str) -> Path:
    """解析授权配置中的相对文件路径并拒绝越出源码树。"""
    candidate_path = Path(relative)
    if candidate_path.is_absolute() or ".." in candidate_path.parts:
        raise CandidateBuildError("unsafe_relative_policy_path")
    resolved = (source_dir / candidate_path).resolve()
    if not resolved.is_relative_to(source_dir.resolve()) or not resolved.is_file():
        raise CandidateBuildError(f"policy_file_missing:{relative}")
    return resolved


def _sha256_file(path: Path) -> str:
    """计算文件内容的 SHA-256 十六进制摘要。"""
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def _venv_python(venv_dir: Path) -> Path:
    """返回 venv 内 Python 解释器路径（POSIX / Windows 兼容）。"""
    posix_python = venv_dir / "bin" / "python"
    return posix_python if posix_python.exists() else venv_dir / "Scripts" / "python.exe"


def build_candidate_consumers(
    request: CandidateBuildRequest,
    process_runner: IProcessRunner,
    service_manager: CandidateServiceManager,
) -> CandidateBuildOutcome:
    """构建隔离 Python/npm/服务/CLI 环境并运行真实消费者探针。

    Args:
        request: 构建请求（已核实的源码检出与独占运行目录）。
        process_runner: 进程执行端口。
        service_manager: 回环服务托管实现。

    Returns:
        CandidateBuildOutcome: 四类（或策略指定）消费证明与下游子进程环境覆盖。

    Raises:
        CandidateBuildError: 任一构建、安装、路径归属或消费探针失败。
    """
    isolated = _ToolRunner(process_runner, CANDIDATE_CHILD_ENV_PROFILE)
    tools = resolve_build_tools()
    kinds = configured_consumer_kinds(request.source_policy)
    run_dir = request.run_dir.resolve()
    home_dir = run_dir / "home"
    probe_cwd = run_dir / "probe-cwd"
    venv_dir = run_dir / "venv"
    wheel_dir = run_dir / "wheelhouse"
    pack_dir = run_dir / "npm-packs"
    npm_root = run_dir / "npm-root"
    cli_bin_dir = run_dir / "cli-bin"
    for directory in (home_dir, probe_cwd, wheel_dir, pack_dir, npm_root, cli_bin_dir):
        directory.mkdir(parents=True, exist_ok=True)
    base_env = clean_candidate_env(home_dir)
    isolated.run(
        [
            tools.uv,
            "venv",
            "--offline",
            "--python",
            str(Path(sys.executable).resolve()),
            str(venv_dir),
        ],
        run_dir,
        base_env,
    )
    venv_python = str(_venv_python(venv_dir))
    uv_cache_env = clean_candidate_env(home_dir, {"UV_CACHE_DIR": str(run_dir / "uv-cache")})

    proofs: list[ConsumerProof] = []
    service_handle = None
    service_url = ""

    if "python" in kinds:
        project_dir = _safe_subdir(
            request.source_dir, str(request.source_policy.get("stack_python_project", "."))
        )
        module_name = str(request.source_policy.get("stack_python_import", "")).strip()
        if not module_name:
            raise CandidateBuildError("python_import_unconfigured")
        isolated.run(
            [
                tools.uv,
                "build",
                "--python",
                venv_python,
                "--wheel",
                "--no-build-isolation",
                "--offline",
                "--out-dir",
                str(wheel_dir),
                str(project_dir),
            ],
            run_dir,
            uv_cache_env,
        )
        wheels = sorted(wheel_dir.glob("*.whl"))
        if len(wheels) != 1:
            raise CandidateBuildError("wheel_output_not_unique")
        wheel_path = wheels[0]
        isolated.run(
            [tools.uv, "pip", "install", "--python", venv_python, "--no-index", str(wheel_path)],
            run_dir,
            uv_cache_env,
        )
        module_probe_env = clean_candidate_env(
            home_dir, {"PYTHONPATH": "", "PYTHONNOUSERSITE": "1"}
        )
        raw_module = isolated.run(
            [venv_python, "-I", "-c", _PY_MODULE_PROBE, module_name],
            probe_cwd,
            module_probe_env,
        )
        parsed_module = json.loads(raw_module.splitlines()[-1])
        module_file = str(Path(parsed_module["file"]).resolve())
        if not module_file or not Path(module_file).is_relative_to(venv_dir):
            raise CandidateBuildError("python_loaded_outside_task_venv")
        if not parsed_module["marker"]:
            raise CandidateBuildError("python_marker_missing")
        proofs.append(
            ConsumerProof(
                kind="python",
                loaded_path=module_file,
                marker=str(parsed_module["marker"]),
                artifact_sha256=_sha256_file(wheel_path),
                detail=venv_python,
            )
        )

    if "npm" in kinds:
        npm_project = _safe_subdir(
            request.source_dir, str(request.source_policy.get("stack_npm_project", "."))
        )
        package_meta = json.loads(
            _safe_relative_file(npm_project, "package.json").read_text(encoding="utf-8")
        )
        package_name = str(package_meta.get("name", "")).strip()
        if not package_name or not _SAFE_NAME_RE.fullmatch(package_name):
            raise CandidateBuildError("npm_package_name_invalid")
        npm_env = clean_candidate_env(
            home_dir,
            {"npm_config_cache": str(run_dir / "npm-cache"), "PATH": base_env.get("PATH", "")},
        )
        isolated.run(
            [tools.npm, "pack", str(npm_project), "--pack-destination", str(pack_dir)],
            run_dir,
            npm_env,
        )
        tarballs = sorted(pack_dir.glob("*.tgz"))
        if len(tarballs) != 1:
            raise CandidateBuildError("npm_tarball_not_unique")
        tarball = tarballs[0]
        isolated.run(
            [
                tools.npm,
                "install",
                "--prefix",
                str(npm_root),
                str(tarball),
                "--ignore-scripts",
                "--no-audit",
                "--no-fund",
                "--offline",
            ],
            npm_root,
            npm_env,
        )
        lock_path = npm_root / "package-lock.json"
        if not lock_path.is_file():
            raise CandidateBuildError("npm_isolated_lock_missing")
        probe_script = npm_root / "probe.cjs"
        with probe_script.open("x", encoding="utf-8") as probe:
            probe.write(_NODE_PROBE_SOURCE + "\n")
        raw_node = isolated.run(
            [tools.node, str(probe_script), package_name],
            probe_cwd,
            clean_candidate_env(home_dir, {"NODE_PATH": str(npm_root / "node_modules")}),
        )
        parsed_node = json.loads(raw_node)
        resolved_module = str(Path(parsed_node["resolved"]).resolve())
        expected_node_root = (npm_root / "node_modules").resolve()
        if not resolved_module or not Path(resolved_module).is_relative_to(expected_node_root):
            raise CandidateBuildError("npm_resolved_outside_task_dir")
        if not parsed_node["marker"]:
            raise CandidateBuildError("npm_marker_missing")
        proofs.append(
            ConsumerProof(
                kind="npm",
                loaded_path=resolved_module,
                marker=str(parsed_node["marker"]),
                artifact_sha256=_sha256_file(tarball),
                detail=str(lock_path),
            )
        )

    cli_name = str(request.source_policy.get("stack_cli_name", "candidate-cli"))
    if not _SAFE_NAME_RE.fullmatch(cli_name):
        raise CandidateBuildError("cli_name_invalid")
    cli_path = _safe_relative_file(
        request.source_dir, str(request.source_policy.get("stack_cli_entry", "cli.py"))
    )
    cli_bin_dir.mkdir(parents=True, exist_ok=True)
    wrapper_path = cli_bin_dir / cli_name
    if cli_bin_dir.resolve() != cli_bin_dir:
        raise CandidateBuildError("cli_dir_redirected")
    with wrapper_path.open("x", encoding="utf-8") as wrapper:
        wrapper.write(
            f'#!/bin/sh\nexec {shlex.quote(venv_python)} {shlex.quote(str(cli_path))} "$@"\n'
        )
        os.fchmod(wrapper.fileno(), 0o755)

    path_parts = [str(cli_bin_dir), str(venv_dir / "bin"), str(npm_root / "node_modules" / ".bin")]
    if base_env.get("PATH"):
        path_parts.append(base_env["PATH"])
    (run_dir / "tmp").mkdir(parents=True, exist_ok=True)
    child_env = {
        "KC_STACK_ISOLATION": CANDIDATE_ISOLATION_VERSION,
        "TMPDIR": str(run_dir / "tmp"),
        "PATH": os.pathsep.join(path_parts),
        "VIRTUAL_ENV": str(venv_dir),
        "PYTHONNOUSERSITE": "1",
        "PYTHONPATH": "",
        "NODE_PATH": str(npm_root / "node_modules"),
        "npm_config_prefix": str(npm_root),
        "HOME": str(home_dir),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "PIP_NO_INDEX": "1",
        "UV_CACHE_DIR": str(run_dir / "uv-cache"),
    }

    if "cli" in kinds:
        cli_probe = process_runner.run(
            ["/bin/sh", "-c", f'command -v "{cli_name}"; "{cli_name}" --version'],
            cwd=probe_cwd,
            check=False,
            capture_output=True,
            timeout=180,
            env_profile=CANDIDATE_CHILD_ENV_PROFILE,
            env_overrides=clean_candidate_env(home_dir, child_env),
        )
        cli_lines = [line.strip() for line in cli_probe.stdout.splitlines() if line.strip()]
        if cli_probe.return_code != 0 or len(cli_lines) < 2:
            raise CandidateBuildError("cli_consumer_failed")
        resolved_cli = str(Path(cli_lines[0]).resolve())
        if not Path(resolved_cli).is_relative_to(run_dir):
            raise CandidateBuildError("cli_resolved_outside_task_dir")
        cli_marker = cli_lines[1]
        if not cli_marker:
            raise CandidateBuildError("cli_marker_missing")
        proofs.append(
            ConsumerProof(
                kind="cli",
                loaded_path=resolved_cli,
                marker=cli_marker,
                artifact_sha256=_sha256_file(cli_path),
                detail=str(wrapper_path),
            )
        )

    if "service" in kinds:
        service_file = _safe_relative_file(
            request.source_dir, str(request.source_policy.get("stack_service_entry", "service.py"))
        )
        health_path = str(request.source_policy.get("stack_service_health", "/health"))
        service_env = clean_candidate_env(
            home_dir,
            {
                "PATH": child_env["PATH"],
                "VIRTUAL_ENV": str(venv_dir),
                "PYTHONPATH": "",
                "PYTHONNOUSERSITE": "1",
            },
        )
        service_handle, _ = service_manager.start(
            CandidateServiceRequest(
                argv=(
                    venv_python,
                    str(service_file),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "{port}",
                ),
                cwd=request.source_dir,
                env=service_env,
                health_path=health_path,
                ready_timeout_seconds=20.0,
                log_path=run_dir / "service.log",
                sandbox_root=run_dir,
            )
        )
        service_url = service_handle.url
        child_env["KC_STACK_SERVICE_URL"] = service_url
        try:
            raw_http = isolated.run(
                [venv_python, "-I", "-c", _PY_HTTP_PROBE, f"{service_url}{health_path}"],
                probe_cwd,
                clean_candidate_env(home_dir, {"KC_STACK_SERVICE_URL": service_url}),
            )
            http_marker = str(json.loads(raw_http.splitlines()[-1])["marker"])
            if not http_marker:
                raise CandidateBuildError("service_consumer_marker_missing")
            proofs.append(
                ConsumerProof(
                    kind="service",
                    loaded_path=str(service_file.resolve()),
                    marker=http_marker,
                    artifact_sha256=_sha256_file(service_file),
                    detail=service_url,
                )
            )

        except Exception:
            service_manager.stop(service_handle)
            raise

    child_env["KC_STACK_CANDIDATE_MODE"] = request.mode
    return CandidateBuildOutcome(
        proofs=tuple(proofs),
        child_env=child_env,
        service_handle_dict=service_handle.to_dict() if service_handle is not None else None,
    )


__all__ = [
    "BuildTools",
    "CandidateBuildError",
    "CandidateBuildOutcome",
    "CandidateBuildRequest",
    "GitCheckoutSpec",
    "build_candidate_consumers",
    "checkout_verified_commit",
    "clean_candidate_env",
    "resolve_build_tools",
]
