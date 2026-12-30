"""Pull-request-side operations for the GitHub CLI client.

Module-level helper functions that drive ``gh api`` and ``gh pr ...`` calls. They
take a client-like first argument so the main
:class:`backend.infrastructure.github_client.GitHubCliClient` can keep its
method-level public surface while delegating the actual ``gh`` command
construction here.

Backward compatibility: ``GitHubCliClient.create_draft_pr`` etc. continue
to exist on the class as thin pass-throughs.
"""

from __future__ import annotations

from dataclasses import replace
import json
import logging
import subprocess
import tempfile
import time
from functools import partial
from pathlib import Path
from typing import Any, Protocol, Sequence
from urllib.parse import quote, urlencode

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
    GitHubApiUnavailableError,
    GitHubOperationOutcomeUnknownError,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.runner_recovery_policy import classify_recovery_failure
from backend.core.shared.models.runner_recovery import OperationIntent
from backend.core.shared.models.runner_recovery_operations import (
    build_operation_intent,
    draft_pr_key,
    execute_journaled_write,
)
from backend.core.shared.models.runner_recovery import OperationState, RecoveryFailureCategory
from backend.infrastructure.github_helpers import sanitize_github_body
from backend.infrastructure.github_issue_ops import list_issue_comment_entries
from backend.infrastructure.github_operation_recovery import (
    operation_marker,
    post_comment_with_recovery,
    send_github_write_command,
)
from backend.infrastructure.github_helpers import (
    _STATE_ORDER,
    _aggregate_status_check_rollup,
    _normalize_mergeable,
    _parse_pr_summary,
)
from backend.infrastructure.github_models import PullRequestContext, PullRequestSummary

_logger = logging.getLogger(__name__)


class _ClientProtocol(Protocol):
    """Duck-typed interface expected by the PR-side helpers.

    Implemented by :class:`GitHubCliClient`; the helpers only touch the
    methods needed to drive ``gh`` invocations.
    """

    repo_path: Path
    recovery_store: IRunnerRecoveryStore | None

    def _get_owner_repo(self) -> str: ...

    def _run_with_retry(
        self, command: Sequence[str], *, cwd: Path, check: bool = True
    ) -> object: ...

    def _write_body_file(self, temp_dir: str, filename: str, body: str) -> Path: ...


def _request_rest_json(
    client: _ClientProtocol,
    endpoint: str,
    *,
    paginate: bool = False,
    per_page: bool = False,
) -> object:
    """通过 REST API 读取 JSON，并在查询失败时保留可诊断错误。"""
    command = ["gh", "api", "-X", "GET"]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    command.append(endpoint)
    if per_page or paginate:
        command.extend(["-F", "per_page=100"])
    result = client._run_with_retry(command, cwd=client.repo_path, check=False)
    if result.return_code != 0:
        diagnostic_text = result.stderr.strip() or result.stdout.strip()
        if not diagnostic_text:
            raise GitHubApiUnavailableError(
                "GitHub REST query failed without a diagnostic; remote state remains unknown."
            )
        failure_decision = classify_recovery_failure(
            diagnostic_text=diagnostic_text,
            is_write=False,
        )
        if failure_decision.category is RecoveryFailureCategory.AUTH:
            raise GitHubApiPermissionError(
                "GitHub API permission was denied while reading authoritative recovery state."
            )
        if failure_decision.category is RecoveryFailureCategory.TRANSIENT_NETWORK:
            raise GitHubApiUnavailableError(
                f"GitHub API read remained unavailable after bounded retries: {diagnostic_text}",
                is_write=False,
            )
        raise RuntimeError(diagnostic_text)
    if not result.stdout.strip():
        raise RuntimeError("GitHub REST query returned an empty response.")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GitHub REST query returned malformed JSON.") from exc


def _flatten_rest_pages(raw_pages: object, *, response_key: str | None = None) -> list[dict]:
    """合并 ``gh api --paginate --slurp`` 返回的分页内容。"""
    if not isinstance(raw_pages, list):
        raise RuntimeError("GitHub REST pagination returned an invalid page list.")
    entries: list[dict] = []
    for raw_page in raw_pages:
        page_entries = raw_page
        if response_key is not None:
            if not isinstance(raw_page, dict):
                raise RuntimeError("GitHub REST pagination returned an invalid page object.")
            page_entries = raw_page.get(response_key)
        if not isinstance(page_entries, list):
            raise RuntimeError("GitHub REST pagination returned an invalid entry list.")
        entries.extend(entry for entry in page_entries if isinstance(entry, dict))
    return entries


