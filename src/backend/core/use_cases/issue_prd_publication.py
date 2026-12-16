"""把 PRD 安全发布到对应 Issue 的远端任务分支。"""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote
from uuid import uuid4

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import IssueSummary, LabelConfig
from backend.core.use_cases.agent_runner_feedback import extract_prd_path
from backend.core.use_cases.create_issue_from_prd_helpers import (
    ISSUE_LINK_LINE_RE,
    render_issue_link,
    resolve_prd_paths,
    write_issue_link,
)
from backend.core.use_cases.issue_prd_companions import PublicationCompanions
from backend.core.use_cases.issue_prd_github_link import (
    parse_github_slug_from_url,
    pin_prd_github_link,
)
from backend.core.use_cases.issue_prd_snapshot import (
    PublicationSnapshot,
    load_snapshot,
    snapshot_path,
)
from backend.core.use_cases.issue_workspace import issue_branch_name

_logger = logging.getLogger(__name__)
_NO_COMPANIONS = PublicationCompanions()
_PUBLICATION_MARKER_PREFIX = "<!-- kc:prd-publication"
_PUBLICATION_MARKER_RE = re.compile(
    r"<!-- kc:prd-publication version=1 state=(?P<state>pending|published) "
    r"queue_ready=(?P<queue_ready>true|false)"
    r"(?: branch=(?P<branch>(?:kc/(?:[A-Za-z0-9_.%_-]+/){2,3})?issue-\d+) commit=(?P<commit>[0-9a-f]{7,64}))? -->"
)
_ISSUE_URL_RE = re.compile(r"^https?://github\.com/([^/]+)/([^/]+)/issues/(\d+)/?$", re.IGNORECASE)
_PRD_PATH_ANCHOR_LINE_RE = re.compile(r"^\s*(?:[-*]\s+)?PRD path:")


@dataclass(frozen=True)
class IssuePrdPublicationRequest:
    """恢复一个已创建 Issue 的 PRD 发布所需信息。"""

    repo_path: Path
    prd_path: Path
    issue_number: int
    git_remote: str
    git_base_branch: str
    queue_ready: bool | None = None
    labels_config: LabelConfig | None = None
    includes: tuple[str, ...] = ()
    automatic: bool = False


@dataclass(frozen=True)
class IssuePrdPublicationResult:
    """已发布 PRD 的远端提交和 Issue 状态。"""

    issue_url: str
    branch: str
    commit_sha: str
    ready: bool


@dataclass(frozen=True)
class PrdPublicationMetadata:
    """Issue 正文中可恢复的 PRD 发布状态。"""

    state: str
    queue_ready: bool
    branch: str | None = None
    commit_sha: str | None = None


class PrdPublicationConflictError(RuntimeError):
    """远端任务分支上的 PRD 与本次目标内容不一致。"""


def validate_issue_prd_path(repo_path: Path, prd_path: Path) -> tuple[Path, Path]:
    """校验 PRD 是仓库内的 Markdown 文件并返回绝对、相对路径。"""
    absolute_prd_path, relative_prd_path = resolve_prd_paths(repo_path, prd_path)
    if relative_prd_path.suffix.lower() != ".md":
        raise ValueError(f"PRD publication requires a Markdown file: {relative_prd_path}")
    relative_path_text = relative_prd_path.as_posix()
    if "/" not in relative_path_text or any(char.isspace() for char in relative_path_text):
        raise ValueError(
            "PRD publication path must include a directory and contain no whitespace so the "
            "runner can parse its Issue PRD anchor."
        )
    if not absolute_prd_path.is_file():
        raise ValueError(f"PRD file does not exist: {relative_prd_path}")
    return absolute_prd_path, relative_prd_path


def pending_prd_publication_marker(*, queue_ready: bool) -> str:
    """生成新建 Issue 时记录 ready 意图的隐藏 marker。"""
    ready_text = "true" if queue_ready else "false"
    return f"<!-- kc:prd-publication version=1 state=pending queue_ready={ready_text} -->"


def ensure_issue_prd_path_anchor(issue_body: str, relative_prd_path: Path) -> str:
    """确保新 Issue 正文只有一个指向目标 PRD 的机器锚点。"""
    expected_path = relative_prd_path.as_posix()
    anchor_lines = [
        body_line
        for body_line in issue_body.splitlines()
        if _PRD_PATH_ANCHOR_LINE_RE.match(body_line)
    ]
    if len(anchor_lines) == 1 and extract_prd_path(issue_body) == expected_path:
        return issue_body

    canonical_anchor = f"- PRD path: `{expected_path}`"
    body_lines = [
        body_line
        for body_line in issue_body.splitlines()
        if not _PRD_PATH_ANCHOR_LINE_RE.match(body_line)
    ]
    if anchor_lines:
        first_anchor_position = next(
            position
            for position, body_line in enumerate(issue_body.splitlines())
            if _PRD_PATH_ANCHOR_LINE_RE.match(body_line)
        )
        insertion_position = sum(
            1
            for body_line in issue_body.splitlines()[:first_anchor_position]
            if not _PRD_PATH_ANCHOR_LINE_RE.match(body_line)
        )
        body_lines.insert(insertion_position, canonical_anchor)
    else:
        if body_lines and body_lines[-1].strip():
            body_lines.extend(["", "## Canonical PRD", ""])
        body_lines.append(canonical_anchor)
    return "\n".join(body_lines).rstrip() + "\n"


