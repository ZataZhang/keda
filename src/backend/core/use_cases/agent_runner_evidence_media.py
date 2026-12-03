"""运行看板「证据」胶囊按钮的后端解析：在仓库里找到可播放的视觉证据。

一个任务的人审证据有三种落点：执行 worktree 的 .iar/evidence/<stem>/、仓库根的
.iar/evidence/<stem>/（历史遗留），以及随代码提交的 tasks/evidence/<stem>/。本
模块只回答「有没有、在哪」，不读文件内容，也不决定怎么展示。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from backend.core.use_cases.issue_workspace import local_issue_worktree_paths

#: 可播放的视频后缀，顺序即优先级。
VIDEO_SUFFIXES: tuple[str, ...] = (".mp4", ".webm", ".mov", ".gif")

#: 人审页候选文件名，顺序即优先级。
PAGE_FILENAMES: tuple[str, ...] = (
    "human-review-checklist.md",
    "human-review.md",
    "README.md",
    "README-evidence.md",
)


@dataclass(frozen=True)
class EvidenceMedia:
    """一个 Issue 的可呈递证据。

    Attributes:
        video_path: 可播放视频的绝对路径；没有时为 None。
        page_path: 本地人审页（Markdown）的绝对路径；没有时为 None。
        page_ref: 人审页文件名（本地或证据分支上的）；没有时为 None。
        source: 证据来源：本地目录或证据分支名；默认 local。
    """

    video_path: Path | None = None
    page_path: Path | None = None
    page_ref: str | None = None
    source: str = "local"

    @property
    def has_any(self) -> bool:
        """返回是否存在任一可呈递证据。"""
        return (
            self.video_path is not None or self.page_path is not None or self.page_ref is not None
        )


def evidence_stem(issue_number: int, prd_path: str | None) -> str:
    """返回证据目录名：有 PRD 时用 PRD 文件名，否则用 issue-<N>。

    Args:
        issue_number: Issue 编号。
        prd_path: Issue 关联的 PRD 相对路径；未关联时为 None。

    Returns:
        str: 证据目录名。
    """
    if prd_path:
        name = Path(prd_path).name
        return name.removesuffix(".md") or f"issue-{issue_number}"
    return f"issue-{issue_number}"


def _candidate_dirs(repo_path: Path, issue_number: int, stem: str) -> tuple[Path, ...]:
    """返回按优先级排列的证据目录候选。

    执行侧的证据目录既可能按 PRD 名（或 issue-<N>）命名，也可能只用 Issue 编号，
    两种都查，避免因为命名差异看不到刚采到的证据。
    """
    worktrees = local_issue_worktree_paths(repo_path, issue_number)
    names = tuple(dict.fromkeys((stem, str(issue_number))))
    return tuple(
        directory
        for name in names
        for directory in (
            repo_path / ".iar" / "evidence" / name,
            *(worktree / ".iar" / "evidence" / name for worktree in worktrees),
            repo_path / "tasks" / "evidence" / name,
            *(worktree / "tasks" / "evidence" / name for worktree in worktrees),
        )
    )


EVIDENCE_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
EVIDENCE_ATTACHMENT_SUFFIXES = EVIDENCE_IMAGE_SUFFIXES | {".txt", ".log", ".md", ".json"}


def evidence_overview(names: list[str]) -> str:
    """生成已有证据的 Markdown 入口。"""
    entries = []
    for name in sorted(names):
        suffix = Path(name).suffix.lower()
        if suffix not in EVIDENCE_ATTACHMENT_SUFFIXES:
            continue
        if not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
            continue
        marker = "!" if suffix in EVIDENCE_IMAGE_SUFFIXES else ""
        entries.append(f"- {marker}[{name}]({quote(name, safe='')})")
    return "\n".join(entries)


def local_evidence_attachments(
    repo_path: Path, issue_number: int, prd_path: str | None
) -> dict[str, Path]:
    """查找任务证据报告和可预览的原始附件。"""
    worktrees = local_issue_worktree_paths(repo_path, issue_number)
    stem = evidence_stem(issue_number, prd_path)
    directories = (
        *_candidate_dirs(repo_path, issue_number, stem),
        *(worktree / ".iar" / "evidence" for worktree in worktrees),
    )
    attachments: dict[str, Path] = {}
    resolved_repo = repo_path.resolve()
    for directory in directories:
        try:
            if not directory.is_dir() or not directory.resolve().is_relative_to(resolved_repo):
                continue
            for candidate in directory.iterdir():
                if (
                    candidate.suffix.lower() in EVIDENCE_ATTACHMENT_SUFFIXES
                    and not candidate.is_symlink()
                    and candidate.is_file()
                ):
                    attachments.setdefault(candidate.name, candidate)
        except OSError:
            continue
    return attachments


def _first_video(directory: Path) -> Path | None:
    """返回目录内按后缀优先级选出的第一个视频文件。"""
    for suffix in VIDEO_SUFFIXES:
        for candidate in sorted(directory.glob(f"*{suffix}")):
            if candidate.is_file() and candidate.stat().st_size > 0:
                return candidate
    return None


def _first_page(directory: Path) -> Path | None:
    """返回目录内按文件名优先级选出的人审页。"""
    for filename in PAGE_FILENAMES:
        candidate = directory / filename
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def find_evidence_media(
    repo_path: Path,
    issue_number: int,
    prd_path: str | None = None,
) -> EvidenceMedia:
    """在仓库里查找该 Issue 的视频与人审页。

    逐个候选目录查找，视频与人审页可以分别来自不同目录（例如视频还在执行
    worktree 里、页面已随代码提交）。任一目录不可读都按「没有」处理。

    Args:
        repo_path: 仓库根目录。
        issue_number: Issue 编号。
        prd_path: Issue 关联的 PRD 相对路径；未关联时为 None。

    Returns:
        EvidenceMedia: 找到的路径；都没有时两个字段均为 None。
    """
    stem = evidence_stem(issue_number, prd_path)
    video_path: Path | None = None
    page_path: Path | None = None
    for directory in _candidate_dirs(repo_path, issue_number, stem):
        try:
            if not directory.is_dir():
                continue
            video_path = video_path or _first_video(directory)
            page_path = page_path or _first_page(directory)
        except OSError:
            continue
        if video_path is not None and page_path is not None:
            break
    return EvidenceMedia(
        video_path=video_path,
        page_path=page_path,
        page_ref=page_path.name if page_path is not None else None,
    )


def resolve_local_evidence_attachment(
    repo_path: Path, issue_number: int, page_path: Path, name: str
) -> Path | None:
    """按清单目录解析附件，并限制在仓库及当前任务 worktree 内。

    Args:
        repo_path: 注册仓库根目录。
        issue_number: 当前任务编号。
        page_path: 人审清单路径。
        name: 相对清单的路径或执行机器上的绝对路径。

    Returns:
        存在且处于允许范围的附件路径，否则返回 None。
    """
    try:
        attachment = (page_path.parent / name).resolve()
        allowed_roots = (repo_path, *local_issue_worktree_paths(repo_path, issue_number))
        if (
            attachment.suffix.lower() in EVIDENCE_ATTACHMENT_SUFFIXES
            and any(attachment.is_relative_to(root.resolve()) for root in allowed_roots)
            and attachment.is_file()
        ):
            return attachment
    except (OSError, ValueError, RuntimeError):
        return None
    return None