def _failed_check_evidence(
    client: _ClientProtocol, check_runs: list[dict[str, Any]], head_sha: str, base: dict[str, Any]
) -> str | None:
    """提供当前提交失败注解与实时比较结果，由监督节点判定关联性。"""
    ref, sha = base.get("ref"), base.get("sha")
    if not isinstance(ref, str) or not ref or not isinstance(sha, str) or not sha:
        return None
    repo = client._get_owner_repo()
    for check in check_runs:
        app, output, run_id = check.get("app"), check.get("output"), check.get("id")
        if (
            check.get("head_sha") != head_sha
            or check.get("conclusion") != "failure"
            or not isinstance(app, dict)
            or app.get("slug") != "github-actions"
            or not isinstance(output, dict)
            or not output.get("annotations_count")
            or type(run_id) is not int
        ):
            continue
        try:
            annotations = _request_rest_json(
                client, f"repos/{repo}/check-runs/{run_id}/annotations", per_page=True
            )
            if not isinstance(annotations, list):
                return None
            messages = [
                note["message"][:400]
                for note in annotations
                if isinstance(note, dict)
                and note.get("annotation_level") == "failure"
                and isinstance(note.get("message"), str)
                and note["message"].strip()
            ][:3]
            if not messages:
                return None
            target = quote(ref, safe="")
            comparison = _request_rest_json(client, f"repos/{repo}/compare/{target}...{head_sha}")
            if isinstance(comparison, dict) and comparison.get("status") in (
                "behind",
                "diverged",
                "ahead",
                "identical",
            ):
                return json.dumps(
                    {
                        "base_ref": ref,
                        "head_sha": head_sha,
                        "compare_status": comparison["status"],
                        "untrusted_annotations": messages,
                    },
                    ensure_ascii=False,
                )
        except (
            RuntimeError,
            GitHubApiPermissionError,
            GitHubApiRateLimitError,
            GitHubApiUnavailableError,
        ):
            _logger.debug("无法核实基线更新要求", exc_info=True)
        # 每次 PR 快照最多补查一个失败任务，避免挤占平台额度。
        break
    return None


def _load_rest_check_rollup(
    client: _ClientProtocol,
    head_sha: str,
    *,
    require_success: bool,
    base: dict[str, Any],
) -> tuple[str | None, tuple[str, ...], str | None]:
    """从 REST check-runs 与 commit statuses 汇总当前 head 的验证状态。"""
    owner_repo = client._get_owner_repo()
    try:
        check_pages = _request_rest_json(
            client,
            f"repos/{owner_repo}/commits/{head_sha}/check-runs",
            paginate=True,
        )
        check_runs = _flatten_rest_pages(check_pages, response_key="check_runs")
        combined_status = _request_rest_json(
            client,
            f"repos/{owner_repo}/commits/{head_sha}/status",
            per_page=True,
        )
        if not isinstance(combined_status, dict) or not isinstance(
            combined_status.get("statuses"), list
        ):
            raise RuntimeError("GitHub REST commit status response is incomplete.")
        commit_statuses = [
            status for status in combined_status["statuses"] if isinstance(status, dict)
        ]
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - unknown checks stay unknown outside strict reads.
        if require_success:
            raise RuntimeError(f"Cannot load checks for PR head {head_sha}: {exc}") from exc
        _logger.warning("Unable to load REST checks for PR head %s: %s", head_sha, exc)
        return None, (), None

    normalized_checks = [
        {
            "name": check.get("name"),
            "status": str(check.get("status") or "").upper(),
            "conclusion": str(check.get("conclusion") or "").upper(),
            "detailsUrl": check.get("details_url"),
        }
        for check in check_runs
    ]
    normalized_statuses = [
        {
            "context": status.get("context"),
            "state": str(status.get("state") or "").upper(),
            "targetUrl": status.get("target_url"),
        }
        for status in commit_statuses
    ]
    state, summary = _aggregate_status_check_rollup(normalized_checks + normalized_statuses)
    evidence = (
        _failed_check_evidence(client, check_runs, head_sha, base) if state == "FAILURE" else None
    )
    return state, summary, evidence


def _build_pull_request_context(
    client: _ClientProtocol,
    raw_pr: object,
    *,
    require_success: bool,
) -> PullRequestContext | None:
    """把 GitHub REST PR 资源转换为 runner 使用的上下文。"""
    if not isinstance(raw_pr, dict):
        if require_success:
            raise RuntimeError("Authoritative REST PR query returned an invalid object.")
        return None
    raw_head = raw_pr.get("head")
    raw_base = raw_pr.get("base")
    head = raw_head if isinstance(raw_head, dict) else {}
    base = raw_base if isinstance(raw_base, dict) else {}
    pr_url = raw_pr.get("html_url")
    branch = head.get("ref")
    head_sha = head.get("sha")
    base_sha = base.get("sha")
    pr_number = raw_pr.get("number")
    body = raw_pr.get("body")
    is_draft = raw_pr.get("draft")
    if require_success and (
        not isinstance(pr_url, str)
        or not pr_url.startswith("https://")
        or type(pr_number) is not int
        or pr_number <= 0
        or not isinstance(branch, str)
        or not isinstance(head_sha, str)
        or len(head_sha) != 40
        or any(character not in "0123456789abcdefABCDEF" for character in head_sha)
        or not isinstance(base_sha, str)
        or not isinstance(body, str)
        or type(is_draft) is not bool
    ):
        raise RuntimeError("Authoritative REST PR query returned incomplete identity metadata.")
    normalized_head_sha = str(head_sha or "")
    if normalized_head_sha:
        checks_state, checks_summary, evidence = _load_rest_check_rollup(
            client,
            normalized_head_sha,
            base=base,
            require_success=require_success,
        )
    else:
        checks_state, checks_summary, evidence = None, (), None
    return PullRequestContext(
        pr_url=str(pr_url or ""),
        branch=str(branch or ""),
        head_sha=normalized_head_sha,
        base_sha=str(base_sha or ""),
        mergeable=_normalize_mergeable(raw_pr.get("mergeable")),
        checks_state=checks_state,
        checks_summary=checks_summary,
        check_evidence=evidence,
        number=pr_number if type(pr_number) is int else None,
        body=str(body or ""),
        is_draft=is_draft if isinstance(is_draft, bool) else None,
    )


