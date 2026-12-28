"""Issue-side operations for the GitHub CLI client.

Module-level helper functions that drive ``gh issue ...`` and
``gh api repos/.../issues/comments/...`` invocations. They take a
client-like first argument (``_ClientProtocol``) so the main
:class:`backend.infrastructure.github_client.GitHubCliClient` can keep its
method-level public surface while delegating the actual ``gh`` command
construction here.

Backward compatibility: ``GitHubCliClient.list_ready_issues`` etc. continue
to exist on the class as thin pass-throughs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Protocol, Sequence
from urllib.parse import quote

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
    GitHubApiUnavailableError,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_labels import KEDACODE_PRESENCE_LABEL
from backend.core.shared.models.agent_runner import IssueCommentRecord
from backend.core.shared.models.runner_recovery_operations import (
    build_operation_intent,
    execute_journaled_write,
)
from backend.infrastructure.github_models import (
    IssueSummary,
    extract_issue_author_and_assignees,
)
from backend.infrastructure.github_helpers import sanitize_github_body
from backend.infrastructure.github_operation_recovery import (
    post_comment_with_recovery,
    send_github_write_command,
)
from backend.infrastructure.process_runner import SubprocessRunner

_logger = logging.getLogger(__name__)
_DIRECT_PR_ROUND_MARKER_PATTERN = re.compile(r"<!-- kc:direct-pr-round (\{.*?\}) -->")


def _can_retry_direct_pr_handoff_edit(current_body: str, target_body: str) -> bool:
    """只允许同一未完成直发轮次的完成标记在 fresh read 后收敛。"""
    current_match = _DIRECT_PR_ROUND_MARKER_PATTERN.search(current_body)
    target_match = _DIRECT_PR_ROUND_MARKER_PATTERN.search(target_body)
    if current_match is None or target_match is None:
        return False
    try:
        current = json.loads(current_match.group(1))
        target = json.loads(target_match.group(1))
    except json.JSONDecodeError:
        return False
    identity_fields = (
        "repo",
        "issue",
        "round",
        "branch",
        "head",
        "pr_url",
        "prior_pr_absent",
        "stage",
        "label",
    )
    return (
        target.get("stage") == "DIRECT"
        and target.get("handoff_complete") is True
        and target.get("abandoned") is False
        and bool(target.get("pr_url"))
        and bool(target.get("head"))
        and current.get("handoff_complete") is False
        and current.get("abandoned") is False
        and all(current.get(field) == target.get(field) for field in identity_fields)
    )


class _ClientProtocol(Protocol):
    """Duck-typed interface expected by the issue-side helpers.

    Implemented by :class:`GitHubCliClient`; the helpers only touch the
    methods needed to drive ``gh`` invocations.
    """

    repo_path: Path
    recovery_store: IRunnerRecoveryStore | None

    def _run_with_retry(
        self, command: Sequence[str], *, cwd: Path, check: bool = True, attempts: int = ...
    ) -> object: ...

    def _write_body_file(self, temp_dir: str, filename: str, body: str) -> Path: ...

    def _get_owner_repo(self) -> str: ...

    def _list_issue_label_names(self, issue_number: int) -> set[str]: ...


def _build_issue_summary(raw_issue: dict[str, object]) -> IssueSummary:
    """将 GitHub REST Issue 响应映射为 :class:`IssueSummary`。"""
    author_login, assignee_logins = extract_issue_author_and_assignees(raw_issue)
    return IssueSummary(
        number=int(raw_issue["number"]),
        title=str(raw_issue.get("title", "")),
        url=str(raw_issue.get("html_url", raw_issue.get("url", ""))),
        body=str(raw_issue.get("body", "") or ""),
        labels=tuple(
            str(raw_label.get("name", ""))
            for raw_label in raw_issue.get("labels", [])
            if raw_label.get("name")
        ),
        label_colors={
            raw_label["name"]: raw_label["color"]
            for raw_label in raw_issue.get("labels", [])
            if raw_label.get("name") and raw_label.get("color")
        },
        state=str(raw_issue.get("state", "OPEN") or "OPEN"),
        author=author_login,
        assignees=assignee_logins,
    )


def list_ready_issues(client: _ClientProtocol, ready_label: str, limit: int) -> list[IssueSummary]:
    """List open Issues with the ready label."""
    return list_issues_by_label(client, ready_label, limit, state="open")


def list_rework_prd_issues(
    client: _ClientProtocol, rework_prd_label: str, limit: int
) -> list[IssueSummary]:
    """List open Issues with the rework-prd label."""
    return list_issues_by_label(client, rework_prd_label, limit, state="open")


def list_review_candidate_issues(
    client: _ClientProtocol, labels: Sequence[str], limit: int
) -> list[IssueSummary]:
    """List open Issues with any of the given labels."""
    seen_numbers: set[int] = set()
    candidates: list[IssueSummary] = []
    for label in labels:
        for issue in list_issues_by_label(client, label, limit, state="open"):
            if issue.number in seen_numbers:
                continue
            seen_numbers.add(issue.number)
            candidates.append(issue)
    return candidates


def list_issues_by_label(
    client: _ClientProtocol, label: str | None, limit: int, state: str = "all"
) -> list[IssueSummary]:
    """通过 REST 按标签读取指定状态的 Issue。

    ``label`` 为 ``None`` 时省略标签参数，返回所有标签状态的 Issue。REST 请求可避免
    daemon 高频轮询消耗 ``gh issue list`` 使用的 GraphQL 搜索配额。
    """
    if limit < 1:
        return []

    page_size = min(limit, 100)
    command: list[str] = ["gh", "api", "-X", "GET"]
    if limit > 100:
        command.extend(["--paginate", "--slurp"])
    command.append(f"repos/{client._get_owner_repo()}/issues")
    command.extend(["-f", f"state={state}", "-F", f"per_page={page_size}"])
    if label is not None:
        command.extend(["-f", f"labels={label}"])
    result = client._run_with_retry(command, cwd=client.repo_path)
    raw_issues = json.loads(result.stdout or "[]")
    if limit > 100:
        raw_issues = [raw_issue for page in raw_issues for raw_issue in page]
    return [
        _build_issue_summary(raw_issue)
        for raw_issue in raw_issues[:limit]
        if "pull_request" not in raw_issue
    ]


def list_repository_items(client: _ClientProtocol, *, state: str = "open") -> list[IssueSummary]:
    """完整列出仓库 Issue 与 PR，保留每个条目的正文和状态。"""
    if state not in {"open", "closed", "all"}:
        raise ValueError("state must be 'open', 'closed', or 'all'.")
    command = [
        "gh",
        "api",
        "-X",
        "GET",
        "--paginate",
        "--slurp",
        f"repos/{client._get_owner_repo()}/issues",
        "-f",
        f"state={state}",
        "-F",
        "per_page=100",
    ]
    try:
        result = client._run_with_retry(command, cwd=client.repo_path)
        raw_pages = json.loads(result.stdout or "[]")
    except (GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - migration must fail closed on incomplete reads.
        raise RuntimeError(f"Cannot list repository Issues and PRs: {exc}") from exc
    if not isinstance(raw_pages, list) or any(not isinstance(page, list) for page in raw_pages):
        raise RuntimeError("Repository Issue query returned an incomplete paginated response.")
    raw_items = [raw_item for raw_page in raw_pages for raw_item in raw_page]
    if any(not isinstance(raw_item, dict) or "number" not in raw_item for raw_item in raw_items):
        raise RuntimeError("Repository Issue query returned malformed item metadata.")
    return [_build_issue_summary(raw_item) for raw_item in raw_items]


def get_issue(client: _ClientProtocol, issue_number: int) -> IssueSummary:
    """读取指定编号的 Issue 摘要。"""
    try:
        result = client._run_with_retry(
            [
                "gh",
                "api",
                "-X",
                "GET",
                f"repos/{client._get_owner_repo()}/issues/{issue_number}",
            ],
            cwd=client.repo_path,
        )
        if result.return_code != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout)
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - add Issue context to adapter failures.
        raise RuntimeError(f"Failed to fetch Issue #{issue_number}: {exc}") from exc
    raw_issue = json.loads(result.stdout or "{}")
    return _build_issue_summary(raw_issue)


def edit_issue_labels(
    client: _ClientProtocol,
    issue_number: int,
    *,
    add: Sequence[str] = (),
    remove: Sequence[str] = (),
) -> None:
    """添加或移除 Issue 标签。

    REST 更新因仓库缺少待添加标签而失败时，先用 ``gh label create --force`` 创建标签，
    再重试更新。这样新仓库即使尚未配置 runner 只在特定路径添加的工作流标签
    （例如 ``validation/verifier-passed``），也能完成状态更新。
    """
    current_labels = client._list_issue_label_names(issue_number)
    labels_to_add = [label for label in add if label not in current_labels]
    requested_add_labels = set(add)
    labels_to_remove = [
        label for label in remove if label in current_labels and label not in requested_add_labels
    ]
    if not labels_to_add and not labels_to_remove:
        return

    owner_repo = client._get_owner_repo()
    labels_endpoint = f"repos/{owner_repo}/issues/{issue_number}/labels"
    recovery_store = getattr(client, "recovery_store", None)
    if labels_to_add:
        command = ["gh", "api", "-X", "POST", labels_endpoint]
        for label in labels_to_add:
            command.extend(["-f", f"labels[]={label}"])

        send_label_addition = partial(send_github_write_command, client, command)

        def reconcile_label_addition() -> str | None:
            current_label_names = client._list_issue_label_names(issue_number)
            return (
                f"issue:{issue_number}"
                if set(labels_to_add).issubset(current_label_names)
                else None
            )

        try:
            if recovery_store is None:
                send_label_addition()
            else:
                execute_journaled_write(
                    recovery_store=recovery_store,
                    intent=build_operation_intent(
                        repository_id=owner_repo,
                        issue_number=issue_number,
                        operation_kind="issue_labels_add",
                        target=f"{labels_endpoint}:add",
                        payload_text="\n".join(sorted(labels_to_add)),
                    ),
                    send=send_label_addition,
                    reconcile=reconcile_label_addition,
                    safe_to_retry_after_confirmed_absence=True,
                    reverify_confirmed=True,
                )
        except subprocess.CalledProcessError as exc:
            if not _is_missing_label_error(exc):
                raise
            _logger.info(
                "GitHub REST label update reported missing label(s) on #%d; "
                "creating %s and retrying.",
                issue_number,
                ", ".join(labels_to_add),
            )
            for label in labels_to_add:
                create_label_command = _build_ensure_label_command(label)
                client._run_with_retry(
                    create_label_command,
                    cwd=client.repo_path,
                    **({"attempts": 1} if recovery_store is not None else {}),
                )
            send_label_addition()
    for label in labels_to_remove:
        encoded_label = quote(label, safe="")
        delete_endpoint = f"{labels_endpoint}/{encoded_label}"
        delete_command = ["gh", "api", "-X", "DELETE", delete_endpoint]

        send_label_removal = partial(
            send_github_write_command,
            client,
            delete_command,
            accept_failure=_is_missing_label_text,
        )

        def reconcile_label_removal(_label: str = label) -> str | None:
            current_label_names = client._list_issue_label_names(issue_number)
            return f"issue:{issue_number}" if _label not in current_label_names else None

        if recovery_store is None:
            send_label_removal()
        else:
            execute_journaled_write(
                recovery_store=recovery_store,
                intent=build_operation_intent(
                    repository_id=owner_repo,
                    issue_number=issue_number,
                    operation_kind="issue_label_remove",
                    target=delete_endpoint,
                    payload_text=label,
                ),
                send=send_label_removal,
                reconcile=reconcile_label_removal,
                safe_to_retry_after_confirmed_absence=True,
                reverify_confirmed=True,
            )


def _is_missing_label_text(diagnostic_text: str) -> bool:
    """判断 GitHub 标签操作错误文本是否属于“标签已不存在”类 404。"""
    lowered = diagnostic_text.lower()
    return (
        "not found" in lowered
        or "label does not exist" in lowered
        or "could not resolve to a repositorylabel" in lowered.replace(" ", "")
    )


def _is_missing_label_error(exc: subprocess.CalledProcessError) -> bool:
    """Return True when a failed GitHub label command reports a missing label.

    GitHub surfaces the missing-label case in three shapes depending on the
    CLI/REST path:

    - ``'validation/verifier-passed' not found``
    - ``Could not resolve to a RepositoryLabel with the name '...'``
    - ``gh: Label does not exist (HTTP 404)``

    Other failures (network, auth, permission) bubble up unchanged.
    """
    return _is_missing_label_text((exc.stderr or "") + "\n" + (exc.output or ""))


def _build_ensure_label_command(label: str) -> list[str]:
    """Build the ``gh label create --force`` argv that idempotently creates a label."""
    return [
        "gh",
        "label",
        "create",
        label,
        "--force",
    ]


def list_issue_label_names(client: _ClientProtocol, issue_number: int) -> set[str]:
    """读取 Issue 当前标签名集合。"""
    result = client._run_with_retry(
        [
            "gh",
            "api",
            "-X",
            "GET",
            f"repos/{client._get_owner_repo()}/issues/{issue_number}",
        ],
        cwd=client.repo_path,
    )
    raw_issue = json.loads(result.stdout or "{}")
    return {
        str(raw_label.get("name", ""))
        for raw_label in raw_issue.get("labels", [])
        if raw_label.get("name")
    }


def comment_issue(client: _ClientProtocol, issue_number: int, body: str) -> None:
    """向 Issue 发布带稳定身份的 Markdown 评论。"""
    owner_repo = client._get_owner_repo()
    safe_body = sanitize_github_body(body)
    post_comment_with_recovery(
        client=client,
        repository_id=owner_repo,
        issue_number=issue_number,
        operation_kind="issue_comment",
        target=f"repos/{owner_repo}/issues/{issue_number}/comments",
        body=safe_body,
        command_for_body_file=lambda comment_path: [
            "gh",
            "api",
            "-X",
            "POST",
            f"repos/{owner_repo}/issues/{issue_number}/comments",
            "-F",
            f"body=@{comment_path}",
        ],
        comment_entries_for_marker=lambda marker: list_issue_comment_entries(
            client,
            issue_number,
            trusted_only=True,
            body_contains=marker,
            require_success=True,
        ),
    )


def edit_issue_body(client: _ClientProtocol, issue_number: int, body: str) -> None:
    """替换 Issue 正文。"""
    owner_repo = client._get_owner_repo()
    safe_body = sanitize_github_body(body)
    recovery_store = getattr(client, "recovery_store", None)
    with tempfile.TemporaryDirectory(prefix="kc-issue-body-") as temp_dir:
        body_path = client._write_body_file(temp_dir, "issue_body.md", safe_body)
        command = [
            "gh",
            "api",
            "-X",
            "PATCH",
            f"repos/{owner_repo}/issues/{issue_number}",
            "-F",
            f"body=@{body_path}",
        ]

        send_body_update = partial(send_github_write_command, client, command)

        def reconcile_body_update() -> str | None:
            current_issue = get_issue(client, issue_number)
            return f"issue:{issue_number}" if current_issue.body == safe_body else None

        if recovery_store is None:
            send_body_update()
        else:
            execute_journaled_write(
                recovery_store=recovery_store,
                intent=build_operation_intent(
                    repository_id=owner_repo,
                    issue_number=issue_number,
                    operation_kind="issue_body_update",
                    target=f"repos/{owner_repo}/issues/{issue_number}:body",
                    payload_text=safe_body,
                ),
                send=send_body_update,
                reconcile=reconcile_body_update,
            )


def create_issue(
    client: _ClientProtocol,
    *,
    title: str,
    body: str,
    labels: Sequence[str],
) -> str:
    """Create a GitHub Issue and return its URL.

    On ``gh issue create`` failure caused by a missing repository label (a
    fresh repository that never ran ``kc labels sync``), the missing labels
    are created with ``gh label create --force`` and the create is retried.
    This mirrors :func:`edit_issue_labels` so both Issue write paths survive
    an unprovisioned label set instead of failing with gh's raw
    ``could not add label: '...' not found`` error. Other failures (network,
    auth, validation) bubble up unchanged.
    """
    safe_body = sanitize_github_body(body)
    recovery_store = getattr(client, "recovery_store", None)
    # 未装配严格账本的轻量客户端（如旧版集成与隔离单测）保留旧调用契约；
    # 正式 runner 客户端总是装配账本，并走下面的稳定身份与对账路径。
    if recovery_store is None:
        with tempfile.TemporaryDirectory(prefix="kc-issue-") as temp_dir:
            body_path = client._write_body_file(temp_dir, "issue.md", safe_body)
            command = [
                "gh",
                "issue",
                "create",
                "--title",
                title,
                "--body-file",
                str(body_path),
            ]
            for label in labels:
                command.extend(["--label", label])
            retry_options = {"attempts": 1} if KEDACODE_PRESENCE_LABEL in labels else {}
            try:
                result = client._run_with_retry(command, cwd=client.repo_path, **retry_options)
            except subprocess.CalledProcessError as exc:
                if not _is_missing_label_error(exc) or not labels:
                    raise
                for label in labels:
                    client._run_with_retry(_build_ensure_label_command(label), cwd=client.repo_path)
                result = client._run_with_retry(command, cwd=client.repo_path, **retry_options)
            output_lines = result.stdout.strip().splitlines()
            if not output_lines:
                raise RuntimeError("gh issue create returned no issue URL.")
            return output_lines[-1]

    owner_repo = client._get_owner_repo()
    intent = build_operation_intent(
        repository_id=owner_repo,
        issue_number=0,
        operation_kind="issue_create",
        target=f"repos/{owner_repo}/issues",
        payload_text=json.dumps(
            [title, safe_body, sorted(labels)], ensure_ascii=False, separators=(",", ":")
        ),
    )
    marker = f"<!-- kc:runner-operation id={intent.operation_key} -->" if recovery_store else ""
    issue_body = f"{safe_body}\n\n{marker}" if marker else safe_body

    with tempfile.TemporaryDirectory(prefix="kc-issue-") as temp_dir:
        body_path = client._write_body_file(temp_dir, "issue.md", issue_body)
        command = [
            "gh",
            "issue",
            "create",
            "--title",
            title,
            "--body-file",
            str(body_path),
        ]
        for label in labels:
            command.extend(["--label", label])
        retry_options = {"attempts": 1}

        def send_issue_creation() -> str | None:
            try:
                command_result = client._run_with_retry(
                    command, cwd=client.repo_path, **retry_options
                )
            except subprocess.CalledProcessError as exc:
                if not _is_missing_label_error(exc) or not labels:
                    raise
                _logger.info(
                    "gh issue create reported missing label(s); creating %s and retrying.",
                    ", ".join(labels),
                )
                for label in labels:
                    client._run_with_retry(
                        _build_ensure_label_command(label),
                        cwd=client.repo_path,
                        **({"attempts": 1} if recovery_store is not None else {}),
                    )
                command_result = client._run_with_retry(
                    command, cwd=client.repo_path, **retry_options
                )
            return command_result.stdout.strip().splitlines()[-1]

        def reconcile_issue_creation() -> str | None:
            if not marker:
                return None
            query_result = client._run_with_retry(
                [
                    "gh",
                    "api",
                    "-X",
                    "GET",
                    "--paginate",
                    "--slurp",
                    f"repos/{owner_repo}/issues?state=all",
                    "-F",
                    "per_page=100",
                ],
                cwd=client.repo_path,
            )
            issue_pages = json.loads(query_result.stdout or "[]")
            if not isinstance(issue_pages, list) or any(
                not isinstance(issue_page, list) for issue_page in issue_pages
            ):
                raise RuntimeError("Issue creation reconciliation returned incomplete pages.")
            for issue_page in issue_pages:
                for issue_payload in issue_page:
                    if not isinstance(issue_payload, dict):
                        raise RuntimeError("Issue creation reconciliation returned malformed data.")
                    if marker in str(issue_payload.get("body", "")):
                        issue_url = issue_payload.get("html_url")
                        if not isinstance(issue_url, str) or not issue_url.startswith("https://"):
                            raise RuntimeError("Matched Issue lacks an authoritative URL.")
                        return issue_url
            return None

        def confirm_issue_creation_absence() -> str | None:
            # 再次完整分页读取，避免把短暂的 Issue 索引延迟误判为未创建。
            time.sleep(1)
            return reconcile_issue_creation()

        if recovery_store is None:
            issue_url = send_issue_creation()
        else:
            issue_url = execute_journaled_write(
                recovery_store=recovery_store,
                intent=intent,
                send=send_issue_creation,
                reconcile=reconcile_issue_creation,
                # Issue 列表暂时没有标记并不能证明创建未提交；保留 unknown，
                # 只有连接失败发生在请求发送前时才由传输分类器自动补发。
                safe_to_retry_after_confirmed_absence=False,
                reconcile_after_absence=confirm_issue_creation_absence,
            )
        if not issue_url:
            raise RuntimeError("GitHub issue create did not return an authoritative URL.")
        return issue_url


def list_issue_comments(
    client: _ClientProtocol, issue_number: int, *, require_success: bool = False
) -> list[str]:
    """复用评论条目查询，返回非空正文并保留默认尽力读取语义。

    Args:
        client: 当前仓库的 GitHub CLI 客户端。
        issue_number: Issue 编号。
        require_success: 要求查询成功且评论列表结构完整。

    Returns:
        非空评论正文；默认模式下查询失败时为列表空值。

    Raises:
        RuntimeError: 严格模式下查询失败或响应结构不完整。
    """
    return [
        body
        for _comment_id, body in list_issue_comment_entries(
            client, issue_number, require_success=require_success
        )
        if body
    ]


def list_issue_comment_entries(
    client: _ClientProtocol,
    issue_number: int,
    *,
    trusted_only: bool = False,
    body_contains: str | None = None,
    require_success: bool = False,
) -> list[tuple[int, str]]:
    """读取评论 ID 与正文，可选仅返回可授权直发检查点的可信作者。

    Args:
        client: 当前仓库的 GitHub CLI 客户端。
        issue_number: Issue 编号。
        trusted_only: 为 True 时要求作者是当前调用者或当前仓库有 triage 及以上权限。
        body_contains: 可选正文子串过滤，在查询作者权限前排除无关评论。
        require_success: 要求评论查询成功且响应结构完整。

    Returns:
        按服务端顺序排列的评论 ID 与正文；默认保留原有尽力读取语义。

    Raises:
        RuntimeError: 严格模式无法读取或确认评论结构，或可信模式无法确认作者权限。
    """
    raw_comments = _list_issue_comment_payloads(
        client,
        issue_number,
        trusted_only=trusted_only,
        body_contains=body_contains,
        require_success=require_success,
    )
    entries: list[tuple[int, str]] = []
    for raw_comment in raw_comments:
        try:
            comment_id = int(raw_comment.get("id", 0))
        except (TypeError, ValueError):
            comment_id = 0
        entries.append((comment_id, str(raw_comment.get("body", "") or "")))
    return entries


def list_issue_comment_records(
    client: _ClientProtocol,
    issue_number: int,
    *,
    trusted_only: bool = False,
    body_contains: str | None = None,
    require_success: bool = False,
) -> list[IssueCommentRecord]:
    """读取评论及服务端更新时间，供租约和状态槽位判定使用。"""
    raw_comments = _list_issue_comment_payloads(
        client,
        issue_number,
        trusted_only=trusted_only,
        body_contains=body_contains,
        require_success=require_success,
    )
    comment_records: list[IssueCommentRecord] = []
    for raw_comment in raw_comments:
        try:
            comment_id = int(raw_comment.get("id", 0))
            updated_at_text = raw_comment.get("updated_at")
            author_metadata = raw_comment.get("user")
            author = author_metadata.get("login") if isinstance(author_metadata, dict) else None
            if not isinstance(updated_at_text, str) or not isinstance(author, str) or not author:
                raise ValueError("comment is missing updated_at or author")
            updated_at = datetime.fromisoformat(updated_at_text.replace("Z", "+00:00"))
            if updated_at.tzinfo is None or comment_id <= 0:
                raise ValueError("comment has an invalid timestamp or identity")
        except (AttributeError, TypeError, ValueError) as exc:
            if require_success or trusted_only:
                raise RuntimeError(
                    f"Issue #{issue_number} comment has invalid timestamp or author metadata."
                ) from exc
            continue
        comment_records.append(
            IssueCommentRecord(
                comment_id=comment_id,
                body=str(raw_comment.get("body", "") or ""),
                updated_at=updated_at.astimezone(timezone.utc),
                author=author,
            )
        )
    return comment_records


_COMMENT_IDENTITY_LOCK = threading.Lock()
_COMMENT_IDENTITY: tuple[tuple[Path, int, int], float, str] | None = None


def _comment_identity_key() -> tuple[Path, int, int] | None:
    """仅缓存标准 gh 配置下的账号，环境令牌及不可识别配置每次重查。"""
    if any(
        os.environ.get(name)
        for name in (
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "GH_HOST",
            "GH_ENTERPRISE_TOKEN",
            "GITHUB_ENTERPRISE_TOKEN",
        )
    ):
        return None
    config = os.environ.get("GH_CONFIG_DIR")
    if not config and os.name == "nt":
        return None
    root = (
        Path(config)
        if config
        else Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gh"
    )
    path = root / "hosts.yml"
    try:
        info = path.stat()
    except OSError:
        return None
    return path.resolve(), info.st_ino, info.st_mtime_ns


def _comment_login(client: _ClientProtocol) -> str:
    """合并同一登录环境的并发身份查询，其他作者仍逐轮检查仓库权限。"""
    global _COMMENT_IDENTITY
    standard_runner = type(getattr(client, "_runner", None)) is SubprocessRunner
    key = _comment_identity_key() if standard_runner else None
    with _COMMENT_IDENTITY_LOCK if key else nullcontext():
        if key:
            key = _comment_identity_key()
        cached = _COMMENT_IDENTITY
        if key and cached and cached[0] == key and cached[1] > time.monotonic():
            return cached[2]
        result = client._run_with_retry(["gh", "api", "user"], cwd=client.repo_path)
        login = json.loads(result.stdout or "{}").get("login")
        if not isinstance(login, str) or not login.strip():
            raise RuntimeError("Cannot establish the authenticated GitHub user.")
        if key and key == _comment_identity_key():
            _COMMENT_IDENTITY = key, time.monotonic() + 60, login
        return login


def _list_issue_comment_payloads(
    client: _ClientProtocol,
    issue_number: int,
    *,
    trusted_only: bool,
    body_contains: str | None,
    require_success: bool,
) -> list[dict[str, object]]:
    """分页读取评论并共享可信作者筛选与失败语义。"""
    try:
        result = client._run_with_retry(
            [
                "gh",
                "api",
                "-X",
                "GET",
                "--paginate",
                "--slurp",
                f"repos/{client._get_owner_repo()}/issues/{issue_number}/comments",
                "-F",
                "per_page=100",
            ],
            cwd=client.repo_path,
        )
        if result.return_code != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout)
    except (GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - preserve best-effort comment reads.
        if trusted_only or require_success:
            raise RuntimeError(f"Cannot read Issue #{issue_number} comments: {exc}") from exc
        return []
    raw_pages = json.loads(result.stdout or "[]")
    if (trusted_only or require_success) and (
        not isinstance(raw_pages, list)
        or any(not isinstance(raw_page, list) for raw_page in raw_pages)
    ):
        raise RuntimeError("Issue comment query has no complete comments list.")
    comments = [
        raw_comment
        for raw_page in raw_pages
        if isinstance(raw_page, list)
        for raw_comment in raw_page
    ]
    current_login: str | None = None
    author_permissions: dict[str, bool] = {}
    selected_comments: list[dict[str, object]] = []
    for raw_comment in comments:
        if body_contains is not None:
            if not isinstance(raw_comment, dict) or not isinstance(raw_comment.get("body"), str):
                raise RuntimeError("Filtered comment query has malformed body metadata.")
            if body_contains not in raw_comment["body"]:
                continue
        if require_success and (
            not isinstance(raw_comment, dict)
            or not isinstance(raw_comment.get("body"), str)
            or not isinstance(raw_comment.get("id"), int)
            or raw_comment["id"] <= 0
        ):
            raise RuntimeError("Issue comment query has malformed body metadata.")
        if trusted_only:
            if not isinstance(raw_comment, dict):
                raise RuntimeError("Trusted comment query has malformed comment metadata.")
            if current_login is None:
                current_login = _comment_login(client)
            if not _is_trusted_comment_author(
                client,
                raw_comment,
                current_login=current_login or "",
                author_permissions=author_permissions,
            ):
                continue
        try:
            comment_id = int(raw_comment.get("id", 0))
        except (TypeError, ValueError):
            comment_id = 0
        if require_success and comment_id <= 0:
            raise RuntimeError("Issue comment query has invalid comment identity.")
        if trusted_only and (comment_id <= 0 or not isinstance(raw_comment.get("body"), str)):
            raise RuntimeError("Trusted comment query has invalid comment identity or body.")
        selected_comments.append(raw_comment)
    return selected_comments


def edit_issue_comment(client: _ClientProtocol, comment_id: int, body: str) -> None:
    """更新已有评论，未知结果只通过该评论 ID 的 fresh read 对账。"""
    owner_repo = client._get_owner_repo()
    safe_body = sanitize_github_body(body)
    recovery_store = getattr(client, "recovery_store", None)
    with tempfile.TemporaryDirectory(prefix="kc-comment-edit-") as temp_dir:
        body_path = client._write_body_file(temp_dir, "comment.md", safe_body)
        endpoint = f"repos/{owner_repo}/issues/comments/{comment_id}"
        command = ["gh", "api", endpoint, "-X", "PATCH", "-F", f"body=@{body_path}"]

        send_comment_edit = partial(send_github_write_command, client, command)

        def read_comment_body() -> str:
            result = client._run_with_retry(
                ["gh", "api", endpoint],
                cwd=client.repo_path,
                **({"check": False} if recovery_store is not None else {}),
            )
            if result.return_code != 0:
                raise RuntimeError(result.stderr.strip() or result.stdout.strip())
            raw_comment = json.loads(result.stdout or "{}")
            if not isinstance(raw_comment, dict) or not isinstance(raw_comment.get("body"), str):
                raise RuntimeError(f"GitHub comment {comment_id} returned an invalid body.")
            return raw_comment["body"]

        def reconcile_comment_edit() -> str | None:
            return f"comment:{comment_id}" if read_comment_body() == safe_body else None

        retry_direct_pr_handoff = bool(
            _DIRECT_PR_ROUND_MARKER_PATTERN.search(safe_body)
            and '"handoff_complete": true' in safe_body.lower()
        )

        def can_retry_direct_pr_handoff() -> bool:
            return _can_retry_direct_pr_handoff_edit(read_comment_body(), safe_body)

        if recovery_store is None:
            send_comment_edit()
        else:
            execute_journaled_write(
                recovery_store=recovery_store,
                intent=build_operation_intent(
                    repository_id=owner_repo,
                    issue_number=0,
                    operation_kind="issue_comment_edit",
                    target=endpoint,
                    payload_text=safe_body,
                ),
                send=send_comment_edit,
                reconcile=reconcile_comment_edit,
                safe_to_retry_after_confirmed_absence=retry_direct_pr_handoff,
                can_retry_after_absence=(
                    can_retry_direct_pr_handoff if retry_direct_pr_handoff else None
                ),
                reconcile_after_absence=(
                    reconcile_comment_edit if retry_direct_pr_handoff else None
                ),
            )


def delete_issue_comment(client: _ClientProtocol, comment_id: int) -> None:
    """删除 GitHub Issue 评论。"""
    owner_repo = client._get_owner_repo()
    endpoint = f"repos/{owner_repo}/issues/comments/{comment_id}"
    command = ["gh", "api", "-X", "DELETE", endpoint]
    recovery_store = getattr(client, "recovery_store", None)

    send_comment_delete = partial(send_github_write_command, client, command)

    def reconcile_comment_delete() -> str | None:
        result = client._run_with_retry(
            ["gh", "api", endpoint],
            cwd=client.repo_path,
            check=False,
        )
        if result.return_code != 0 and "404" in f"{result.stderr}\n{result.stdout}":
            return f"comment:{comment_id}:deleted"
        if result.return_code != 0:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip())
        return None

    if recovery_store is None:
        send_comment_delete()
    else:
        execute_journaled_write(
            recovery_store=recovery_store,
            intent=build_operation_intent(
                repository_id=owner_repo,
                issue_number=0,
                operation_kind="issue_comment_delete",
                target=endpoint,
                payload_text="deleted",
            ),
            send=send_comment_delete,
            reconcile=reconcile_comment_delete,
            safe_to_retry_after_confirmed_absence=True,
        )


__all__ = [
    "comment_issue",
    "create_issue",
    "delete_issue_comment",
    "edit_issue_body",
    "edit_issue_comment",
    "edit_issue_labels",
    "get_issue",
    "list_issue_comment_entries",
    "list_issue_comment_records",
    "list_issue_comments",
    "list_issue_label_names",
    "list_issues_by_label",
    "list_ready_issues",
    "list_rework_prd_issues",
    "list_review_candidate_issues",
]


def _is_trusted_comment_author(
    client: _ClientProtocol,
    raw_comment: dict,
    *,
    current_login: str,
    author_permissions: dict[str, bool],
) -> bool:
    """使用当前调用者或实时仓库权限，不用 authorAssociation 推断授权。"""
    author = raw_comment.get("user")
    if not isinstance(author, dict):
        raise RuntimeError("Trusted comment query has missing author metadata.")
    login = author.get("login")
    if not isinstance(login, str) or not login:
        raise RuntimeError("Trusted comment query has no author login.")
    if login == current_login:
        return True
    if login not in author_permissions:
        author_permissions[login] = _can_manage_repository_issues(client, login)
    return author_permissions[login]


def _can_manage_repository_issues(client: _ClientProtocol, login: str) -> bool:
    """每次评论查询独立核验其他机器认领者的当前仓库权限。"""
    owner_repo = client._get_owner_repo()
    result = client._run_with_retry(
        ["gh", "api", f"repos/{owner_repo}/collaborators/{quote(login, safe='')}/permission"],
        cwd=client.repo_path,
        check=False,
    )
    if result.return_code != 0:
        raise RuntimeError(f"Cannot establish repository permission for comment author {login}.")
    permission_payload = json.loads(result.stdout or "{}")
    if not isinstance(permission_payload, dict):
        raise RuntimeError("Comment author permission query has malformed metadata.")
    permission = permission_payload.get("permission")
    role_name = permission_payload.get("role_name")
    if permission not in ("none", "read", "triage", "write", "maintain", "admin"):
        raise RuntimeError("Comment author permission query has unknown permission.")
    user = permission_payload.get("user", {})
    if not isinstance(user, dict):
        raise RuntimeError("Comment author permission query has malformed user metadata.")
    permissions = user.get("permissions", {})
    if not isinstance(permissions, dict) or any(
        type(flag) is not bool for flag in permissions.values()
    ):
        raise RuntimeError("Comment author permission query has malformed permission flags.")
    if role_name is not None and not isinstance(role_name, str):
        raise RuntimeError("Comment author permission query has malformed repository role.")
    if permission in ("triage", "write", "maintain", "admin") or role_name in (
        "triage",
        "write",
        "maintain",
        "admin",
    ):
        return True
    return any(permissions.get(flag, False) for flag in ("triage", "push", "maintain", "admin"))
