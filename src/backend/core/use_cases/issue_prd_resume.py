"""识别原任务在本机工作树中留下的 PRD 执行进度。"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import unquote

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases.agent_runner_commit import wip_checkpoint_subject
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.agent_runner_feedback import resolve_prd_archive_path
from backend.core.use_cases.agent_runner_prd_delivery_gate import (
    PrdDeliveryError,
    _validate_prd_change_log,
)
from backend.core.use_cases.backlog_prd_worktree import extract_prd_issue_urls
from backend.core.use_cases.issue_prd_companions import PublicationCompanions
from backend.core.use_cases.issue_workspace import (
    has_issue_workspace_binding,
    issue_workspace_identity,
)

_logger = logging.getLogger(__name__)


def _is_local_file(path: Path) -> bool:
    """拒绝空文件、链接及经过符号链接的目录。"""
    return (
        path.is_file()
        and path.resolve() == path
        and path.stat().st_nlink == 1
        and path.stat().st_size > 0
    )


def _only_archived_links(path: str, commit: str, git_output: Callable[..., str]) -> bool:
    """仅认可任务索引中从待办移到归档的已提交链接，拒绝正文、模式和目标异常。"""
    if not re.fullmatch(r"tasks/[\w.-]+\.md", path):
        return False
    for revision in (commit, "HEAD"):
        if not git_output("ls-tree", revision, "--", path).startswith("100644 blob "):
            return False
    published = git_output("show", f"{commit}:{path}")
    current = git_output("show", f"HEAD:{path}")

    def archived_link(match: re.Match[str]) -> str:
        name = match.group(1)
        archived = f"tasks/archive/{name}"
        pending = f"tasks/pending/{name}"
        if f"](archive/{name})" not in current:
            return match.group()
        if git_output("ls-tree", "HEAD", "--", pending):
            return match.group()
        if not git_output("ls-tree", "HEAD", "--", archived).startswith("100644 blob "):
            return match.group()
        return f"](archive/{name})"

    return (
        published != current
        and re.sub(r"\]\(pending/([\w.-]+\.md)\)", archived_link, published) == current
    )


@dataclass(frozen=True)
class PublicationReuse:
    """复用工作树时，由调度方指定用于核对的远端主线跟踪引用。"""

    base_ref: str | None = None


@dataclass(frozen=True)
class PublishedMaterials:
    """本次执行核对的固定发布版本与工作树来源。"""

    branch: str | None
    commit: str
    name: str
    reuse: PublicationReuse | None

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
            self.reuse
            and comparison.return_code == 1
            and comparison.stdout.endswith("\0")
            and name not in selected
            and self.branch
            and self._can_resume(
                issue, worktree, runner, changed_paths=set(comparison.stdout[:-1].split("\0"))
            )
        ):
            _logger.info("Issue #%s: resuming PRD progress from %s", issue.number, commit)
            return
        from backend.core.use_cases.delivery_node_record import record_delivery_outputs

        record_delivery_outputs(framework_blocker="published_materials")
        raise ValueError(
            f"Issue #{issue.number}: published materials differ from {commit}; review before execution."
        )

    def _can_resume(
        self,
        issue: IssueSummary,
        worktree: Path,
        runner: IProcessRunner,
        *,
        changed_paths: set[str],
    ) -> bool:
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
        stem = pending_path.stem
        plan = Path("tasks/evidence") / stem / f"{stem}.verification-plan.md"

        def git_output(*arguments: str) -> str:
            return runner.run(["git", "--literal-pathspecs", *arguments], cwd=worktree).stdout

        if git_output("ls-files", "-u", "--", name, archive, str(plan), *sorted(changed_paths)):
            return False
        if git_output("ls-tree", commit, "--", archive):
            return False
        companions = sorted(changed_paths - {name})
        if (
            len(companions) == 1
            and changed_paths == set(companions)
            and git_output("branch", "--show-current").strip() == branch
            and git_output("rev-parse", "HEAD").strip() == commit
            and git_output("ls-tree", commit, "--", companions[0]).startswith("100644 blob ")
            and not git_output("diff", "--cached", "--name-only", "HEAD", "--", *companions)
            and not git_output("diff", "--summary", "HEAD", "--", *companions)
            and _navigation_additions(
                worktree, companions[0], git_output("show", f"{commit}:{companions[0]}")
            )
        ):
            return True
        if not _is_local_file(worktree / plan):
            return False
        published_plan = git_output("ls-tree", commit, "--", plan.as_posix())
        if companions or published_plan:
            # 绑定和分支名都要核对。检查点只解释已提交的附件，不能顺带放行后续编辑。
            if git_output("branch", "--show-current").strip() != branch:
                return False
            lineage = git_output(
                "log", "--first-parent", "--format=%P", f"{commit}..HEAD"
            ).splitlines()
            if not lineage or lineage[-1].split(" ")[0] != commit:
                return False
            if any(not _is_local_file(worktree / path) for path in companions):
                return False
            if companions and git_output("diff", "--name-only", "HEAD", "--", *companions):
                return False
            if (
                not published_plan
                and companions
                and all(_only_archived_links(path, commit, git_output) for path in companions)
            ):
                companions = []
            subject = git_output("show", "-s", "--format=%s", "HEAD").strip()
            if subject == wip_checkpoint_subject(issue.number):
                if published_plan and plan.as_posix() not in companions:
                    return False
            elif (
                companions
                and not published_plan
                and self.reuse
                and self.reuse.base_ref
                and (declaration := parse_dependency_marker(issue.body))
                and declaration.sequence == "via-main"
                and issue.number not in declaration.issue_numbers
            ):
                # 只允许从发布点直接合入主线，后续计划提交不能改写合并后的附件。
                parents = lineage[-1].split()
                if len(parents) != 2:
                    return False
                base_ref = self.reuse.base_ref
                containing_refs = git_output(
                    "for-each-ref", "--contains", parents[1], "--format=%(refname)", base_ref
                ).splitlines()
                if base_ref not in containing_refs:
                    return False
                merged = runner.run(
                    ["git", "merge-tree", "--write-tree", *parents], cwd=worktree, check=False
                )
                if merged.return_code or not re.fullmatch(
                    r"[0-9a-f]{40,64}", merged.stdout.strip()
                ):
                    return False
                if git_output(
                    "diff", "--name-only", merged.stdout.strip(), "HEAD", "--", *companions
                ):
                    return False
            elif companions or published_plan:
                # Stack 只接受声明依赖的实际分支尖端，且合并结果必须逐文件等于上游。
                dependency = parse_dependency_marker(issue.body)
                identity = issue_workspace_identity(issue)
                parents = git_output("show", "-s", "--format=%P", "HEAD").split()
                if (
                    published_plan
                    or not dependency
                    or dependency.sequence != "stack"
                    or not identity
                    or len(parents) != 2
                    or not companions
                ):
                    return False
                upstream_refs = {
                    "refs/heads/" + replace(identity, issue_number=number).branch
                    for number in dependency.issue_numbers
                    if number != issue.number
                }
                refs = git_output(
                    "for-each-ref", "--points-at", parents[1], "--format=%(refname)", "refs/heads"
                ).splitlines()
                if not upstream_refs.intersection(refs) or git_output(
                    "diff", "--name-only", parents[1], "HEAD", "--", *companions
                ):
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


def _navigation_additions(worktree: Path, path: str, original: str) -> bool:
    """仅允许标准 MkDocs 导航追加指向本地文档的列表项，保留原配置与全部旧链接。"""
    from difflib import SequenceMatcher

    import yaml

    source = worktree / path
    if path not in ("mkdocs.yml", "mkdocs.yaml") or not _is_local_file(source):
        return False
    current = source.read_text(encoding="utf-8")
    before, after = original.splitlines(), current.splitlines()
    if before == after:
        return False
    for op, _, _, start, end in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if (
            op != "insert"
            or next(
                (line for line in reversed(after[:start]) if line and not line[0].isspace()), ""
            ).strip()
            != "nav:"
        ):
            return False
        for line in after[start:end]:
            match = re.fullmatch(r" +- [^:#&*!{}\[\]<>|]+: ([\w./-]+\.md)", line)
            if not match:
                return False
            target = Path(match[1])
            if (
                target.is_absolute()
                or ".." in target.parts
                or not _is_local_file(worktree / "docs" / target)
            ):
                return False
    try:
        prior, updated = (yaml.load(text, Loader=yaml.BaseLoader) for text in (original, current))
    except yaml.YAMLError:
        return False
    if (
        not isinstance(prior, dict)
        or not isinstance(updated, dict)
        or prior.get("docs_dir", "docs") != "docs"
    ):
        return False
    old_nav, new_nav = prior.pop("nav", None), updated.pop("nav", None)
    return (
        prior == updated
        and isinstance(old_nav, list)
        and isinstance(new_nav, list)
        and old_nav != new_nav
    )