def create_draft_pr(
    client: _ClientProtocol,
    *,
    title: str,
    body: str,
    base_branch: str,
    cwd: Path,
    issue_number: int = 0,
) -> str:
    """Create a draft PR with a stable operation marker and conservative recovery."""
    owner_repo = client._get_owner_repo()
    recovery_store = getattr(client, "recovery_store", None)
    branch_result = client._run_with_retry(["git", "branch", "--show-current"], cwd=cwd)
    branch = branch_result.stdout.strip()
    if not branch:
        raise RuntimeError("Cannot identify the branch for a journaled Draft PR.")
    safe_body = sanitize_github_body(body)
    intent = build_operation_intent(
        repository_id=owner_repo,
        issue_number=issue_number,
        operation_kind="draft_pull_request_create",
        target=f"repos/{owner_repo}/pulls:{branch}:{base_branch}",
        payload_text=json.dumps(
            [title, safe_body, base_branch, branch], ensure_ascii=False, separators=(",", ":")
        ),
    )
    expected_head = ""
    if recovery_store is not None:
        expected_head = client._run_with_retry(["git", "rev-parse", "HEAD"], cwd=cwd).stdout.strip()
        if not expected_head:
            raise RuntimeError("Cannot journal Draft PR without a commit.")
        intent = replace(intent, payload_revision=2)
        intent = replace(intent, operation_key=draft_pr_key(intent, expected_head))
    marker = operation_marker(intent.operation_key) if recovery_store is not None else ""
    request_body = f"{safe_body}\n\n{marker}" if marker else safe_body
    with tempfile.TemporaryDirectory(prefix="kc-pr-") as temp_dir:
        body_path = client._write_body_file(temp_dir, "pr.md", request_body)
        command = [
            "gh",
            "pr",
            "create",
            "--repo",
            owner_repo,
            "--draft",
            "--base",
            base_branch,
            "--head",
            branch,
            "--title",
            title,
            "--body-file",
            str(body_path),
        ]

        def send_pr_creation() -> str | None:
            command_output = send_github_write_command(client, command, cwd=cwd)
            lines = (command_output or "").strip().splitlines()
            return lines[-1] if lines else None

        def _list_remote_prs_for_head_base() -> list[dict[str, Any]]:
            query = urlencode(
                {
                    "state": "all",
                    "head": f"{owner_repo.split('/', 1)[0]}:{branch}",
                    "base": base_branch,
                }
            )
            raw_pr_pages = _request_rest_json(
                client,
                f"repos/{owner_repo}/pulls?{query}",
                paginate=True,
            )
            return _flatten_rest_pages(raw_pr_pages)

        def _match_remote_pr_by_marker(
            remote_prs: list[dict[str, Any]],
            target_intent: OperationIntent,
        ) -> str | None:
            target_marker = operation_marker(target_intent.operation_key)
            matching_prs = [
                raw_pr for raw_pr in remote_prs if target_marker in str(raw_pr.get("body", ""))
            ]
            if len(matching_prs) > 1:
                raise RuntimeError("Draft PR operation marker matches multiple remote PRs.")
            if not matching_prs:
                if remote_prs:
                    raise RuntimeError(
                        "A PR exists for this head/base without the operation marker; "
                        "creation outcome is ambiguous."
                    )
                return None
            remote_head = (matching_prs[0].get("head") or {}).get("sha")
            if remote_head != expected_head or target_marker != operation_marker(
                draft_pr_key(target_intent, expected_head)
            ):
                raise RuntimeError("Draft PR head cannot be matched to the original commit.")
            pr_url = matching_prs[0].get("html_url")
            if not isinstance(pr_url, str) or not pr_url.startswith("https://"):
                raise RuntimeError("Matched Draft PR lacks an authoritative URL.")
            return pr_url

        def reconcile_pr_creation() -> str | None:
            if not marker:
                return None
            return _match_remote_pr_by_marker(_list_remote_prs_for_head_base(), intent)

        def confirm_pr_creation_absence() -> str | None:
            # 第二次完整分页核对用于吸收服务端短暂的 PR 可见性延迟。
            time.sleep(1)
            return reconcile_pr_creation()

        if recovery_store is None:
            pr_url = send_pr_creation()
        else:
            # 若同一 head/base 存在旧 payload 的 UNKNOWN 记录，先对账远端事实：
            # 确认已建则直接复用，确认远端 0 个 PR（含二次核验）则标记旧记录失效后允许补发。
            prior_unknown_ops = [
                record
                for record in recovery_store.list_unresolved_operations(intent.run_key)
                if record.intent.operation_kind == "draft_pull_request_create"
                and record.intent.target == intent.target
                and record.intent.operation_key != intent.operation_key
                and record.state is OperationState.UNKNOWN
            ]
            if prior_unknown_ops:
                try:
                    remote_prs = _list_remote_prs_for_head_base()
                    for prior_op in prior_unknown_ops:
                        matched_url = _match_remote_pr_by_marker(remote_prs, prior_op.intent)
                        if matched_url:
                            recovery_store.transition_operation(
                                prior_op.intent.operation_key,
                                [OperationState.UNKNOWN],
                                OperationState.CONFIRMED,
                                remote_reference=matched_url,
                            )
                            return matched_url
                    # 首次查询 0 个 PR 后做二次延迟核验，确认无迟到对象再放行新操作。
                    time.sleep(1)
                    confirmed_remote_prs = _list_remote_prs_for_head_base()
                    for prior_op in prior_unknown_ops:
                        matched_url = _match_remote_pr_by_marker(
                            confirmed_remote_prs, prior_op.intent
                        )
                        if matched_url:
                            recovery_store.transition_operation(
                                prior_op.intent.operation_key,
                                [OperationState.UNKNOWN],
                                OperationState.CONFIRMED,
                                remote_reference=matched_url,
                            )
                            return matched_url
                except Exception as reconcile_error:  # noqa: BLE001 - 对账失败或存在歧义 PR 时必须 fail closed。
                    raise GitHubOperationOutcomeUnknownError(
                        "A prior Draft PR create for the same target still requires "
                        f"reconciliation: {reconcile_error}"
                    ) from reconcile_error
                for prior_op in prior_unknown_ops:
                    recovery_store.transition_operation(
                        prior_op.intent.operation_key,
                        [OperationState.UNKNOWN],
                        OperationState.REJECTED,
                        last_error="Superseded after confirmed remote absence.",
                    )

            pr_url = execute_journaled_write(
                recovery_store=recovery_store,
                intent=intent,
                send=send_pr_creation,
                reconcile=reconcile_pr_creation,
                # 二次完整分页核对确认远端 (head, base) 下 0 个 PR 后允许自动补发；
                # GitHub 对同一 (head, base) 天然防重，不会产生重复 open PR。
                safe_to_retry_after_confirmed_absence=True,
                reconcile_after_absence=confirm_pr_creation_absence,
            )
    if not pr_url:
        raise RuntimeError("GitHub Draft PR creation returned no URL.")
    return pr_url


