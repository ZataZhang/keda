"""识别原任务在本机工作树中留下的 PRD 执行进度。"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases.agent_runner_feedback import resolve_prd_archive_path
from backend.core.use_cases.agent_runner_prd_delivery_gate import (
    PrdDeliveryError,
    _validate_prd_change_log,
)
from backend.core.use_cases.backlog_prd_worktree import extract_prd_issue_urls
from backend.core.use_cases.issue_prd_companions import PublicationCompanions
from backend.core.use_cases.issue_workspace import has_issue_workspace_binding


_logger = logging.getLogger(__name__)


def _is_local_file(path: Path) -> bool:
    """拒绝空文件、链接及经过符号链接的目录。"""
    return (
        path.is_file()
        and path.resolve() == path
        and path.stat().st_nlink == 1
        and path.stat().st_size > 0
    )


@dataclass(frozen=True)
class PublishedMaterials:
    """本次执行核对的固定发布版本与工作树来源。"""

    branch: str | None
    commit: str
    name: str
    reused: bool

    def verify(self, issue: IssueSummary, worktree: Path, runner: IProcessRunner) -> None:
        """核对发布提交、附件清单及所有发布路径。

        Args:
            issue: 当前任务。
            worktree: 已核对分支的工作树。
            runner: 只读 Git 查询入口。

        Raises:
            ValueError: 材料差异不能归因于原任务续跑。
        """
        commit, name = self.commit, self.name
        runner.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=worktree)
        changed = runner.run(
            ["git", "diff-tree", "--no-commit-id", "-r", "--name-only", "-z", commit],
            cwd=worktree,
        ).stdout
        attachments = issue.body.partition("<!-- kc:attachments -->")[2].partition(
            "<!-- kc:end-attachments -->"
        )[0]
        selected = tuple(unquote(path) for path in re.findall(r"(?m)^- \[(.+?)\]\(", attachments))
        if any(
            not path or Path(path).is_absolute() or ".." in Path(path).parts for path in selected
        ):
            raise ValueError("Invalid published attachment path.")
        if (selected or "kc:companion-files " in issue.body) and (
            f"<!-- kc:companion-files {PublicationCompanions(selected).fingerprint} -->"
            not in issue.body
        ):
            raise ValueError("Attachment manifest does not match the publication.")
        paths = sorted({name, *selected, *(entry for entry in changed.split("\0") if entry)})
        comparison = runner.run(
            [
                "git",
                "--literal-pathspecs",
                "diff",
                "--no-renames",
                "--name-only",
                "-z",
                "--exit-code",
                commit,
                "--",
                *paths,
            ],
            cwd=worktree,
            check=False,
        )
        if comparison.return_code == 0:
            return
        if (
            self.reused
            and comparison.return_code == 1
            and comparison.stdout == f"{name}\0"
            and name not in selected
            and self.branch
            and self._can_resume(issue, worktree, runner)
        ):
            _logger.info("Issue #%s: resuming PRD progress from %s", issue.number, commit)
            return
        raise ValueError(
            f"Issue #{issue.number}: published materials differ from {commit}; review before execution."
        )

    def _can_resume(self, issue: IssueSummary, worktree: Path, runner: IProcessRunner) -> bool:
        """要求任务归属、执行证据和变更记录相符。"""
        branch, commit, name = self.branch, self.commit, self.name
        archive = resolve_prd_archive_path(name)
        if not branch or not archive or not has_issue_workspace_binding(worktree, issue, branch):
            return False
        pending_path, archive_path = worktree / name, worktree / archive
        candidates = [
            path for path in (pending_path, archive_path) if path.exists() or path.is_symlink()
        ]
        if len(candidates) != 1 or not _is_local_file(candidates[0]):
            return False
        # 仅有绑定不代表已执行。验证计划必须属于当前 PRD，且不能来自发布时的输入。
        stem = pending_path.stem
        plan = Path("tasks/evidence") / stem / f"{stem}.verification-plan.md"
        if not _is_local_file(worktree / plan):
            return False
        if runner.run(
            [
                "git",
                "--literal-pathspecs",
                "ls-tree",
                commit,
                "--",
                plan.as_posix(),
                archive_path.relative_to(worktree).as_posix(),
            ],
            cwd=worktree,
        ).stdout:
            return False
        if runner.run(
            ["git", "--literal-pathspecs", "ls-files", "-u", "--", name, archive], cwd=worktree
        ).stdout:
            return False
        published = runner.run(["git", "show", f"{commit}:{name}"], cwd=worktree).stdout
        current = candidates[0].read_text(encoding="utf-8")
        try:
            _validate_prd_change_log(
                file_content=current, baseline_content=published, prd_relative_path=name
            )
        except PrdDeliveryError:
            return False
        return published.splitlines()[:1] == current.splitlines()[:1] and all(
            {url.lower() for url in extract_prd_issue_urls(text)} == {issue.url.lower()}
            for text in (published, current)
        )