def parse_prd_publication_metadata(issue_body: str) -> PrdPublicationMetadata | None:
    """读取 Issue 正文中的 PRD 发布 marker，拒绝未知版本或损坏数据。"""
    marker_lines = [
        body_line.strip()
        for body_line in issue_body.splitlines()
        if _PUBLICATION_MARKER_PREFIX in body_line
    ]
    if not marker_lines:
        return None
    if len(marker_lines) != 1:
        raise ValueError("Issue body contains multiple PRD publication markers.")
    marker_match = _PUBLICATION_MARKER_RE.fullmatch(marker_lines[0])
    if marker_match is None:
        raise ValueError("Issue body contains an unsupported PRD publication marker.")
    if marker_match.group("state") == "published" and not (
        marker_match.group("branch") and marker_match.group("commit")
    ):
        raise ValueError("Published PRD marker is missing its branch or commit SHA.")
    return PrdPublicationMetadata(
        state=marker_match.group("state"),
        queue_ready=marker_match.group("queue_ready") == "true",
        branch=marker_match.group("branch"),
        commit_sha=marker_match.group("commit"),
    )


def _published_issue_prd_reference(
    *,
    issue_number: int,
    issue_body: str,
    issue_url: str = "",
) -> tuple[str, str] | None:
    """验证发布 marker 并返回固定的任务分支和提交。"""
    publication_metadata = parse_prd_publication_metadata(issue_body)
    if publication_metadata is None or publication_metadata.state != "published":
        return None
    expected_branch = issue_branch_name(IssueSummary(issue_number, "", issue_url, "", ()))
    if publication_metadata.branch not in {expected_branch, f"issue-{issue_number}"}:
        raise ValueError(
            f"Issue #{issue_number} publication marker must point to "
            f"'{expected_branch}', got {publication_metadata.branch!r}."
        )
    if publication_metadata.commit_sha is None:
        raise ValueError(f"Issue #{issue_number} published PRD marker is missing its commit SHA.")
    return publication_metadata.branch, publication_metadata.commit_sha


def published_issue_prd_branch(
    *, issue_number: int, issue_body: str, issue_url: str = ""
) -> str | None:
    """返回已发布 PRD 的分支，核对完整仓库身份并兼容旧发布标记。

    Args:
        issue_number: 当前任务编号。
        issue_body: 含发布标记的 Issue 正文。
        issue_url: 当前任务完整 URL；旧离线调用可省略。

    Returns:
        已发布分支名；尚未发布时返回 None。

    Raises:
        ValueError: 发布标记损坏，或分支不属于当前任务。
    """
    published_reference = _published_issue_prd_reference(
        issue_number=issue_number,
        issue_body=issue_body,
        issue_url=issue_url,
    )
    return published_reference[0] if published_reference is not None else None


def published_prd_url(issue: IssueSummary) -> str | None:
    """按真实仓库和固定提交生成看板链接，不采用正文提供的任意跳转目标。"""
    try:
        reference = _published_issue_prd_reference(
            issue_number=issue.number, issue_body=issue.body, issue_url=issue.url
        )
        if not reference:
            return None
        slug, number = _parse_issue_url(issue.url)
        path = _normalize_prd_anchor(extract_prd_path(issue.body) or "")
        if (
            number != issue.number
            or not path.endswith(".md")
            or not re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", slug)
        ):
            return None
        return f"https://github.com/{slug}/blob/{reference[1]}/{quote(path, safe='/')}"
    except ValueError:
        return None


def ensure_published_materials(issue: IssueSummary, worktree: Path, runner: IProcessRunner) -> None:
    """对新发布任务核对固定提交与实际工作树，不重置执行者的任何修改。"""
    metadata = parse_prd_publication_metadata(issue.body)
    if metadata is None:
        return
    if metadata.state != "published" or not metadata.commit_sha:
        raise ValueError(f"Issue #{issue.number}: PRD publication is incomplete.")
    if "kc:submission " not in issue.body:
        return
    name = _normalize_prd_anchor(extract_prd_path(issue.body) or "")
    if not name or not name.endswith(".md"):
        raise ValueError("Missing published PRD anchor.")
    commit = metadata.commit_sha
    runner.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=worktree)
    changed = runner.run(
        ["git", "diff-tree", "--no-commit-id", "-r", "--name-only", "-z", commit],
        cwd=worktree,
    ).stdout
    attachments = issue.body.partition("<!-- kc:attachments -->")[2].partition(
        "<!-- kc:end-attachments -->"
    )[0]
    selected = tuple(unquote(path) for path in re.findall(r"(?m)^- \[(.+?)\]\(", attachments))
    if any(not path or Path(path).is_absolute() or ".." in Path(path).parts for path in selected):
        raise ValueError("Invalid published attachment path.")
    if (selected or "kc:companion-files " in issue.body) and (
        f"<!-- kc:companion-files {PublicationCompanions(selected).fingerprint} -->"
        not in issue.body
    ):
        raise ValueError("Attachment manifest does not match the publication.")
    paths = sorted({name, *selected, *(entry for entry in changed.split("\0") if entry)})
    if runner.run(
        ["git", "--literal-pathspecs", "diff", "--quiet", commit, "--", *paths],
        cwd=worktree,
        check=False,
    ).return_code:
        raise ValueError(
            f"Issue #{issue.number}: published materials differ from {commit}; review before execution."
        )