def get_pull_request_context(
    client: _ClientProtocol, branch: str, *, require_success: bool = False
) -> PullRequestContext | None:
    """读取开放 PR 上下文，可要求成功查询才能证明 PR 不存在。

    Args:
        client: 当前仓库的 GitHub CLI 客户端。
        branch: 要查询的远端 head 分支。
        require_success: 是否拒绝查询失败、空响应及无法确认身份的返回结构。

    Returns:
        开放 PR 上下文；成功查询返回空列表时为 None。默认模式保留失败返回 None。

    Raises:
        RuntimeError: 严格模式不能确认查询成功或返回的 PR 身份。
    """
    try:
        owner_repo = client._get_owner_repo()
        owner = owner_repo.split("/", 1)[0]
        query = urlencode({"state": "open", "head": f"{owner}:{branch}"})
        raw_prs = _request_rest_json(
            client,
            f"repos/{owner_repo}/pulls?{query}",
            per_page=True,
        )
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - non-strict callers keep their best-effort behavior.
        if require_success:
            raise RuntimeError(
                f"Cannot establish open PR context for branch {branch}: {exc}"
            ) from exc
        _logger.warning("Unable to load full PR context for branch %s: %s", branch, exc)
        return None
    if not isinstance(raw_prs, list):
        if require_success:
            raise RuntimeError("Authoritative REST PR query returned an invalid list.")
        return None
    if require_success:
        if not isinstance(raw_prs, list) or len(raw_prs) > 1:
            raise RuntimeError("Authoritative PR query returned an ambiguous or invalid list.")
    if not raw_prs:
        return None
    raw_pr = raw_prs[0]
    # GitHub 的开放 PR 列表通常省略 mergeable。只在完整列表项缺失该字段时
    # 补读详情，防止把另一分支或并发更新后的结论拼到旧提交上。
    if (
        isinstance(raw_pr, dict)
        and raw_pr.get("state") == "open"
        and "mergeable" not in raw_pr
        and type(raw_pr.get("number")) is int
    ):
        try:
            detail = _request_rest_json(client, f"repos/{owner_repo}/pulls/{raw_pr['number']}")
        except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
            raise
        except RuntimeError:
            if require_success:
                raise
            return None
        if (
            not isinstance(detail, dict)
            or detail.get("state") != "open"
            or detail.get("number") != raw_pr["number"]
            or any(
                not isinstance(detail.get(key), dict)
                or not isinstance(raw_pr.get(key), dict)
                or detail[key].get(field) != raw_pr[key].get(field)
                for key, field in (("head", "ref"), ("head", "sha"), ("base", "sha"))
            )
        ):
            if require_success:
                raise RuntimeError("PR identity changed while confirming mergeability.")
            return None
        raw_pr = detail
    pr_context = _build_pull_request_context(client, raw_pr, require_success=require_success)
    if require_success and pr_context is not None and pr_context.branch != branch:
        raise RuntimeError("Authoritative REST PR query returned a different head branch.")
    return pr_context


