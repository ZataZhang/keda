"""选择任务分支配套文件，并将本地变更三方合并到发布 worktree。"""

from __future__ import annotations

import hashlib
import shlex
import tempfile
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner


@dataclass(frozen=True)
class PublicationCompanions:
    """已展开且按仓库相对路径排序的配套文件。"""

    paths: tuple[str, ...] = ()

    @property
    def fingerprint(self) -> str:
        """生成恢复时用于核对文件清单的摘要。"""
        return hashlib.sha256("\0".join(self.paths).encode()).hexdigest()

    def recovery_command(self, prd: Path, issue_number: int, ready: bool) -> str:
        """保留文件清单和排队意图，以便恢复同一个 Issue。"""
        arguments = [
            "kc",
            "issue",
            "create",
            prd.as_posix(),
            "--recover-issue",
            str(issue_number),
            "--ready" if ready else "--no-ready",
        ]
        for path in self.paths:
            arguments.append(f"--include={path}")
        return shlex.join(arguments)

    @classmethod
    def select(
        cls, repo: Path, includes: tuple[str, ...], prd: Path, runner: IProcessRunner
    ) -> PublicationCompanions:
        """展开显式路径，沿用 Git 忽略规则，并排除主 PRD。"""
        selected: set[str] = set()
        for raw_path in includes:
            relative = Path(raw_path)
            source = repo / relative
            if (
                relative.is_absolute()
                or relative == Path(".")
                or ".." in relative.parts
                or ".git" in (part.lower() for part in relative.parts)
                or source.resolve() != repo.resolve() / relative
                or not source.exists()
            ):
                raise ValueError(f"Invalid repository-relative --include path: {raw_path}")
            listed = runner.run(
                [
                    "git",
                    "--literal-pathspecs",
                    "ls-files",
                    "-z",
                    "--cached",
                    "--others",
                    "--exclude-standard",
                    "--",
                    relative.as_posix(),
                ],
                cwd=repo,
            ).stdout
            files = {name for name in listed.split("\0") if name}
            present = {
                name for name in files if (repo / name).exists() or (repo / name).is_symlink()
            }
            if not present:
                raise ValueError(f"No publishable files at --include path: {raw_path}")
            for name in present:
                path = repo / name
                if not path.is_file() or path.resolve() != repo.resolve() / name:
                    raise ValueError(f"Expected a regular companion file: {name}")
            selected.update(present)
        selected.discard(prd.as_posix())
        return cls(tuple(sorted(selected)))

    def stage(self, repo: Path, target: Path, runner: IProcessRunner) -> None:
        """用临时 worktree 的索引生成相对共同祖先的补丁，再合并到目标索引。"""
        if not self.paths:
            return
        source_head = runner.run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        ancestor = runner.run(["git", "merge-base", source_head, "HEAD"], cwd=target).stdout.strip()
        with tempfile.TemporaryDirectory() as scratch:
            patch = Path(scratch) / "companions.patch"
            runner.run(["git", "read-tree", source_head], cwd=target)
            runner.run(
                [
                    "git",
                    "--literal-pathspecs",
                    f"--work-tree={repo.resolve()}",
                    "add",
                    "--",
                    *self.paths,
                ],
                cwd=target,
            )
            runner.run(
                [
                    "git",
                    "--literal-pathspecs",
                    "diff",
                    "--cached",
                    "--binary",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--no-renames",
                    f"--output={patch}",
                    ancestor,
                    "--",
                    *self.paths,
                ],
                cwd=target,
            )
            runner.run(["git", "read-tree", "HEAD"], cwd=target)
            runner.run(["git", "update-index", "--refresh"], cwd=target)
            if patch.stat().st_size:
                runner.run(["git", "apply", "--3way", "--index", str(patch)], cwd=target)
            runner.run(
                ["git", "--literal-pathspecs", "ls-files", "--error-unmatch", "--", *self.paths],
                cwd=target,
            )