def read_published_issue_prd_text(
    *,
    issue: IssueSummary,
    repo_path: Path,
    git_remote: str,
    process_runner: IProcessRunner,
) -> str | None:
    """从发布 marker 固定的提交读取 PRD，供调度前解析 lifecycle 覆盖。"""
    published_reference = _published_issue_prd_reference(
        issue_number=issue.number,
        issue_body=issue.body,
        issue_url=issue.url,
    )
    if published_reference is None:
        return None
    issue_branch, published_commit_sha = published_reference

    prd_anchor = extract_prd_path(issue.body)
    normalized_prd_anchor = _normalize_prd_anchor(prd_anchor or "")
    if not normalized_prd_anchor or not normalized_prd_anchor.lower().endswith(".md"):
        raise ValueError(
            f"Issue #{issue.number} has an unsafe or invalid PRD path anchor: {prd_anchor!r}."
        )

    remote_ref = f"refs/remotes/{git_remote}/{issue_branch}"
    fetch_result = process_runner.run(
        ["git", "fetch", git_remote, f"+{issue_branch}:{remote_ref}"],
        cwd=repo_path,
        check=False,
    )
    if fetch_result.return_code != 0:
        raise RuntimeError(
            f"Could not fetch published PRD branch '{git_remote}/{issue_branch}' "
            f"for Issue #{issue.number}: {fetch_result.stderr.strip()}"
        )

    process_runner.run(
        ["git", "merge-base", "--is-ancestor", published_commit_sha, remote_ref], cwd=repo_path
    )
    prd_show_result = process_runner.run(
        ["git", "show", f"{published_commit_sha}:{normalized_prd_anchor}"],
        cwd=repo_path,
        check=False,
    )
    if prd_show_result.return_code != 0:
        raise RuntimeError(
            f"Published PRD '{normalized_prd_anchor}' at commit '{published_commit_sha}' "
            f"could not be read from '{git_remote}/{issue_branch}' for Issue #{issue.number}: "
            f"{prd_show_result.stderr.strip()}"
        )
    return prd_show_result.stdout


