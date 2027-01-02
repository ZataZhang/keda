"""把复验命令的依赖和证据字节绑定到本地运行记录。"""

from __future__ import annotations

import hashlib
import platform
import sys
from pathlib import Path

from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.repository_paths import is_local_artifact
from backend.core.use_cases.agent_runner_structured_evidence import EvidenceBlock


def runtime_digest(worktree: Path, config: AppConfig) -> str | None:
    """核对本机运行环境与未被 Git tree 覆盖的发行包，无法读取时拒绝引用。"""
    digest = hashlib.sha256(
        repr(
            (
                sys.version,
                sys.executable,
                platform.platform(),
                platform.machine(),
                config.validation,
                config.runner.verification_commands,
                config.safety,
                config.git,
            )
        ).encode()
    )
    try:
        dist = worktree / "dist"
        if dist.is_symlink():
            return None
        for package in sorted(dist.iterdir()) if dist.is_dir() else ():
            if package.is_dir() or not is_local_artifact(package):
                return None
            digest.update(package.name.encode() + b"\0")
            with package.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    except OSError:
        return None
    return digest.hexdigest()


def evidence_inputs(
    issue: IssueSummary, block: EvidenceBlock, directory: Path, runtime: str
) -> str | None:
    """核对同一工单、断言、负控和逐项原始文件，不接受外链、空文件或缺件。"""
    digest = hashlib.sha256(repr((issue.number, issue.url, issue.body, block, runtime)).encode())
    if not block.evidence_files:
        return None
    try:
        for relative in block.evidence_files:
            path = directory / relative
            if (
                Path(relative).is_absolute()
                or not path.resolve().is_relative_to(directory.resolve())
                or not is_local_artifact(path)
            ):
                return None
            with path.open("rb") as stream:
                digest.update(hashlib.file_digest(stream, "sha256").digest())
    except (OSError, RuntimeError):
        return None
    return digest.hexdigest()