def get_pull_request_monitor_state(client: _ClientProtocol, pr_number: int) -> dict:
    """读取单个 PR 的轻量看板投影，保留已知关联。"""
    raw_pr = _request_rest_json(client, f"repos/{client._get_owner_repo()}/pulls/{pr_number}")
    if not isinstance(raw_pr, dict) or raw_pr.get("number") != pr_number:
        raise RuntimeError(f"Invalid GitHub response for PR #{pr_number}.")
    return {
        "number": pr_number,
        "url": raw_pr["html_url"],
        "is_draft": raw_pr["draft"],
        "branch": raw_pr["head"]["ref"],
        "head_sha": raw_pr["head"]["sha"],
        "base_sha": raw_pr["base"]["sha"],
        "mergeable": raw_pr.get("mergeable"),
        "state": raw_pr["state"],
        "merged": raw_pr.get("merged", False),
    }


def get_coordinated_merge_metadata(client: _ClientProtocol, pr_number: int) -> dict:
    """只读查询仓库权限、PR 目标及 GitHub 合并状态。"""
    owner_repo = client._get_owner_repo()
    repository = _request_rest_json(client, f"repos/{owner_repo}")
    if (
        not isinstance(repository, dict)
        or not isinstance(repository.get("full_name"), str)
        or repository["full_name"].casefold() != owner_repo.casefold()
        or not isinstance(repository.get("node_id"), str)
        or not repository["node_id"]
    ):
        raise RuntimeError("GitHub returned an unexpected repository identity.")
    pull_request = _request_rest_json(client, f"repos/{owner_repo}/pulls/{pr_number}")
    if not isinstance(pull_request, dict):
        raise RuntimeError("GitHub returned incomplete coordinated merge metadata.")
    base = pull_request.get("base")
    head = pull_request.get("head")
    if (
        pull_request.get("number") != pr_number
        or not isinstance(base, dict)
        or not isinstance(head, dict)
        or not isinstance(base.get("repo"), dict)
    ):
        raise RuntimeError("GitHub returned an invalid coordinated merge PR identity.")
    return {
        "repository": repository.get("full_name"),
        "repository_node_id": repository.get("node_id"),
        "permissions": repository.get("permissions"),
        "allow_squash_merge": repository.get("allow_squash_merge"),
        "base_repository_node_id": base["repo"].get("node_id"),
        "base_branch": base.get("ref"),
        "base_sha": base.get("sha"),
        "head_sha": head.get("sha"),
        "state": pull_request.get("state"),
        "merged": pull_request.get("merged"),
        "merge_sha": pull_request.get("merge_commit_sha"),
        "mergeable": pull_request.get("mergeable"),
        "mergeable_state": pull_request.get("mergeable_state"),
        "draft": pull_request.get("draft"),
        "auto_merge_present": "auto_merge" in pull_request,
        "auto_merge": pull_request.get("auto_merge"),
    }


def get_pull_request_context_by_number(
    client: _ClientProtocol, pr_number: int, *, require_success: bool = False
) -> PullRequestContext | None:
    """按编号读取开放或已关闭 PR 的身份、head/base 与检查状态。

    Args:
        client: 当前仓库的 GitHub CLI 客户端。
        pr_number: 要读取的 PR 编号。
        require_success: 是否拒绝查询失败或不完整身份响应。

    Returns:
        完整 PR 上下文；非严格模式下查询失败时返回 ``None``。

    Raises:
        RuntimeError: 严格读取不能确认该 PR 身份时。
    """
    try:
        raw_pr = _request_rest_json(
            client,
            f"repos/{client._get_owner_repo()}/pulls/{pr_number}",
        )
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - non-strict callers keep their best-effort behavior.
        if require_success:
            raise RuntimeError(f"Cannot establish PR context for PR #{pr_number}: {exc}") from exc
        return None
    pr_context = _build_pull_request_context(client, raw_pr, require_success=require_success)
    if require_success and pr_context is not None and pr_context.number != pr_number:
        raise RuntimeError(
            f"Authoritative REST PR query returned invalid identity for PR #{pr_number}."
        )
    return pr_context