def recover_issue_prd_publication(
    *,
    request: IssuePrdPublicationRequest,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
) -> IssuePrdPublicationResult:
    """把本地 PRD 发布到已有 Issue 的 ``issue-<N>`` 分支并修复元数据。"""
    if request.issue_number < 1:
        raise ValueError("Issue number must be a positive integer.")
    absolute_prd_path, relative_prd_path = validate_issue_prd_path(
        request.repo_path, request.prd_path
    )
    issue = github_client.get_issue(request.issue_number)
    if issue.number != request.issue_number:
        raise ValueError(
            f"GitHub returned Issue #{issue.number} when Issue #{request.issue_number} was requested."
        )
    if issue.state.upper() != "OPEN":
        raise ValueError(f"Issue #{issue.number} is {issue.state.lower()} and cannot be recovered.")

    github_repo_slug = _resolve_github_repo_slug(
        request.repo_path, request.git_remote, process_runner
    )
    issue_repo_slug, issue_url_number = _parse_issue_url(issue.url)
    if issue_repo_slug.lower() != github_repo_slug.lower():
        raise ValueError(
            f"Issue #{issue.number} belongs to {issue_repo_slug}, but Git remote "
            f"'{request.git_remote}' points to {github_repo_slug}."
        )
    if issue_url_number != request.issue_number:
        raise ValueError(f"Issue URL {issue.url} does not identify Issue #{request.issue_number}.")

    issue_prd_anchor = extract_prd_path(issue.body)
    if issue_prd_anchor is None or _normalize_prd_anchor(issue_prd_anchor) != (
        relative_prd_path.as_posix()
    ):
        raise ValueError(
            f"Issue #{issue.number} PRD path anchor does not match "
            f"'{relative_prd_path.as_posix()}'."
        )

    publication_metadata = parse_prd_publication_metadata(issue.body)
    labels = request.labels_config or LabelConfig()
    if request.automatic and publication_metadata is None:
        raise ValueError("PRD already has a GitHub Issue link without a publication marker.")
    if set(issue.labels).intersection(
        {
            labels.running,
            labels.supervising,
            labels.review,
            labels.human_review,
            labels.waiting,
            labels.blocked,
            labels.failed,
        }
    ):
        raise ValueError(
            f"Issue #{issue.number} has entered execution; publication cannot restart it."
        )
    snapshot = load_snapshot(
        snapshot_path(request.repo_path, request.git_remote, relative_prd_path, process_runner)
    )
    if snapshot and (
        snapshot.marker not in issue.body or snapshot.prd_path != relative_prd_path.as_posix()
    ):
        raise ValueError("Local publication identity does not match the remote Issue.")
    if (
        snapshot
        and request.automatic
        and publication_metadata
        and publication_metadata.state == "published"
    ):
        # 自动接续也必须检验原始材料，不能借旧链接提交新草稿。
        snapshot.validate_source(request.repo_path, issue.url)
    elif snapshot:
        try:
            snapshot.validate_source(request.repo_path, issue.url)
        except ValueError:
            # 显式处理未发布的附件冲突时，允许同一清单内修订附件。正文不得替换。
            if (
                request.automatic
                or not request.includes
                or not publication_metadata
                or publication_metadata.state != "pending"
            ):
                raise
            if absolute_prd_path.read_text(encoding="utf-8") != render_issue_link(
                snapshot.merged_text, issue.url
            ):
                raise
            # 保留显式确认前的路径清单，稍后只合并原选择内的附件。
            snapshot = replace(snapshot, tree="")
    if (
        not snapshot
        and request.automatic
        and publication_metadata
        and publication_metadata.state == "pending"
        and "kc:submission " in issue.body
    ):
        raise ValueError(
            "Resume this pending publication from the original checkout with its frozen materials."
        )
    companions = PublicationCompanions.select(
        request.repo_path,
        request.includes or (snapshot.paths if snapshot and request.automatic else ()),
        relative_prd_path,
        process_runner,
    )
    manifests = re.findall(
        r"^<!-- kc:companion-files ([0-9a-f]{64}) -->$", issue.body, re.MULTILINE
    )
    already_published = publication_metadata and publication_metadata.state == "published"
    if (companions.paths or (manifests and not already_published)) and manifests != [
        companions.fingerprint
    ]:
        raise ValueError("Recovery requires the original --include file selection.")
    if already_published:
        companions = PublicationCompanions()
        if snapshot is None and request.automatic:
            frozen = read_published_issue_prd_text(
                issue=issue,
                repo_path=request.repo_path,
                git_remote=request.git_remote,
                process_runner=process_runner,
            )
            draft = absolute_prd_path.read_text(encoding="utf-8")
            if draft != frozen and render_issue_link(draft, issue.url) != frozen:
                raise ValueError(
                    "Local draft differs from the published PRD. Review the pinned version first."
                )
    if request.queue_ready is not None:
        queue_ready = request.queue_ready
    elif publication_metadata is not None:
        queue_ready = publication_metadata.queue_ready
    else:
        # 旧版 kc issue create 默认创建 ready Issue，恢复入口沿用该默认意图。
        queue_ready = True

    prd_text = absolute_prd_path.read_text(encoding="utf-8")
    _validate_or_restore_issue_link(
        prd_text=prd_text,
        absolute_prd_path=absolute_prd_path,
        issue=issue,
        expected_repo_slug=github_repo_slug,
    )
    prd_text = absolute_prd_path.read_text(encoding="utf-8")
    return _publish_and_finalize_issue_prd(
        snapshot=snapshot,
        issue=issue,
        prd_text=prd_text,
        relative_prd_path=relative_prd_path,
        repo_path=request.repo_path,
        git_remote=request.git_remote,
        git_base_branch=request.git_base_branch,
        github_repo_slug=github_repo_slug,
        queue_ready=queue_ready,
        companions=companions,
        labels_config=request.labels_config or LabelConfig(),
        github_client=github_client,
        process_runner=process_runner,
    )


def publish_prd_for_created_issue(
    *,
    issue: IssueSummary,
    absolute_prd_path: Path,
    relative_prd_path: Path,
    repo_path: Path,
    git_remote: str,
    git_base_branch: str,
    queue_ready: bool,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    labels_config: LabelConfig | None = None,
    companions: PublicationCompanions = _NO_COMPANIONS,
    expected_previous_text: str | None = None,
    snapshot: PublicationSnapshot | None = None,
) -> IssuePrdPublicationResult:
    """发布关联 PRD；显式修订时仅允许替换预期的旧内容。

    Args:
        issue: 带 PRD 锚点的目标 Issue。
        absolute_prd_path: 本地 PRD 绝对路径。
        relative_prd_path: 仓库相对路径。
        repo_path: Git 仓库根目录。
        git_remote: 发布远端。
        git_base_branch: 新任务分支的基线。
        queue_ready: 发布成功后是否入队。
        github_client: 远端客户端。
        process_runner: Git 进程端口。
        labels_config: 标签配置。
        companions: 经校验的仓库配套文件清单。
        expected_previous_text: 显式编辑前的 PRD；None 保持原有禁止覆盖行为。

    Returns:
        发布提交、分支与 ready 状态。

    Raises:
        RuntimeError: 发布失败，错误包含恢复入口。
    """
    try:
        github_repo_slug = _resolve_github_repo_slug(repo_path, git_remote, process_runner)
        issue_repo_slug, issue_url_number = _parse_issue_url(issue.url)
        if issue_repo_slug.lower() != github_repo_slug.lower() or issue_url_number != issue.number:
            raise ValueError(
                f"Created Issue URL {issue.url} does not match configured GitHub repository "
                f"{github_repo_slug} and Issue #{issue.number}."
            )
        if _normalize_prd_anchor(extract_prd_path(issue.body) or "") != (
            relative_prd_path.as_posix()
        ):
            raise ValueError(
                f"Created Issue #{issue.number} PRD path anchor does not match "
                f"'{relative_prd_path.as_posix()}'."
            )
        _validate_or_restore_issue_link(
            prd_text=absolute_prd_path.read_text(encoding="utf-8"),
            absolute_prd_path=absolute_prd_path,
            issue=issue,
            expected_repo_slug=github_repo_slug,
        )
        prd_text = absolute_prd_path.read_text(encoding="utf-8")
        return _publish_and_finalize_issue_prd(
            issue=issue,
            prd_text=prd_text,
            relative_prd_path=relative_prd_path,
            repo_path=repo_path,
            git_remote=git_remote,
            git_base_branch=git_base_branch,
            github_repo_slug=github_repo_slug,
            queue_ready=queue_ready,
            labels_config=labels_config or LabelConfig(),
            github_client=github_client,
            process_runner=process_runner,
            companions=companions,
            expected_previous_text=expected_previous_text,
            snapshot=snapshot,
        )
    except Exception as exc:
        if "Resume this Issue with:" in str(exc):
            raise
        issue_state = issue.state.lower()
        recovery_command = companions.recovery_command(relative_prd_path, issue.number, queue_ready)
        raise RuntimeError(
            f"Issue #{issue.number} ({issue.url}) is {issue_state} and is not marked ready; "
            "its PRD publication did not complete. Resume this Issue with: "
            f"{recovery_command}. Cause: {exc}"
        ) from exc


