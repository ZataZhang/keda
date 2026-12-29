"""用共同祖先中的状态清单记录尚未完成的视觉验证。"""

import json
import re
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner

_MAX_REFERENCE_BYTES = 64 * 1024 * 1024
_MANIFEST = ".kedacode-visual-review.toml"
_STATE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")


@dataclass(frozen=True)
class VisualScopeReport:
    """一次视觉范围判定对应的 Git 版本及未判定原因。"""

    baseline: str | None
    candidate_sha: str | None
    mode: str
    scope_reason: str

    def _baseline_states(self, worktree: Path, runner: IProcessRunner) -> dict[str, object]:
        """只读取共同祖先的普通文件，拒绝链接、重复项和不完整清单。"""
        if not self.baseline:
            return {}
        listing = runner.run(
            ["git", "--no-replace-objects", "ls-tree", "-l", self.baseline, "--", _MANIFEST],
            cwd=worktree,
            check=False,
        )
        if listing.return_code:
            raise ValueError("无法枚举视觉清单")
        if not listing.stdout.strip():
            return {}
        entry = listing.stdout.split()
        if len(entry) != 5 or entry[:2] != ["100644", "blob"] or entry[4] != _MANIFEST:
            raise ValueError("视觉清单必须是普通文件")
        blob = entry[2]
        if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", blob) or not 0 < int(entry[3]) <= 65536:
            raise ValueError("视觉清单对象或长度无效")
        content = runner.run(
            ["git", "--no-replace-objects", "cat-file", "blob", blob], cwd=worktree, check=False
        )
        if content.return_code:
            raise ValueError("无法读取视觉清单")
        manifest = tomllib.loads(content.stdout)
        states = manifest.get("states")
        version = manifest.get("schema_version")
        if type(version) is not int or version != 1 or not isinstance(states, list) or not states:
            raise ValueError("视觉清单版本或状态列表无效")
        seen: set[tuple[str, str]] = set()
        pending = []
        references: dict[str, list[dict[str, str]]] = {}
        for state in states:
            if not isinstance(state, dict):
                raise TypeError("视觉状态无效")
            page_id, name = state.get("page_id"), state.get("state")
            if not all(
                isinstance(key, str) and _STATE_ID.fullmatch(key) for key in (page_id, name)
            ):
                raise ValueError("视觉状态标识无效")
            if (page_id, name) in seen:
                raise ValueError("视觉状态重复")
            seen.add((page_id, name))
            record = {"page_id": page_id, "state": name, "verdict": "INCONCLUSIVE"}
            pending.append(record)
            if "reference" in state:
                reference = state["reference"]
                if not isinstance(reference, str) or not re.fullmatch(
                    r"design/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.(?:png|jpe?g|webp)", reference
                ):
                    raise ValueError("视觉参考图路径无效")
                references.setdefault(reference, []).append(record)

        if references:
            # 一次读取全部对象元数据，不打开候选工作树文件，也不把对象标识当成读图回执。
            images = runner.run(
                [
                    "git",
                    "--no-replace-objects",
                    "--literal-pathspecs",
                    "ls-tree",
                    "-l",
                    self.baseline,
                    "--",
                    *references,
                ],
                cwd=worktree,
                check=False,
            )
            if images.return_code:
                raise ValueError("无法枚举视觉参考图")
            read_blob = getattr(runner, "read_git_blob", None)
            if read_blob is None:
                raise ValueError("执行器无法读取二进制参考图")
            digests: dict[str, str] = {}
            remaining_bytes = _MAX_REFERENCE_BYTES
            for line in images.stdout.splitlines():
                mode, kind, digest, size, path = line.split()
                if (
                    mode != "100644"
                    or kind != "blob"
                    or path not in references
                    or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", digest)
                    or int(size) <= 0
                ):
                    raise ValueError("视觉参考图对象无效")
                if digest not in digests:
                    remaining_bytes -= int(size)
                    if remaining_bytes < 0:
                        raise ValueError("视觉参考图超出单批读取上限")
                    original = read_blob(worktree, digest)
                    if len(original) != int(size):
                        raise ValueError("视觉参考图读取不完整")
                    digests[digest] = sha256(original).hexdigest()
                for target in references.pop(path):
                    target["reference_digest"] = digests[digest]
                    target["reference_blob"] = digest
            if references:
                raise ValueError("基线缺少视觉参考图")
        return {"baseline_sha": self.baseline, "manifest_blob": blob, "states": pending}

    def write(self, evidence_dir: Path, worktree: Path, runner: IProcessRunner) -> None:
        """原子写入未判定报告，清单错误不会覆盖原有门禁。

        Args:
            evidence_dir: 已确认位于工作树内的证据目录。
            worktree: 当前候选工作树。
            runner: 读取基线对象的进程端口。
        """
        report_path = evidence_dir / "visual-review.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "schema_version": 1,
            "mode": self.mode,
            "candidate_sha": self.candidate_sha,
            "verdict": "INCONCLUSIVE",
            "scope_reason": self.scope_reason,
            "read_receipts": [],
            "fidelity": None,
            "quality": None,
            "round_number": 1,
        }
        try:
            report.update(self._baseline_states(worktree, runner))
        except (TypeError, ValueError, OSError, subprocess.SubprocessError, RecursionError):
            report["manifest_error"] = "invalid or unreadable baseline manifest"
        with tempfile.TemporaryDirectory(dir=evidence_dir) as staging_dir:
            temporary_path = Path(staging_dir) / report_path.name
            temporary_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            temporary_path.replace(report_path)
