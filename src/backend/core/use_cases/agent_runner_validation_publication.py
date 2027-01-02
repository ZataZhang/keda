"""Realistic Validation 证据上传与 PR 评论发布。"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypedDict, Unpack

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, PullRequestContext
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.agent_runner_git_recovery import (
    GitRefMutationRequest,
    mutate_git_ref_with_recovery,
)
from backend.core.use_cases.agent_runner_evidence_media import PAGE_FILENAMES
from backend.core.shared.models.pull_request_url import (
    build_evidence_blob_url,
    parse_pull_request_number,
)
from backend.core.use_cases.agent_runner_evidence_format import IMAGE_EVIDENCE_SUFFIXES
from backend.core.use_cases.agent_runner_structured_evidence import (
    EvidenceUpload,
    has_structured_evidence_marker,
    validate_evidence_manifest,
)
from backend.core.use_cases.agent_runner_structured_evidence_rendering import (
    render_structured_evidence_comment,
)
from backend.core.use_cases.agent_runner_validation_identity import (
    EvidenceMarker,
    EvidenceMarkerV2,
    PrChangeFingerprintRequest,
    compute_pr_change_fingerprint,
    format_validation_evidence_marker,
)
from backend.core.use_cases.agent_runner_video_evidence import VIDEO_EVIDENCE_SUFFIXES
from backend.core.use_cases.worktree_dependency_context import sanitize_detail_text

_logger = logging.getLogger(__name__)
_EVIDENCE_MARKER_PATTERN = re.compile(
    r"<!--\s*kc:validation-evidence\s+"
    r"version=(?P<version>\d+)\s+"
    r"head=(?P<head>[a-f0-9]+)\s+"
    r"(?:base=(?P<base>[a-f0-9]+)\s+patch=(?P<patch>[a-f0-9]+)\s+)?"
    r"branch=(?P<branch>[^\s>]+)\s+"
    r"count=(?P<count>\d+)"
    r"\s*-->"
)
_INLINE_TEXT_SUFFIXES = {".txt", ".log", ".md", ".out"}
_MAX_INLINE_EVIDENCE_CHARS = 3000


def evidence_branch_name(issue_number: int, config: AppConfig) -> str:
    """Return the orphan evidence branch name for an Issue."""
    return f"{config.validation.branch_prefix}issue-{issue_number}"


def _write_evidence_tree(
    *,
    blob_shas_by_path: dict[str, str],
    worktree_path: Path,
    process_runner: IProcessRunner,
) -> str:
    """Build a (possibly nested) git tree bottom-up and return its SHA.

    ``git mktree`` 只接受单层条目,子目录必须先成树再由父层以
    ``040000 tree <sha>`` 引用。走自底向上递归而非 ``GIT_INDEX_FILE`` 临时索引,
    是因为 :class:`IProcessRunner` 的 ``run`` 没有 ``env`` 参数,临时索引方案需要
    改动跨层接口。

    Args:
        blob_shas_by_path: 相对当前层的 POSIX 路径 → 已写入的 blob SHA。
        worktree_path: git 命令的工作目录。
        process_runner: 进程执行器。

    Returns:
        当前层的 tree SHA。
    """
    direct_blob_shas: dict[str, str] = {}
    subdir_blob_shas: dict[str, dict[str, str]] = {}
    for relative_path, blob_sha in blob_shas_by_path.items():
        directory_name, separator, remainder = relative_path.partition("/")
        if not separator:
            direct_blob_shas[relative_path] = blob_sha
            continue
        subdir_blob_shas.setdefault(directory_name, {})[remainder] = blob_sha

    mktree_entries = [
        f"100644 blob {blob_sha}\t{file_name}"
        for file_name, blob_sha in sorted(direct_blob_shas.items())
    ]
    for directory_name, nested_blob_shas in sorted(subdir_blob_shas.items()):
        subtree_sha = _write_evidence_tree(
            blob_shas_by_path=nested_blob_shas,
            worktree_path=worktree_path,
            process_runner=process_runner,
        )
        mktree_entries.append(f"040000 tree {subtree_sha}\t{directory_name}")

    # 用 NUL 分隔条目：进程执行器以文本模式写 stdin，Windows 会把 "\n" 换成 "\r\n"，
    # git 会把多出的 "\r" 当作文件名的一部分，证据链接因此全部 404。NUL 不受换行转换影响。
    tree_result = process_runner.run(
        ["git", "mktree", "-z"],
        cwd=worktree_path,
        input_text="".join(f"{entry}\0" for entry in mktree_entries),
    )
    return tree_result.stdout.strip()


def upload_evidence_branch(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    github_client: IGitHubClient | None = None,
) -> EvidenceUpload | None:
    """Push evidence files to the orphan evidence branch.

    使用 plumbing 命令构造树与无父提交，不触碰 worktree 的 HEAD / index：

    1. ``git hash-object -w`` 逐个写入 blob
    2. 自底向上 ``git mktree`` 构造(可含子目录的)树对象
    3. ``git commit-tree``（无 ``-p``）生成 orphan 提交
    4. ``git push --force`` 更新 ``refs/heads/<prefix>issue-<N>``

    收集文件用 :func:`validation.list_evidence_upload_files` 而非单层的
    ``list_evidence_files``:证据分支要连 ``{evidence_dir}/scripts/`` 下的 oracle
    源码一起带走,审阅者才能看到产出这份证据的断言是怎么写的。

    Returns:
        EvidenceUpload；证据目录为空时返回 ``None``。
    """
    from backend.core.use_cases.agent_runner_validation import (
        list_evidence_upload_files,
        resolve_issue_evidence_dir,
    )

    evidence_relative_paths = list_evidence_upload_files(
        worktree_path, config, issue, process_runner=process_runner
    )
    if not evidence_relative_paths:
        return None

    evidence_dir = resolve_issue_evidence_dir(worktree_path, config, issue)
    blob_shas_by_path: dict[str, str] = {}
    for relative_path in evidence_relative_paths:
        blob_result = process_runner.run(
            ["git", "hash-object", "-w", "--", str(evidence_dir / relative_path)],
            cwd=worktree_path,
        )
        blob_shas_by_path[relative_path] = blob_result.stdout.strip()
    uploaded_names = list(evidence_relative_paths)

    tree_sha = _write_evidence_tree(
        blob_shas_by_path=blob_shas_by_path,
        worktree_path=worktree_path,
        process_runner=process_runner,
    )
    commit_result = process_runner.run(
        [
            "git",
            "commit-tree",
            tree_sha,
            "-m",
            f"Realistic Validation evidence for issue #{issue.number}",
        ],
        cwd=worktree_path,
    )
    commit_sha = commit_result.stdout.strip()
    branch = evidence_branch_name(issue.number, config)
    if github_client is None:
        process_runner.run(
            [
                "git",
                "push",
                "--force",
                config.git.remote,
                f"{commit_sha}:refs/heads/{branch}",
            ],
            cwd=worktree_path,
        )
    else:
        mutate_git_ref_with_recovery(
            GitRefMutationRequest(
                issue=issue,
                worktree_path=worktree_path,
                process_runner=process_runner,
                github_client=github_client,
                remote_name=config.git.remote,
                target_ref=f"refs/heads/{branch}",
                desired_sha=commit_sha,
                force_with_lease=True,
            )
        )
    return EvidenceUpload(
        branch=branch,
        commit_sha=commit_sha,
        file_names=tuple(uploaded_names),
    )


def _review_page_upload_problem(evidence_dir: Path, uploaded_paths: list[str]) -> str | None:
    """检查 evidence.json 声明或约定人审页是否会随本次证据上传。"""
    uploaded_path_set = set(uploaded_paths)
    manifest_path = evidence_dir / "evidence.json"
    declared_review_page: str | None = None
    if "evidence.json" in uploaded_path_set and not manifest_path.is_symlink():
        try:
            manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            manifest_payload = None
        if isinstance(manifest_payload, dict):
            review_page = manifest_payload.get("review_page")
            if isinstance(review_page, str) and review_page:
                declared_review_page = review_page
                if Path(review_page).name == review_page and review_page in uploaded_path_set:
                    return None

    if any(page_name in uploaded_path_set for page_name in PAGE_FILENAMES):
        return None
    if declared_review_page is not None:
        return "evidence.json declares a review_page that is not included in the uploaded files."
    return "No declared or conventional human review Markdown page is included in the upload."


def parse_pr_number(pr_url: str) -> int | None:
    """从 GitHub 或 Gitea Pull Request URL 取编号。"""
    return parse_pull_request_number(pr_url)


def publish_validation_evidence_artifacts(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    github_client: IGitHubClient | None = None,
) -> EvidenceUpload | None:
    """提前发布验证证据分支，供 Draft PR 阶段的人预览。

    Args:
        issue: 当前 Issue。
        worktree_path: 执行该 Issue 的 worktree。
        config: 当前 Agent Runner 配置。
        process_runner: 运行 Git plumbing 命令的进程适配器。

    Returns:
        EvidenceUpload: 任务有验证证据或人审材料且上传成功时返回证据分支信息。
    """
    from backend.core.use_cases.agent_runner_validation import (
        list_evidence_upload_files,
        resolve_issue_evidence_dir,
        validation_required,
    )

    evidence_dir = resolve_issue_evidence_dir(worktree_path, config, issue)
    uploaded_paths = list_evidence_upload_files(
        worktree_path, config, issue, process_runner=process_runner
    )
    requires_validation = validation_required(issue.body, config)
    page_problem = _review_page_upload_problem(evidence_dir, uploaded_paths)
    if page_problem is not None:
        _logger.warning("Issue #%d review page diagnostic: %s", issue.number, page_problem)
    if not uploaded_paths and not requires_validation:
        _logger.warning("Issue #%d has no review page or evidence files to publish.", issue.number)
        return None

    upload = upload_evidence_branch(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
        github_client=github_client,
    )
    if upload is None:
        _logger.warning(
            "Issue #%d could not publish its review or validation evidence files.",
            issue.number,
        )
    return upload


def _truncate_inline_evidence(file_text: str) -> str:
    """Limit inline-quoted evidence text in PR comments."""
    if len(file_text) <= _MAX_INLINE_EVIDENCE_CHARS:
        return file_text
    return (
        file_text[:_MAX_INLINE_EVIDENCE_CHARS]
        + "\n[evidence truncated; open the file on the evidence branch]"
    )


def build_evidence_comment(
    *,
    upload: EvidenceUpload,
    worktree_path: Path,
    config: AppConfig,
    pr_url: str,
    head_sha: str,
    issue_body: str = "",
    evidence_dir: Path | None = None,
    base_sha: str | None = None,
    patch_id: str | None = None,
    repair_files: frozenset[str] | None = None,
) -> str:
    """Build the PR evidence comment with embedded images and quoted text.

    当 ``issue_body`` 带 ``kc:structured-evidence`` marker 时，按 checklist item
    分组渲染结构化证据块（命令、摘要、解释、风险、SHA-256）；否则按文件名平铺，
    保持与旧 Issue 的兼容。

    Args:
        evidence_dir: 已解析的证据目录（按任务子目录）；为 ``None`` 时使用
            配置根目录，保持旧调用方行为。
        base_sha: 可选的 PR base 快照；与 ``patch_id`` 同时提供时写入 v2 marker。
        repair_files: 仅展示本轮修复产生的材料。缺省时展示完整证据。
        patch_id: 可选的 PR 改动稳定指纹；与 ``base_sha`` 同时提供时写入 v2 marker。
    """
    from backend.core.use_cases.agent_runner_validation import evidence_dir_path

    if repair_files is not None:
        refreshed = tuple(name for name in upload.file_names if name in repair_files)
        if not refreshed:
            raise RuntimeError("No refreshed evidence found in the upload.")
        # 完整上传保留重放依赖。只对展示用的副本筛选本轮材料。
        upload = replace(upload, file_names=refreshed)

    if has_structured_evidence_marker(issue_body):
        from backend.core.use_cases.agent_runner_validation import (
            extract_realistic_validation_items,
        )

        checklist_items = extract_realistic_validation_items(issue_body)
        report = validate_evidence_manifest(
            issue_body=issue_body,
            checklist_items=checklist_items,
            worktree_path=worktree_path,
            config=config,
            evidence_dir=evidence_dir,
        )
        if repair_files is not None:
            fresh_names = frozenset(upload.file_names)
            fresh_items = []
            for entry in report.items:
                files = tuple(file for file in entry.files if file.file_name in fresh_names)
                if files:
                    fresh_items.append(replace(entry, files=files))
            demo = report.primary_demo
            if demo and demo.file not in fresh_names:
                demo = None
            if not fresh_items and demo is None:
                raise RuntimeError("No refreshed evidence matches the validation manifest.")
            report = replace(report, items=tuple(fresh_items), primary_demo=demo)
        return render_structured_evidence_comment(
            report=report,
            upload=upload,
            worktree_path=worktree_path,
            config=config,
            pr_url=pr_url,
            head_sha=head_sha,
            evidence_dir=evidence_dir,
            base_sha=base_sha,
            patch_id=patch_id,
        ) + _visual_comparison(upload, evidence_dir, pr_url, head_sha)

    marker_fields = {
        "head_sha": head_sha,
        "branch": upload.branch,
        "count": len(upload.file_names),
    }
    evidence_marker = (
        EvidenceMarkerV2(**marker_fields, base_sha=base_sha, patch_id=patch_id)
        if base_sha is not None and patch_id is not None
        else EvidenceMarker(**marker_fields)
    )
    marker = format_validation_evidence_marker(evidence_marker)
    has_stable_identity = base_sha is not None and patch_id is not None
    change_identity_lines = (
        [f"- PR contribution patch-id: `{patch_id}`"] if has_stable_identity else []
    )
    comment_lines = [
        marker,
        "",
        "## Realistic Validation Evidence",
        "",
        f"- Evidence branch: `{upload.branch}` (orphan; never merged; "
        "auto-deleted after the issue closes)",
        f"- Code head at capture time: `{head_sha}`",
        *change_identity_lines,
        "",
        "Review the evidence below, then tick the Realistic Validation "
        "checklist in the PR description to sign off.",
    ]
    resolved_evidence_dir = (
        evidence_dir if evidence_dir is not None else evidence_dir_path(worktree_path, config)
    )
    comment_lines.extend(_render_video_evidence_summary(upload.file_names, resolved_evidence_dir))
    for file_name in upload.file_names:
        file_suffix = Path(file_name).suffix.lower()
        file_blob_url = build_evidence_blob_url(pr_url, upload.branch, file_name)
        comment_lines.extend(["", f"### {file_name}"])
        if file_blob_url and file_suffix in IMAGE_EVIDENCE_SUFFIXES:
            comment_lines.append(f"![{file_name}]({file_blob_url}?raw=true)")
            comment_lines.append(f"[Open image]({file_blob_url})")
            continue
        if file_suffix in _INLINE_TEXT_SUFFIXES:
            evidence_file_path = resolved_evidence_dir / file_name
            try:
                file_text = evidence_file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                file_text = "[unreadable evidence file]"
            comment_lines.append("```text")
            comment_lines.append(_truncate_inline_evidence(file_text.rstrip()))
            comment_lines.append("```")
        if file_blob_url:
            comment_lines.append(f"[Open file]({file_blob_url})")
    return "\n".join(comment_lines) + _visual_comparison(
        upload, resolved_evidence_dir, pr_url, head_sha
    )


def _visual_comparison(
    upload: EvidenceUpload, directory: Path | None, pr_url: str, head: str
) -> str:
    """同一证据评论中仅引用本次上传的图片，私有证据不展开。"""
    name = "visual-review.json"
    if directory is None or name not in upload.file_names or (directory / name).is_symlink():
        return ""
    try:
        report = json.loads((directory / name).read_text(encoding="utf-8"))
        if report["candidate_sha"] != head or report["verdict"] not in (
            "PASS",
            "NON-BLOCKING",
            "BLOCKER",
            "SECURITY",
            "INCONCLUSIVE",
            "REVIEW_INCIDENT",
        ):
            return ""
        rows = ["", "", "### Visual review · " + report["verdict"]]
        if report.get("images_public") is not True:
            return "\n".join([*rows, "图像仅在本机保留，详见 visual-review.json。"])
        rows.extend(["", "| 状态 | 基线 | 实际 | 还原度 | 质量 |", "|---|---|---|---|---|"])
        for state in report["states"]:
            key = state["key"]["state"]
            if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_-]+", key) or not re.fullmatch(
                "[a-f0-9]{64}", state["pair"]
            ):
                return ""
            cells = [key]
            for role in ("reference", "actual"):
                filename = f"visual-{state['pair']}-{role}.png"
                url = build_evidence_blob_url(pr_url, upload.branch, filename)
                cells.append(
                    f"![{role}]({url}?raw=true)" if url and filename in upload.file_names else "—"
                )
            for dimension in ("fidelity", "quality"):
                value = state[dimension] or "N/A"
                if not re.fullmatch("[A-Z/-]+", value):
                    return ""
                cells.append(value)
            rows.append("| " + " | ".join(cells) + " |")
        return "\n".join(rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def _render_video_evidence_summary(
    file_names: tuple[str, ...] | list[str], evidence_dir: Path
) -> list[str]:
    """Summarize the recordings in the evidence set; empty when there are none.

    只读文件大小，不依赖 ffmpeg：汇总是告知“已产出录屏”，读不到大小也不影响发布。
    视频不能在评论里内嵌播放，下面各文件小节仍给出打开链接。
    """
    video_names = [
        file_name
        for file_name in file_names
        if Path(file_name).suffix.lower() in VIDEO_EVIDENCE_SUFFIXES
    ]
    if not video_names:
        return []
    summary_lines = ["", f"**Video evidence: {len(video_names)} recording(s)**"]
    for video_name in video_names:
        try:
            size_text = f"{(evidence_dir / video_name).stat().st_size / 1024:.0f} KB"
        except OSError:
            size_text = "size unknown"
        summary_lines.append(f"- `{video_name}` ({size_text})")
    summary_lines.append(
        "Recordings cannot play inline in a PR comment; open each file from its section below."
    )
    return summary_lines


def parse_latest_evidence_marker(
    pr_comments: list[str],
) -> EvidenceMarker | EvidenceMarkerV2 | None:
    """Parse the latest kc:validation-evidence marker from PR comments."""
    for comment_body in reversed(pr_comments):
        marker_match = _EVIDENCE_MARKER_PATTERN.search(comment_body)
        if marker_match:
            marker_fields = {
                "head_sha": marker_match.group("head"),
                "branch": marker_match.group("branch"),
                "count": int(marker_match.group("count")),
            }
            base_sha = marker_match.group("base")
            patch_id = marker_match.group("patch")
            marker_version = marker_match.group("version")
            if marker_version == "2" and base_sha is not None and patch_id is not None:
                return EvidenceMarkerV2(**marker_fields, base_sha=base_sha, patch_id=patch_id)
            if marker_version == "1":
                return EvidenceMarker(**marker_fields)
    return None


@dataclass(frozen=True)
class _EvidenceTarget:
    """同一次推送的发布目标。上传前和评论前使用同一份身份。"""

    number: int
    head_sha: str
    branch: str | None

    def require_match(self, client: IGitHubClient, phase: str) -> PullRequestContext:
        """重新读取开放 PR，拒绝身份未知或不再匹配的目标。"""
        try:
            if self.branch is None:
                current = client.get_pull_request_context_by_number(
                    self.number, require_success=True
                )
            else:
                current = client.get_pull_request_context(self.branch, require_success=True)
        except ClaimLeaseLost:
            raise
        except Exception as context_exc:  # noqa: BLE001 - 无法确认目标时停止发布。
            raise RuntimeError(
                f"Cannot verify PR #{self.number} head before evidence {phase}: {context_exc}"
            ) from context_exc
        if (
            current is None
            or current.number != self.number
            or current.head_sha != self.head_sha
            or (self.branch is not None and current.branch != self.branch)
        ):
            actual_head = current.head_sha if current is not None else "unavailable"
            actual_branch = current.branch if current is not None else "unavailable"
            raise RuntimeError(
                f"Skipping evidence {phase} for PR #{self.number}: expected branch "
                f"{self.branch or 'any'} at head {self.head_sha}, found {actual_branch} at "
                f"{actual_head}."
            )
        return current


def publish_validation_evidence(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_url: str,
    head_sha: str,
    require_matching_head: bool = False,
    expected_branch: str | None = None,
    repair_files: frozenset[str] | None = None,
) -> EvidenceUpload | None:
    """上传完整证据。提供 repair_files 时仅在评论中展示本轮材料。

    Returns:
        EvidenceUpload；有验证证据或人审材料并上传成功时返回证据分支信息。
    """
    from backend.core.use_cases.agent_runner_validation import resolve_issue_evidence_dir

    pr_number = parse_pr_number(pr_url)
    if pr_number is None:
        raise RuntimeError(f"Cannot post validation evidence: unparsable PR URL {pr_url!r}")
    archive_enabled = bool(config.validation.record_only_commands)
    require_matching_head = require_matching_head or archive_enabled
    target = (
        _EvidenceTarget(pr_number, head_sha, expected_branch) if require_matching_head else None
    )
    initial = target.require_match(github_client, "publication") if target else None

    upload = publish_validation_evidence_artifacts(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
        github_client=github_client,
    )
    if upload is None:
        return None
    base_sha: str | None = None
    patch_id: str | None = None
    if target is None:
        try:
            pr_context = github_client.get_pull_request_context_by_number(pr_number)
        except ClaimLeaseLost:
            raise
        except Exception as context_exc:  # noqa: BLE001 - v1 marker remains compatible.
            _logger.warning(
                "Could not read PR #%d context for evidence identity: %s", pr_number, context_exc
            )
            pr_context = None
    else:
        pr_context = target.require_match(github_client, "comment")
        if not initial or not initial.base_sha or initial.base_sha != pr_context.base_sha:
            raise RuntimeError(
                "PR base changed before evidence publication; revalidation required."
            )
    if pr_context is not None and pr_context.head_sha == head_sha:
        fingerprint = compute_pr_change_fingerprint(
            PrChangeFingerprintRequest(
                repo_path=worktree_path,
                remote=config.git.remote,
                base_sha=pr_context.base_sha,
                head_sha=pr_context.head_sha,
                process_runner=process_runner,
            )
        )
        if fingerprint is not None:
            base_sha = pr_context.base_sha
            patch_id = fingerprint
    body = build_evidence_comment(
        upload=upload,
        worktree_path=worktree_path,
        config=config,
        pr_url=pr_url,
        head_sha=head_sha,
        issue_body=issue.body,
        repair_files=repair_files,
        evidence_dir=resolve_issue_evidence_dir(worktree_path, config, issue),
        base_sha=base_sha,
        patch_id=patch_id,
    )
    if archive_enabled and pr_context:
        from backend.core.use_cases.validation_archive import ArchiveComparison

        records = github_client.list_issue_comment_records(
            pr_number, body_contains="kc:validation-evidence", require_success=True
        )
        login = github_client.get_authenticated_login()
        if not login:
            raise RuntimeError("无法确认原始证据发布者。")
        previous = [
            record
            for record in records
            if record.author == login and parse_latest_evidence_marker([record.body])
        ]
        latest = ArchiveComparison.capture(worktree_path, process_runner, issue, github_client)
        if not latest or latest.pr != pr_context:
            raise RuntimeError("证据发布前 PR 状态或检查变化，需要重新验证。")
        body += latest.summary(config)
        if previous:
            if previous[-1].body != body:
                github_client.edit_issue_comment(previous[-1].comment_id, body)
            return upload
    github_client.comment_pr(pr_number, body)
    return upload


class _RepairPublicationOptions(TypedDict, total=False):
    """透传修复特有选项，保留所有入口必填的 head_sha。"""

    require_matching_head: bool
    expected_branch: str | None
    repair_files: frozenset[str] | None


def publish_validation_evidence_best_effort(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_url: str,
    head_sha: str,
    **repair_options: Unpack[_RepairPublicationOptions],
) -> EvidenceUpload | None:
    """尽力发布证据评论。普通发布失败仅记录日志，认领失效必须向上传播。

    证据评论是审计信息的镶边，真正的门禁是 PR body 里的 checklist 与
    verifier/checks 标签——评论本身发不出去（例如 GitHub 边缘偶发的瞬时
    4xx/5xx）不该让调用方把已经成功的 push/PR/label 状态回滚成失败。首次
    发布、rework 证据刷新、手动 recover 三个调用点都需要这个语义，因此收敛
    成一个共享实现，而不是各自复制一份 try/except。

    Returns:
        EvidenceUpload；失败、不要求验证或无证据文件时返回 ``None``。
    """
    try:
        return publish_validation_evidence(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            pr_url=pr_url,
            head_sha=head_sha,
            **repair_options,
        )
    except ClaimLeaseLost:
        raise
    except Exception as exc:  # noqa: BLE001 - best-effort by design, see docstring.
        _logger.warning(
            "Failed to publish validation evidence for Issue #%d (non-fatal): %s",
            issue.number,
            sanitize_detail_text(str(exc)),
        )
        return None