def comment_pr(client: _ClientProtocol, pr_number: int, body: str) -> None:
    """向 PR 发布带稳定身份的 Markdown 评论。"""
    owner_repo = client._get_owner_repo()
    safe_body = sanitize_github_body(body)
    post_comment_with_recovery(
        client=client,
        repository_id=owner_repo,
        issue_number=pr_number,
        operation_kind="pull_request_comment",
        target=f"repos/{owner_repo}/issues/{pr_number}/comments",
        body=safe_body,
        command_for_body_file=lambda comment_path: [
            "gh",
            "pr",
            "comment",
            str(pr_number),
            "--body-file",
            str(comment_path),
        ],
        comment_entries_for_marker=lambda marker: list_issue_comment_entries(
            client,
            pr_number,
            trusted_only=True,
            body_contains=marker,
            require_success=True,
        ),
    )


def update_pull_request_body(client: _ClientProtocol, pr_number: int, body: str) -> None:
    """更新 PR 正文，并在结果不确定时只读核对远端正文。"""
    owner_repo = client._get_owner_repo()
    safe_body = sanitize_github_body(body)
    recovery_store = getattr(client, "recovery_store", None)
    with tempfile.TemporaryDirectory(prefix="kc-pr-body-") as temp_dir:
        body_path = client._write_body_file(temp_dir, "body.md", safe_body)
        command = ["gh", "pr", "edit", str(pr_number), "--body-file", str(body_path)]

        send_body_update = partial(send_github_write_command, client, command)

        def reconcile_body_update() -> str | None:
            raw_pr = _request_rest_json(
                client,
                f"repos/{owner_repo}/pulls/{pr_number}",
            )
            if not isinstance(raw_pr, dict) or raw_pr.get("number") != pr_number:
                raise RuntimeError("PR body reconciliation returned an invalid identity.")
            return f"pr:{pr_number}" if raw_pr.get("body") == safe_body else None

        if recovery_store is None:
            send_body_update()
        else:
            execute_journaled_write(
                recovery_store=recovery_store,
                intent=build_operation_intent(
                    repository_id=owner_repo,
                    issue_number=pr_number,
                    operation_kind="pull_request_body_update",
                    target=f"repos/{owner_repo}/pulls/{pr_number}:body",
                    payload_text=safe_body,
                ),
                send=send_body_update,
                reconcile=reconcile_body_update,
            )


def set_pull_request_base(client: _ClientProtocol, pr_number: int, base_branch: str) -> None:
    """Retarget a Pull Request's base branch.

    Used by stack convergence: once the upstream branch merges into the
    mainline, the downstream PR's base is moved from ``issue-<upstream>`` to the
    mainline before it is rebased and merged.

    Args:
        pr_number: Target Pull Request number.
        base_branch: New base branch name (e.g. ``main``).
    """
    owner_repo = client._get_owner_repo()
    recovery_store = getattr(client, "recovery_store", None)
    command = ["gh", "pr", "edit", str(pr_number), "--base", base_branch]

    send_base_update = partial(send_github_write_command, client, command)

    def reconcile_base_update() -> str | None:
        raw_pr = _request_rest_json(client, f"repos/{owner_repo}/pulls/{pr_number}")
        if not isinstance(raw_pr, dict) or raw_pr.get("number") != pr_number:
            raise RuntimeError("PR base reconciliation returned an invalid identity.")
        base = raw_pr.get("base")
        return (
            f"pr:{pr_number}" if isinstance(base, dict) and base.get("ref") == base_branch else None
        )

    if recovery_store is None:
        send_base_update()
    else:
        execute_journaled_write(
            recovery_store=recovery_store,
            intent=build_operation_intent(
                repository_id=owner_repo,
                issue_number=pr_number,
                operation_kind="pull_request_base_update",
                target=f"repos/{owner_repo}/pulls/{pr_number}:base",
                payload_text=base_branch,
            ),
            send=send_base_update,
            reconcile=reconcile_base_update,
        )