def _publish_and_finalize_issue_prd(
    *,
    issue: IssueSummary,
    prd_text: str,
    relative_prd_path: Path,
    repo_path: Path,
    git_remote: str,
    git_base_branch: str,
    github_repo_slug: str,
    queue_ready: bool,
    labels_config: LabelConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    companions: PublicationCompanions = _NO_COMPANIONS,
    expected_previous_text: str | None = None,
    snapshot: PublicationSnapshot | None = None,
) -> IssuePrdPublicationResult:
    """发布目标 PRD、固定 Issue 链接并在最后恢复 ready 标签。"""
    issue_branch = published_issue_prd_branch(
        issue_number=issue.number, issue_body=issue.body, issue_url=issue.url
    ) or issue_branch_name(issue)
    try:
        if snapshot:
            prd_text = render_issue_link(snapshot.merged_text, issue.url)
        current_metadata = parse_prd_publication_metadata(issue.body)
        if current_metadata is not None and current_metadata.state == "published":
            published_issue_prd_branch(
                issue_number=issue.number,
                issue_body=issue.body,
                issue_url=issue.url,
            )
        publication_is_current = (
            current_metadata is not None
            and current_metadata.state == "published"
            and current_metadata.branch == issue_branch
            and current_metadata.queue_ready == queue_ready
        )
        if (not queue_ready or not publication_is_current) and labels_config.ready in issue.labels:
            github_client.edit_issue_labels(issue.number, remove=[labels_config.ready])
            issue = replace(
                issue,
                labels=tuple(
                    label_name for label_name in issue.labels if label_name != labels_config.ready
                ),
            )
        if not publication_is_current and not (
            current_metadata
            and current_metadata.state == "published"
            and expected_previous_text is None
        ):
            pending_issue_body = _replace_publication_marker(
                issue.body,
                PrdPublicationMetadata(state="pending", queue_ready=queue_ready),
            )
            if pending_issue_body != issue.body:
                github_client.edit_issue_body(issue.number, pending_issue_body)
                issue = replace(issue, body=pending_issue_body)
        if (
            current_metadata
            and current_metadata.state == "published"
            and expected_previous_text is None
        ):
            fixed = read_published_issue_prd_text(
                issue=issue,
                repo_path=repo_path,
                git_remote=git_remote,
                process_runner=process_runner,
            )
            if fixed != prd_text:
                raise PrdPublicationConflictError(
                    "PRD has different content; remote content was preserved."
                )
        commit_sha = _publish_prd_commit(
            repo_path=repo_path,
            relative_prd_path=relative_prd_path,
            prd_text=prd_text,
            issue_number=issue.number,
            issue_branch=issue_branch,
            git_remote=git_remote,
            git_base_branch=git_base_branch,
            process_runner=process_runner,
            companions=companions,
            expected_previous_text=expected_previous_text,
            snapshot=snapshot,
        )
        if current_metadata is not None and current_metadata.state == "published":
            previous_prd_result = process_runner.run(
                [
                    "git",
                    "show",
                    f"{current_metadata.commit_sha}:{relative_prd_path.as_posix()}",
                ],
                cwd=repo_path,
                check=False,
            )
            if previous_prd_result.return_code != 0 or previous_prd_result.stdout == prd_text:
                # 原发布提交仍是本次 PRD 快照；分支后续提交不应让恢复操作改写固定链接。
                commit_sha = current_metadata.commit_sha or commit_sha
        pinned_issue_body = pin_prd_github_link(
            issue.body,
            relative_prd_path=relative_prd_path,
            github_repo_slug=github_repo_slug,
            commit_sha=commit_sha,
        )
        published_issue_body = _replace_publication_marker(
            pinned_issue_body,
            PrdPublicationMetadata(
                state="published",
                queue_ready=queue_ready,
                branch=issue_branch,
                commit_sha=commit_sha,
            ),
        )
        if snapshot and "<!-- kc:published-changes -->" not in published_issue_body:
            published_issue_body += (
                f"\n<!-- kc:published-changes -->\n[查看发布差异]"
                f"(https://github.com/{github_repo_slug}/commit/{commit_sha})\n"
            )
        if snapshot and snapshot.paths:
            # 公开相对路径清单供另一台机器校验未发生变更的附件。
            attachment_lines = [
                f"- [{quote(path)}](https://github.com/{github_repo_slug}/blob/{commit_sha}/{quote(path)})"
                for path in snapshot.paths
            ]
            if "<!-- kc:attachments -->" not in published_issue_body:
                published_issue_body = (
                    published_issue_body.rstrip()
                    + "\n\n<!-- kc:attachments -->\n"
                    + "\n".join(attachment_lines)
                    + "\n<!-- kc:end-attachments -->\n"
                )
        if snapshot and snapshot.marker not in published_issue_body:
            raise PrdPublicationConflictError("Missing original publication identity.")
        if issue.body != published_issue_body:
            github_client.edit_issue_body(issue.number, published_issue_body)
        confirmed = github_client.get_issue(issue.number)
        if (
            confirmed.state.upper() != "OPEN"
            or confirmed.url != issue.url
            or confirmed.body.strip().splitlines() != published_issue_body.strip().splitlines()
            or set(confirmed.labels) != set(issue.labels)
        ):
            raise PrdPublicationConflictError(
                "Issue changed during publication; ready was not granted."
            )
        if queue_ready and labels_config.ready not in confirmed.labels:
            github_client.edit_issue_labels(issue.number, add=[labels_config.ready])
        elif not queue_ready and labels_config.ready in confirmed.labels:
            github_client.edit_issue_labels(issue.number, remove=[labels_config.ready])
        return IssuePrdPublicationResult(
            issue_url=issue.url,
            branch=issue_branch,
            commit_sha=commit_sha,
            ready=queue_ready,
        )
    except Exception as exc:
        ready_label_present = labels_config.ready in issue.labels
        state_text = issue.state.lower()
        ready_text = "has the ready label" if ready_label_present else "is not marked ready"
        recovery_command = companions.recovery_command(relative_prd_path, issue.number, queue_ready)
        raise RuntimeError(
            f"Issue #{issue.number} ({issue.url}) is {state_text} and {ready_text}; "
            "PRD publication to "
            f"{issue_branch} did not fully complete. Resume this Issue with: "
            f"{recovery_command}. Cause: {exc}"
        ) from exc


