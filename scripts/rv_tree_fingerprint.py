"""计算排除 PRD 与证据目录后的实现树指纹。"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path


PRD_RELATIVE_PATH = (
    "tasks/pending/P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md"
)
EVIDENCE_RELATIVE_PATH = (
    "tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning"
)


def implementation_fingerprint(project_root: Path) -> str:
    """计算排除可变交付记录后的实现变更指纹。"""
    implementation_diff = subprocess.run(
        [
            "git",
            "diff",
            "HEAD",
            "--binary",
            "--",
            ".",
            f":(exclude){PRD_RELATIVE_PATH}",
            f":(exclude){EVIDENCE_RELATIVE_PATH}/**",
        ],
        cwd=project_root,
        check=True,
        capture_output=True,
    ).stdout
    digest = hashlib.sha256(implementation_diff)
    untracked_paths = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
        cwd=project_root,
        check=True,
        capture_output=True,
    ).stdout.split(b"\0")
    for path_bytes in sorted(value for value in untracked_paths if value):
        relative_path = path_bytes.decode("utf-8")
        if relative_path == PRD_RELATIVE_PATH or relative_path.startswith(
            f"{EVIDENCE_RELATIVE_PATH}/"
        ):
            continue
        absolute_path = project_root / relative_path
        if not absolute_path.is_file():
            continue
        digest.update(path_bytes)
        digest.update(absolute_path.read_bytes())
    return digest.hexdigest()