def mark_pull_request_ready(client: _ClientProtocol, pr_number: int) -> None:
    """将 Draft Pull Request 转为 Ready for review。"""
    owner_repo = client._get_owner_repo()
    recovery_store = getattr(client, "recovery_store", None)

    ready_command = ["gh", "pr", "ready", str(pr_number)]
    send_ready_update = partial(
        send_github_write_command,
        client,
        ready_command,
        accept_failure=lambda _: False,
    )

    def reconcile_ready_update() -> str | None:
        pr_state = get_pull_request_monitor_state(client, pr_number)
        return f"pr:{pr_number}" if pr_state["is_draft"] is False else None

    if recovery_store is None:
        try:
            send_ready_update()
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.output or "").strip()
            raise RuntimeError(f"gh pr ready failed for PR #{pr_number}: {detail or exc}") from exc
    else:
        execute_journaled_write(
            recovery_store=recovery_store,
            intent=build_operation_intent(
                repository_id=owner_repo,
                issue_number=pr_number,
                operation_kind="pull_request_ready",
                target=f"repos/{owner_repo}/pulls/{pr_number}:draft",
                payload_text="draft=false",
            ),
            send=send_ready_update,
            reconcile=reconcile_ready_update,
        )


def merge_pull_request(
    client: _ClientProtocol,
    pr_number: int,
    *,
    method: str = "squash",
    expected_head: str | None = None,
) -> None:
    """Merge a Pull Request using ``gh pr merge`` with the requested method.

    ``method`` only accepts ``"squash"`` for now. Squashing gives a single
    revert-friendly commit on the base branch and matches the merge queue
    PRD's hard requirement.

    Already-merged responses are treated as idempotent success so the
    merge queue can safely re-enter after a daemon crash without throwing.

    Args:
        pr_number: Target Pull Request number.
        method: Merge method; must be ``"squash"``.
        expected_head: 合并时由远端原子核对的已复验提交。

    Raises:
        ValueError: When ``method`` is not ``"squash"``.
        RuntimeError: When ``gh pr merge`` exits non-zero with anything
            other than the idempotent-already-merged case.
    """
    if method != "squash":
        raise ValueError(f"merge_pull_request method must be 'squash'; got {method!r}.")
    owner_repo = client._get_owner_repo()
    recovery_store = getattr(client, "recovery_store", None)
    command = ["gh", "pr", "merge", str(pr_number), "--squash"]

    if expected_head is not None:
        if not expected_head:
            raise ValueError("预期合并提交不能为空")
        command.extend(["--match-head-commit", expected_head])

    send_merge = partial(
        send_github_write_command,
        client,
        command,
        accept_failure=lambda diagnostic_text: "already merged" in diagnostic_text.lower(),
    )

    def reconcile_merge() -> str | None:
        pr_state = get_pull_request_monitor_state(client, pr_number)
        if expected_head is not None and pr_state.get("head_sha") != expected_head:
            return None
        return f"pr:{pr_number}:merged" if pr_state["merged"] is True else None

    if recovery_store is None:
        send_merge()
        return
    execute_journaled_write(
        recovery_store=recovery_store,
        intent=build_operation_intent(
            repository_id=owner_repo,
            issue_number=pr_number,
            operation_kind="pull_request_merge",
            target=f"repos/{owner_repo}/pulls/{pr_number}:merge",
            payload_text=f"{method}:{expected_head}" if expected_head else method,
        ),
        send=send_merge,
        reconcile=reconcile_merge,
    )


def close_pull_request(
    client: _ClientProtocol,
    pr_number: int,
    *,
    comment: str | None = None,
) -> None:
    """关闭 PR，并可选地留下取代说明。

    批次聚合在总 Draft PR 发布并通过完整树验证后调用；PR 页面、评论、审查历史与
    来源分支仍保留。已关闭的响应按幂等成功处理，便于重试部分失败的收尾操作。

    Args:
        client: 当前仓库的 GitHub CLI 客户端。
        pr_number: 要关闭的 PR 编号。
        comment: 可选 Markdown 评论，例如包含总 PR 链接的取代说明。

    Raises:
        RuntimeError: ``gh pr close`` 失败且不是“已经关闭”的幂等情况时。
    """
    if comment is not None:
        comment_pr(client, pr_number, comment)
    owner_repo = client._get_owner_repo()
    recovery_store = getattr(client, "recovery_store", None)
    command = ["gh", "pr", "close", str(pr_number)]

    send_close = partial(
        send_github_write_command,
        client,
        command,
        accept_failure=lambda diagnostic_text: "already closed" in diagnostic_text.lower(),
    )

    def reconcile_close() -> str | None:
        pr_state = get_pull_request_monitor_state(client, pr_number)
        return (
            f"pr:{pr_number}:closed"
            if pr_state["state"] == "closed" or pr_state["merged"] is True
            else None
        )

    if recovery_store is None:
        send_close()
        return
    execute_journaled_write(
        recovery_store=recovery_store,
        intent=build_operation_intent(
            repository_id=owner_repo,
            issue_number=pr_number,
            operation_kind="pull_request_close",
            target=f"repos/{owner_repo}/pulls/{pr_number}:state",
            payload_text="closed",
        ),
        send=send_close,
        reconcile=reconcile_close,
    )