def _publish_prd_commit(
    *,
    repo_path: Path,
    relative_prd_path: Path,
    prd_text: str,
    issue_number: int,
    issue_branch: str,
    git_remote: str,
    git_base_branch: str,
    process_runner: IProcessRunner,
    companions: PublicationCompanions = _NO_COMPANIONS,
    expected_previous_text: str | None = None,
    snapshot: PublicationSnapshot | None = None,
) -> str:
    """在临时 Git worktree 中提交 PRD 和配套文件 并普通推送到任务分支。"""
    branch_probe = process_runner.run(
        ["git", "ls-remote", "--exit-code", "--heads", git_remote, f"refs/heads/{issue_branch}"],
        cwd=repo_path,
        check=False,
    )
    if branch_probe.return_code == 0 and branch_probe.stdout.strip():
        fetch_ref = f"refs/heads/{issue_branch}"
        branch_already_exists = True
    elif branch_probe.return_code == 2 or (
        branch_probe.return_code == 0 and not branch_probe.stdout.strip()
    ):
        fetch_ref = f"refs/heads/{git_base_branch}"
        branch_already_exists = False
    else:
        raise RuntimeError(
            f"Could not inspect remote branch '{git_remote}/{issue_branch}': "
            f"{branch_probe.stderr.strip()}"
        )

    publication_fetch_ref = f"refs/kc/issue-prd-publication/{issue_number}/{uuid4().hex}"
    temporary_worktree_path = Path(tempfile.mkdtemp(prefix=f"kc-issue-{issue_number}-prd-"))
    worktree_added = False
    try:
        # FETCH_HEAD 是共享文件；命名临时 ref 可避免并发 Runner fetch 覆盖本次基线。
        process_runner.run(
            [
                "git",
                "fetch",
                "--no-write-fetch-head",
                git_remote,
                f"+{fetch_ref}:{publication_fetch_ref}",
            ],
            cwd=repo_path,
        )
        base_sha = process_runner.run(
            ["git", "rev-parse", publication_fetch_ref], cwd=repo_path
        ).stdout.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", base_sha):
            raise RuntimeError(f"Git returned an invalid commit SHA for {git_remote}/{fetch_ref}.")
        process_runner.run(
            ["git", "worktree", "add", "--detach", str(temporary_worktree_path), base_sha],
            cwd=repo_path,
        )
        worktree_added = True
        worktree_prd_path = temporary_worktree_path / relative_prd_path
        resolved_worktree_path = temporary_worktree_path.resolve()
        resolved_worktree_prd_path = worktree_prd_path.resolve()
        try:
            resolved_worktree_prd_path.relative_to(resolved_worktree_path)
        except ValueError as exc:
            raise PrdPublicationConflictError(
                f"Remote {git_remote}/{issue_branch} has a path escaping the temporary worktree "
                f"at '{relative_prd_path.as_posix()}'."
            ) from exc
        if worktree_prd_path.is_symlink():
            raise PrdPublicationConflictError(
                f"Remote {git_remote}/{issue_branch} has a symlink at "
                f"'{relative_prd_path.as_posix()}'; PRD publication refused to follow it."
            )
        if worktree_prd_path.exists():
            if not worktree_prd_path.is_file():
                raise PrdPublicationConflictError(
                    f"Remote {git_remote}/{issue_branch} has a non-file at "
                    f"'{relative_prd_path.as_posix()}'."
                )
            remote_prd_text = worktree_prd_path.read_text(encoding="utf-8")
            prepared_base = snapshot is not None and not branch_already_exists
            if (
                not prepared_base
                and remote_prd_text != prd_text
                and remote_prd_text != expected_previous_text
            ):
                raise PrdPublicationConflictError(
                    f"Remote {git_remote}/{issue_branch} has different content at "
                    f"'{relative_prd_path.as_posix()}'; remote content was preserved."
                )
        if snapshot:
            if not branch_already_exists and base_sha != snapshot.base:
                process_runner.run(
                    ["git", "merge-base", "--is-ancestor", snapshot.base, base_sha], cwd=repo_path
                )
                changed = process_runner.run(
                    [
                        "git",
                        "--literal-pathspecs",
                        "diff",
                        "--quiet",
                        snapshot.base,
                        base_sha,
                        "--",
                        snapshot.prd_path,
                        *snapshot.paths,
                    ],
                    cwd=repo_path,
                    check=False,
                )
                if changed.return_code:
                    raise PrdPublicationConflictError(
                        "Base materials changed during publication. Review before retrying."
                    )
            if branch_already_exists and not worktree_prd_path.exists():
                # 旧任务分支可能已有配套资源；仅在基线也无主文档时允许安全新增。
                prior = process_runner.run(
                    ["git", "ls-tree", snapshot.base, "--", relative_prd_path.as_posix()],
                    cwd=repo_path,
                )
                if prior.stdout:
                    raise PrdPublicationConflictError(
                        "PRD removed on the task branch; refusing to recreate it."
                    )
                companions.stage(repo_path, temporary_worktree_path, process_runner)
            elif not branch_already_exists:
                if snapshot.tree:
                    snapshot.stage(temporary_worktree_path, process_runner)
                else:
                    companions.stage(repo_path, temporary_worktree_path, process_runner)
        else:
            companions.stage(repo_path, temporary_worktree_path, process_runner)
        if not worktree_prd_path.exists() or remote_prd_text != prd_text:
            worktree_prd_path.parent.mkdir(parents=True, exist_ok=True)
            worktree_prd_path.write_text(prd_text, encoding="utf-8")
            process_runner.run(
                ["git", "--literal-pathspecs", "add", "--", relative_prd_path.as_posix()],
                cwd=temporary_worktree_path,
            )
        staged_paths = process_runner.run(
            ["git", "diff", "--cached", "--name-only", "-z", "--no-renames", "--"],
            cwd=temporary_worktree_path,
        ).stdout
        if staged_paths:
            unexpected = set(staged_paths.rstrip("\0").split("\0")) - {
                relative_prd_path.as_posix(),
                *companions.paths,
            }
            if unexpected:
                raise RuntimeError(f"Unexpected staged publication paths: {sorted(unexpected)}")
            prd_slug = relative_prd_path.stem.split("-prd-", maxsplit=1)[-1]
            # 临时 detached worktree 刚创建，天然没有本地测试标记（如 check-test-flag）；
            # 此处仅提交经白名单校验的 PRD 与 companion 初始快照，交付门禁留待 runner 实现阶段执行。
            process_runner.run(
                [
                    "git",
                    "commit",
                    "--no-verify",
                    "-m",
                    f"docs(prd): publish {prd_slug} for issue #{issue_number}",
                ],
                cwd=temporary_worktree_path,
            )

        published_commit_sha = process_runner.run(
            ["git", "rev-parse", "HEAD"], cwd=temporary_worktree_path
        ).stdout.strip()
        if not re.fullmatch(r"[0-9a-fA-F]{40,64}", published_commit_sha):
            raise RuntimeError("Git returned an invalid PRD publication commit SHA.")
        if not branch_already_exists or published_commit_sha != base_sha:
            process_runner.run(
                ["git", "push", git_remote, f"HEAD:refs/heads/{issue_branch}"],
                cwd=temporary_worktree_path,
            )
        remote_tip = process_runner.run(
            [
                "git",
                "ls-remote",
                "--exit-code",
                "--heads",
                git_remote,
                f"refs/heads/{issue_branch}",
            ],
            cwd=repo_path,
        ).stdout.split()
        if not remote_tip or remote_tip[0] != published_commit_sha:
            raise PrdPublicationConflictError(
                "Task branch changed before publication was confirmed."
            )
        return published_commit_sha
    finally:
        if worktree_added:
            cleanup_result = process_runner.run(
                ["git", "worktree", "remove", "--force", str(temporary_worktree_path)],
                cwd=repo_path,
                check=False,
            )
            if cleanup_result.return_code != 0:
                _logger.warning(
                    "Could not remove temporary PRD worktree %s: %s",
                    temporary_worktree_path,
                    cleanup_result.stderr.strip(),
                )
        process_runner.run(
            ["git", "update-ref", "-d", publication_fetch_ref],
            cwd=repo_path,
            check=False,
        )
        shutil.rmtree(temporary_worktree_path, ignore_errors=True)


def _resolve_github_repo_slug(
    repo_path: Path,
    git_remote: str,
    process_runner: IProcessRunner,
) -> str:
    """从指定 Git remote 读取 owner/repo，并确认其为 GitHub URL。"""
    remote_config = process_runner.run(
        ["git", "config", "--get", f"remote.{git_remote}.url"],
        cwd=repo_path,
        check=False,
    )
    if remote_config.return_code != 0:
        raise ValueError(f"Git remote '{git_remote}' is not configured.")
    github_repo_slug = parse_github_slug_from_url(remote_config.stdout.strip())
    if not github_repo_slug:
        raise ValueError(
            f"Git remote '{git_remote}' must identify a GitHub owner/repository "
            "to publish a pinned PRD link."
        )
    return github_repo_slug


def validate_issue_branch_publication_target(
    *,
    repo_path: Path,
    git_remote: str,
    git_base_branch: str,
    process_runner: IProcessRunner,
) -> None:
    """在创建 Issue 前确认 GitHub remote 和远端基础分支可用。"""
    _resolve_github_repo_slug(repo_path, git_remote, process_runner)
    base_branch_probe = process_runner.run(
        [
            "git",
            "ls-remote",
            "--exit-code",
            "--heads",
            git_remote,
            f"refs/heads/{git_base_branch}",
        ],
        cwd=repo_path,
        check=False,
    )
    if base_branch_probe.return_code != 0 or not base_branch_probe.stdout.strip():
        raise RuntimeError(
            f"Could not resolve remote base branch '{git_remote}/{git_base_branch}': "
            f"{base_branch_probe.stderr.strip()}"
        )