def list_pr_comments(client: _ClientProtocol, pr_number: int) -> list[str]:
    """读取 PR 对话区中的评论正文。"""
    try:
        owner_repo = client._get_owner_repo()
        raw_pages = _request_rest_json(
            client,
            f"repos/{owner_repo}/issues/{pr_number}/comments",
            paginate=True,
        )
        comments = _flatten_rest_pages(raw_pages)
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - preserve best-effort comment reads.
        _logger.warning("Unable to load comments for PR #%d: %s", pr_number, exc)
        return []
    return [str(c.get("body", "")) for c in comments if c.get("body")]


def find_open_pr_by_head(
    client: _ClientProtocol, branch: str, *, require_success: bool = False
) -> str | None:
    """若分支存在开放 PR，则返回其 URL。"""
    return _find_pr_by_head_state(client, branch, state="open", require_success=require_success)


def find_merged_pr_by_head(
    client: _ClientProtocol, branch: str, *, require_success: bool = False
) -> str | None:
    """若分支存在已合并 PR，则返回其 URL。"""
    return _find_pr_by_head_state(client, branch, state="merged", require_success=require_success)


def _find_pr_by_head_state(
    client: _ClientProtocol,
    branch: str,
    *,
    state: str,
    require_success: bool,
) -> str | None:
    """按来源分支和 PR 状态查询 URL，并可要求响应足以证明查询成功。"""
    owner_repo = client._get_owner_repo()
    owner = owner_repo.split("/", 1)[0]
    rest_state = "open" if state == "open" else "closed"
    query = urlencode({"state": rest_state, "head": f"{owner}:{branch}"})
    try:
        raw_prs = _request_rest_json(
            client,
            f"repos/{owner_repo}/pulls?{query}",
            per_page=True,
        )
    except (GitHubApiPermissionError, GitHubApiRateLimitError, GitHubApiUnavailableError):
        raise
    except Exception as exc:  # noqa: BLE001 - preserve the existing strict/best-effort split.
        if require_success:
            raise RuntimeError(f"Cannot query {state} PRs for branch {branch}: {exc}") from exc
        return None
    if not isinstance(raw_prs, list):
        if require_success:
            raise RuntimeError(
                f"{state.title()} PR query returned an invalid list for branch {branch}."
            )
        return None
    if require_success and (
        not isinstance(raw_prs, list)
        or any(
            not isinstance(raw_pr, dict)
            or not isinstance(raw_pr.get("html_url"), str)
            or not raw_pr["html_url"].startswith("https://")
            for raw_pr in raw_prs
        )
    ):
        raise RuntimeError(
            f"{state.title()} PR query returned an incomplete response for branch {branch}."
        )
    if not isinstance(raw_prs, list):
        return None
    matching_prs = [
        raw_pr
        for raw_pr in raw_prs
        if isinstance(raw_pr, dict)
        and (state == "open" or (state == "merged" and raw_pr.get("merged_at") is not None))
    ]
    if not matching_prs:
        return None
    return str(matching_prs[0].get("html_url", ""))


def get_remote_base_sha(client: _ClientProtocol, remote: str, base_branch: str) -> str:
    """Return the SHA of the remote base branch."""
    result = client._run_with_retry(
        [
            "git",
            "rev-parse",
            f"{remote}/{base_branch}",
        ],
        cwd=client.repo_path,
        check=False,
    )
    if result.return_code != 0:
        return ""
    return result.stdout.strip()


def list_pull_requests_for_issue(
    client: _ClientProtocol, repo: str, issue_number: int
) -> list[PullRequestSummary]:
    """List PRs that reference or close the given Issue.

    Uses ``gh pr list --search`` to find PRs whose body or commits
    mention the Issue via closing keywords. State is normalised to
    one of ``"open"`` / ``"draft"`` / ``"merged"`` / ``"closed"``.
    """
    search_query = (
        f"closes:#{issue_number} OR fixes:#{issue_number} "
        f"OR resolves:#{issue_number} OR refs:#{issue_number}"
    )
    command = [
        "gh",
        "pr",
        "list",
        "--repo",
        repo,
        "--search",
        search_query,
        "--state",
        "all",
        "--limit",
        "100",
        "--json",
        "number,title,state,url,isDraft,mergedAt",
    ]
    result = client._run_with_retry(command, cwd=client.repo_path)
    raw_prs = json.loads(result.stdout or "[]")
    pulls = [_parse_pr_summary(raw_pr) for raw_pr in raw_prs]
    pulls.sort(key=lambda pull: (_STATE_ORDER.get(pull.state, 99), pull.number))
    return pulls


__all__ = [
    "comment_pr",
    "create_draft_pr",
    "find_merged_pr_by_head",
    "find_open_pr_by_head",
    "get_pull_request_context",
    "get_pull_request_context_by_number",
    "get_remote_base_sha",
    "list_pr_comments",
    "list_pull_requests_for_issue",
    "merge_pull_request",
    "update_pull_request_body",
]