def _parse_issue_url(issue_url: str) -> tuple[str, int]:
    """解析 GitHub Issue URL 中的 owner/repo 与编号。"""
    issue_url_match = _ISSUE_URL_RE.fullmatch(issue_url.strip())
    if issue_url_match is None:
        raise ValueError(f"Not a GitHub Issue URL: {issue_url}")
    return f"{issue_url_match.group(1)}/{issue_url_match.group(2)}", int(issue_url_match.group(3))


def _normalize_prd_anchor(prd_anchor: str) -> str:
    """拒绝绝对或越界的 Issue PRD 锚点并返回 POSIX 相对路径。"""
    parsed_anchor = PurePosixPath(prd_anchor)
    if parsed_anchor.is_absolute() or any(
        path_part in {"", ".", ".."} for path_part in parsed_anchor.parts
    ):
        return ""
    return parsed_anchor.as_posix()


def _validate_or_restore_issue_link(
    *,
    prd_text: str,
    absolute_prd_path: Path,
    issue: IssueSummary,
    expected_repo_slug: str,
) -> None:
    """校验本地 Issue 回链；缺失时以 GitHub 的规范 URL 补回。"""
    issue_lines = [
        issue_line.strip()
        for issue_line in prd_text.splitlines()
        if ISSUE_LINK_LINE_RE.match(issue_line)
    ]
    if not issue_lines:
        write_issue_link(
            prd_text=prd_text,
            absolute_prd_path=absolute_prd_path,
            issue_url=issue.url,
            force=False,
        )
        return
    for issue_line in issue_lines:
        issue_url = issue_line.partition(":")[2].strip()
        issue_repo_slug, issue_url_number = _parse_issue_url(issue_url)
        if (
            issue_repo_slug.lower() != expected_repo_slug.lower()
            or issue_url_number != issue.number
        ):
            raise ValueError(
                f"PRD already links to a different Issue: {issue_url}; refusing to replace it."
            )


def _replace_publication_marker(
    issue_body: str,
    publication_metadata: PrdPublicationMetadata,
) -> str:
    """以单一规范 marker 替换正文中的旧 PRD 发布状态。"""
    body_without_marker = "\n".join(
        body_line
        for body_line in issue_body.splitlines()
        if _PUBLICATION_MARKER_PREFIX not in body_line
    ).rstrip()
    ready_text = "true" if publication_metadata.queue_ready else "false"
    if publication_metadata.state == "published":
        branch_text = publication_metadata.branch or ""
        commit_text = publication_metadata.commit_sha or ""
        marker_text = (
            "<!-- kc:prd-publication version=1 state=published "
            f"queue_ready={ready_text} branch={branch_text} commit={commit_text} -->"
        )
    else:
        marker_text = (
            f"<!-- kc:prd-publication version=1 state=pending queue_ready={ready_text} -->"
        )
    if body_without_marker:
        return f"{body_without_marker}\n\n{marker_text}\n"
    return f"{marker_text}\n"


__all__ = [
    "IssuePrdPublicationRequest",
    "IssuePrdPublicationResult",
    "PrdPublicationConflictError",
    "ensure_issue_prd_path_anchor",
    "parse_prd_publication_metadata",
    "pending_prd_publication_marker",
    "publish_prd_for_created_issue",
    "published_issue_prd_branch",
    "read_published_issue_prd_text",
    "recover_issue_prd_publication",
    "validate_issue_branch_publication_target",
    "validate_issue_prd_path",
]
