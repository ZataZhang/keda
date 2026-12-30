"""GitHub CLI client implementation.

Public surface:

- :class:`GitHubCliClient` — small wrapper around the GitHub CLI that
  satisfies the ``IGitHubClient`` interface from
  ``backend.core.shared.interfaces.agent_runner`` via duck typing.
- :func:`sanitize_github_body` — body scrubber that strips C0 control
  characters and middle-truncates Markdown to stay under GitHub's
  POST size limit.

The actual ``gh`` command construction lives in focused helper modules:

- :mod:`backend.infrastructure.github_models` — frozen dataclasses and
  constants for return types.
- :mod:`backend.infrastructure.github_helpers` — pure module-level helpers
  (sanitisation, check rollup parsing, PR state normalisation).
- :mod:`backend.infrastructure.github_labels` — ``sync_labels`` and the
  static label spec table.
- :mod:`backend.infrastructure.github_issue_ops` — ``gh issue ...``
  invocations.
- :mod:`backend.infrastructure.github_workflow_ops` — workflow label and
  authorization queries.
- :mod:`backend.infrastructure.github_pr_ops` — ``gh pr ...`` invocations.

The class methods below are 1-line delegations to those helpers. They
exist so callers can keep using the historical
``client.<domain_method>(...)`` calling convention.
"""

from __future__ import annotations

import logging
import random
import re
import subprocess
import time
import tomllib
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from backend.infrastructure.github_delivery import GitHubDeliveryReader
from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiRateLimitError,
    GitHubApiUnavailableError,
)
from backend.core.shared.interfaces.github_api_budget import (
    API_KIND_GRAPHQL,
    API_KIND_REST,
    IGitHubApiBudget,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_spec import AgentSpec
from backend.core.shared.models.product_identity import state_home
from backend.core.shared.models.runner_recovery_operations import (
    build_operation_intent,
    execute_journaled_write,
)
from backend.infrastructure.file_lock import file_lock
from backend.infrastructure.github_helpers import (
    _GITHUB_API_RATE_LIMIT_PATTERN,
    _GITHUB_AUTH_REJECTION_PATTERN,
    _RETRYABLE_GH_ERROR_PATTERNS,
    _github_command_write_hint,
    sanitize_github_body,
)
from backend.infrastructure.github_issue_ops import (
    comment_issue,
    create_issue,
    delete_issue_comment,
    edit_issue_body,
    edit_issue_comment,
    edit_issue_labels,
    get_issue,
    list_issue_comment_entries,
    list_issue_comment_records,
    list_issue_comments,
    list_issue_label_names,
    list_issues_by_label,
    list_ready_issues,
    list_repository_items,
    list_review_candidate_issues,
    list_rework_prd_issues,
)
from backend.infrastructure.github_labels import sync_labels
from backend.infrastructure.github_models import (
    GhAuthStatus,
    IssueSummary,
    LabelConfig,
    PullRequestContext,
    PullRequestSummary,
)
from backend.infrastructure.github_operation_recovery import send_github_write_command
from backend.infrastructure.github_pr_ops import (
    close_pull_request,
    comment_pr,
    create_draft_pr,
    find_merged_pr_by_head,
    find_open_pr_by_head,
    get_pull_request_context,
    get_pull_request_context_by_number,
    get_pull_request_monitor_state,
    get_remote_base_sha,
    list_pr_comments,
    list_pull_requests_for_issue,
    mark_pull_request_ready,
    merge_pull_request,
    set_pull_request_base,
    update_pull_request_body,
)
from backend.infrastructure.process_runner import CommandResult, SubprocessRunner

_logger = logging.getLogger(__name__)

# Re-export data shapes for historical ``github_client`` imports.
__all__ = [
    "GhAuthStatus",
    "GitHubCliClient",
    "IssueSummary",
    "LabelConfig",
    "PullRequestContext",
    "PullRequestSummary",
    "sanitize_github_body",
]

# Number of attempts for transient GitHub CLI network failures.
_MAX_GH_RETRIES = 5

# GitHub CLI 重试使用指数退避并加入抖动。
_GH_RETRY_DELAY_SECONDS = 1.0
_GH_RETRY_BUDGET_SECONDS = 60

# 未单独指定超时的 gh 命令默认时限：网络卡死时不能让一条请求无限挂住整个 Issue。
_DEFAULT_GH_REQUEST_TIMEOUT_SECONDS = 120

# ``gh api rate_limit`` 的资源名与额度类型的对应关系（REST 在 GitHub 那边叫 ``core``）。
_RATE_LIMIT_RESOURCE_BY_KIND = {API_KIND_GRAPHQL: "graphql", API_KIND_REST: "core"}
# 读不到重置时间时的保守暂停时长。
_FALLBACK_RATE_LIMIT_PAUSE = timedelta(minutes=10)
# 已认证登录名的进程级缓存 TTL（避免 daemon 每轮轮询重复调用 gh auth status）。
_AUTH_LOGIN_CACHE_TTL_SECONDS = 600.0
_GITHUB_AUTH_LOGIN_CACHE: dict[str, tuple[float, str]] = {}

# ``gh api`` 里消耗下一个参数作为取值的选项；识别端点路径时要跳过它们。
_GH_API_VALUE_OPTIONS = frozenset(
    {
        "-X",
        "--method",
        "-f",
        "-F",
        "--field",
        "--raw-field",
        "-H",
        "--header",
        "-q",
        "--jq",
        "--input",
        "-t",
        "--template",
        "--cache",
        "--hostname",
    }
)
_REPO_PREFIX_PATTERN = re.compile(r"^repos/[^/]+/[^/]+(?:/|$)")
# 额度账本跨进程共享，只保留明确的端点模板，不写入私有仓库、账号或 ref。
_GH_API_OPERATION_PATTERNS = (
    (re.compile(r"^issues$"), "issues"),
    (re.compile(r"^issues/\d+$"), "issues/N"),
    (re.compile(r"^issues/\d+/(comments|labels|events)$"), r"issues/N/\1"),
    (re.compile(r"^issues/comments/\d+$"), "issues/comments/N"),
    (re.compile(r"^pulls$"), "pulls"),
    (re.compile(r"^pulls/\d+$"), "pulls/N"),
    (re.compile(r"^commits/[^/]+/(check-runs|status)$"), r"commits/COMMIT/\1"),
    (re.compile(r"^check-runs/\d+/annotations$"), "check-runs/N/annotations"),
    (re.compile(r"^collaborators/[^/]+/permission$"), "collaborators/USER/permission"),
    (re.compile(r"^compare/.+$"), "compare/REFS"),
)


def _retry_delay_for_attempt(attempt_number: int, retry_deadline: float) -> float:
    """计算不超过总 deadline 的指数退避时间。"""
    remaining_seconds = max(0.0, retry_deadline - time.monotonic())
    base_delay_seconds = min(_GH_RETRY_DELAY_SECONDS * (2 ** (attempt_number - 1)), 12.0)
    jittered_delay_seconds = base_delay_seconds * random.uniform(0.75, 1.25)
    return min(jittered_delay_seconds, remaining_seconds)


def _gh_operation_label(command: Sequence[str]) -> str:
    """把 ``gh`` 命令压成不含编号与仓库名的操作标签，用于用量账本聚合。

    ``gh issue create ...`` → ``issue create``；
    ``gh api -X GET repos/o/r/issues/12/comments`` → ``api GET issues/N/comments``。
    """
    if len(command) < 2 or command[0] != "gh":
        return "other"
    if command[1] != "api":
        return (
            " ".join(command[1:3])
            if len(command) > 2 and not command[2].startswith("-")
            else command[1]
        )
    method = "GET"
    endpoint = ""
    arguments = iter(command[2:])
    for argument in arguments:
        if argument in {"-X", "--method"}:
            method = next(arguments, "GET").upper()
        elif argument.startswith("--method="):
            method = argument.partition("=")[2].upper()
        elif argument.startswith("-X") and len(argument) > 2:
            method = argument[2:].upper()
        elif argument in _GH_API_VALUE_OPTIONS:
            next(arguments, None)
        elif not argument.startswith("-") and not endpoint:
            endpoint = argument
    endpoint = endpoint.split("?", 1)[0]
    repository_match = _REPO_PREFIX_PATTERN.match(endpoint)
    if repository_match:
        relative_endpoint = endpoint[repository_match.end() :]
        operation = "repository" if not relative_endpoint else "other"
        for pattern, replacement in _GH_API_OPERATION_PATTERNS:
            if pattern.fullmatch(relative_endpoint):
                operation = pattern.sub(replacement, relative_endpoint)
                break
    else:
        operation = endpoint if endpoint in {"graphql", "user", "rate_limit"} else "other"
    safe_method = method if method in {"GET", "POST", "PATCH", "PUT", "DELETE"} else "OTHER"
    return f"api {safe_method} {operation}"


def _owner_repo_from_remote_url(remote_url: str) -> str | None:
    """从 origin remote URL 提取 owner/repository，避免为 REST 路径调用 GraphQL。"""
    normalized_url = remote_url.strip()
    if not normalized_url:
        return None
    if "://" in normalized_url:
        remote_path = urlsplit(normalized_url).path
    elif "@" in normalized_url and ":" in normalized_url.split("@", 1)[1]:
        remote_path = normalized_url.split(":", 1)[1]
    else:
        remote_path = normalized_url
    path_parts = [part for part in remote_path.strip("/").removesuffix(".git").split("/") if part]
    if len(path_parts) < 2:
        return None
    return "/".join(path_parts[-2:])


def _normalize_owner_repo(value: object) -> str | None:
    """校验配置中的 GitHub 仓库名是否为 ``owner/name``。"""
    if not isinstance(value, str):
        return None
    owner_repo_parts = [part for part in value.strip().strip("/").split("/") if part]
    if len(owner_repo_parts) != 2:
        return None
    return "/".join(owner_repo_parts)


class GitHubCliClient(GitHubDeliveryReader):
    """Small wrapper around the GitHub CLI.

    Implements the ``IGitHubClient`` interface from
    ``backend.core.shared.interfaces.agent_runner`` via duck typing.
    """

    def __init__(
        self,
        repo_path: Path,
        process_runner: SubprocessRunner | None = None,
        api_budget: IGitHubApiBudget | None = None,
        *,
        recovery_store: IRunnerRecoveryStore | None = None,
        bypass_budget_pause: bool = False,
        request_timeout_seconds: int | None = None,
    ) -> None:
        """Create the client.

        Args:
            repo_path: Target repository path.
            process_runner: Optional process runner to use for gh commands.
            recovery_store: 严格操作账本；写操作必须先持久化意图再发送。
            api_budget: 跨进程共享的额度预算；省略时不记账也不受暂停闸门约束。
            bypass_budget_pause: 心跳续期等安全收尾请求继续计费，但忽略共享暂停闸门。
            request_timeout_seconds: 未单独指定超时的 gh 命令默认时限；省略时用
                ``_DEFAULT_GH_REQUEST_TIMEOUT_SECONDS``。
        """
        self.repo_path = repo_path
        self._runner = process_runner or SubprocessRunner()
        self.recovery_store = recovery_store
        self._api_budget = api_budget
        self._bypass_budget_pause = bypass_budget_pause
        self._request_timeout_seconds = (
            request_timeout_seconds
            if request_timeout_seconds is not None
            else _DEFAULT_GH_REQUEST_TIMEOUT_SECONDS
        )
        self._github_api_rate_limited: set[str] = set()
        self._owner_repo_cache: str | None = None

    # --- core invocation primitives -------------------------------------

    def _is_retryable_gh_error(self, exc: subprocess.CalledProcessError) -> bool:
        """Return True when a failed ``gh`` call looks like a transient network error."""
        combined_output = (exc.stdout or "") + "\n" + (exc.stderr or "")
        return any(pattern.search(combined_output) for pattern in _RETRYABLE_GH_ERROR_PATTERNS)

    @staticmethod
    def _github_api_kind(command: Sequence[str]) -> str | None:
        """按 GitHub CLI 命令识别它使用的 API 配额类型。"""
        if len(command) < 2 or command[0] != "gh":
            return None
        if command[1] == "api":
            uses_graphql_endpoint = any(
                token.lower() == "graphql" or token.lower().endswith("/graphql")
                for token in command[2:]
            )
            return "graphql" if uses_graphql_endpoint else "rest"
        if command[1] in {"issue", "pr", "repo", "search"}:
            return "graphql"
        if command[1] in {"label"}:
            return "rest"
        return None

    def _raise_if_rate_limited(self, output_text: str, command: Sequence[str]) -> None:
        """将 GitHub 明确报告的 API 限流转成用例层可识别的延期信号。"""
        if _GITHUB_API_RATE_LIMIT_PATTERN.search(output_text):
            api_kind = self._github_api_kind(command)
            if api_kind is not None:
                self._github_api_rate_limited.add(api_kind)
                self._note_budget_exhausted(api_kind)
            raise GitHubApiRateLimitError(
                "GitHub API rate limit exceeded; the Issue was deferred for a later poll."
            )

    @staticmethod
    def _raise_if_permission_denied(output_text: str, *, check: bool) -> None:
        """把明确的 401/403 与限流分开；非严格查询保留返回契约。"""
        if not check:
            return
        status_match = _GITHUB_AUTH_REJECTION_PATTERN.search(output_text)
        if status_match is None:
            return
        status_code = status_match.group(1) or status_match.group(2)
        raise GitHubApiPermissionError(
            f"GitHub API returned HTTP {status_code}; check authentication and repository permissions."
        )

    def _fetch_rate_limit_resources(self) -> dict[str, dict[str, object]]:
        """从额度端点与实际认证的 REST 路径交叉核对可用额度。"""
        from backend.infrastructure.github_quota import probe_resources

        return probe_resources(self._runner, self.repo_path, self._api_budget)

    def _note_budget_exhausted(self, api_kind: str) -> None:
        """限流时让所有进程暂停到真实重置时间；读不到时用保守的固定时长。"""
        if self._api_budget is None:
            return
        resume_at = datetime.now(UTC) + _FALLBACK_RATE_LIMIT_PAUSE
        resources = self._fetch_rate_limit_resources()
        resource = (resources or {}).get(_RATE_LIMIT_RESOURCE_BY_KIND.get(api_kind, ""))
        if isinstance(resource, dict) and isinstance(resource.get("reset"), int):
            resume_at = datetime.fromtimestamp(resource["reset"], tz=UTC)
        try:
            self._api_budget.record_rate_limited(api_kind, resume_at)
        except Exception:  # noqa: BLE001 - 限流预算是旁路记录，不能遮蔽 API 错误。
            _logger.warning("Could not record the %s rate-limit pause.", api_kind, exc_info=True)

    def _probe_budget_if_due(self) -> None:
        """每隔一段时间（跨进程合计）交叉探测一次额度，见底就提前整体暂停。"""
        if self._api_budget is None or not self._api_budget.probe_due():
            return
        resources = self._fetch_rate_limit_resources()
        if not resources:
            return
        for api_kind, resource_name in _RATE_LIMIT_RESOURCE_BY_KIND.items():
            resource = resources.get(resource_name)
            if not isinstance(resource, dict):
                continue
            remaining, limit, reset = (
                resource.get("remaining"),
                resource.get("limit"),
                resource.get("reset"),
            )
            if isinstance(remaining, int) and isinstance(limit, int) and isinstance(reset, int):
                self._api_budget.record_probe(
                    api_kind,
                    remaining=remaining,
                    limit=limit,
                    reset_at=datetime.fromtimestamp(reset, tz=UTC),
                )

    def _run_with_retry(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        check: bool = True,
        timeout: int | None = None,
        capture_output: bool = True,
        input_text: str | None = None,
        attempts: int = _MAX_GH_RETRIES,
    ) -> CommandResult:
        """执行 ``gh`` 命令，对瞬时网络错误有限重试并按 API 类型隔离限流。

        非幂等写入可通过 attempts=1 将重试交给能回读的调用方。

        GitHub 明确返回限流时立即抛出延期信号；GraphQL 配额耗尽不会阻断 REST 恢复请求。
        """

        api_kind = self._github_api_kind(command)
        if api_kind in self._github_api_rate_limited and not self._bypass_budget_pause:
            raise GitHubApiRateLimitError(
                "GitHub API rate limit was reached earlier in this pass; "
                f"remaining {api_kind} operations were deferred."
            )

        if self._api_budget is not None and api_kind is not None and not self._bypass_budget_pause:
            # 先探测再判断；探测结果可撤销过期的暂停标记。
            self._probe_budget_if_due()
            self._api_budget.ensure_available(api_kind)

        last_exc: subprocess.CalledProcessError | None = None
        retry_deadline = time.monotonic() + _GH_RETRY_BUDGET_SECONDS
        requested_attempts = max(1, min(attempts, _MAX_GH_RETRIES))
        for attempt in range(1, requested_attempts + 1):
            remaining_seconds = retry_deadline - time.monotonic()
            if remaining_seconds <= 0:
                break
            configured_timeout = timeout if timeout is not None else self._request_timeout_seconds
            effective_timeout = min(configured_timeout, max(1, int(remaining_seconds)))
            if self._api_budget is not None and api_kind is not None:
                self._api_budget.record_call(api_kind, _gh_operation_label(command))
            try:
                command_result = self._runner.run(
                    command,
                    cwd=cwd,
                    check=check,
                    timeout=effective_timeout,
                    capture_output=capture_output,
                    input_text=input_text,
                )
                if command_result.return_code != 0:
                    combined_output = (
                        (command_result.stdout or "") + "\n" + (command_result.stderr or "")
                    )
                    self._raise_if_rate_limited(combined_output, command)
                    self._raise_if_permission_denied(combined_output, check=check)
                    last_exc = subprocess.CalledProcessError(
                        command_result.return_code,
                        list(command),
                        output=command_result.stdout,
                        stderr=command_result.stderr,
                    )
                    if self._is_retryable_gh_error(last_exc):
                        if attempt >= requested_attempts or time.monotonic() >= retry_deadline:
                            if not check:
                                return command_result
                            failure_detail = (
                                command_result.stderr or command_result.stdout or str(last_exc)
                            ).strip()
                            raise GitHubApiUnavailableError(
                                "GitHub API remained unavailable after "
                                f"{attempts} attempts: {failure_detail}",
                                is_write=_github_command_write_hint(command),
                            ) from last_exc
                        retry_delay_seconds = _retry_delay_for_attempt(attempt, retry_deadline)
                        _logger.warning(
                            "GitHub CLI transient error (attempt %d/%d), retrying in %.1fs: %s",
                            attempt,
                            requested_attempts,
                            retry_delay_seconds,
                            command_result.stderr.strip()
                            if command_result.stderr
                            else command_result.stdout.strip(),
                        )
                        time.sleep(retry_delay_seconds)
                        continue
                return command_result
            except subprocess.TimeoutExpired as timeout_exc:
                # TimeoutExpired 统一转成带原因的失败，继续走重试与上层分类。
                exc = subprocess.CalledProcessError(
                    124,
                    list(command),
                    output=timeout_exc.output,
                    stderr=f"gh command operation timed out after {effective_timeout}s",
                )
                last_exc = exc
                if attempt >= requested_attempts or time.monotonic() >= retry_deadline:
                    if not check:
                        return CommandResult(
                            command=tuple(command),
                            return_code=124,
                            stdout=timeout_exc.output or "",
                            stderr=f"gh command operation timed out after {effective_timeout}s",
                        )
                    raise GitHubApiUnavailableError(
                        f"GitHub API connection timed out after {attempt} attempts: {exc.stderr}",
                        is_write=_github_command_write_hint(command),
                    ) from timeout_exc
                retry_delay_seconds = _retry_delay_for_attempt(attempt, retry_deadline)
                _logger.warning(
                    "GitHub CLI timed out (attempt %d/%d), retrying in %.1fs: %s",
                    attempt,
                    requested_attempts,
                    retry_delay_seconds,
                    _gh_operation_label(command),
                )
                time.sleep(retry_delay_seconds)
            except subprocess.CalledProcessError as exc:
                last_exc = exc
                combined_output = (exc.stdout or "") + "\n" + (exc.stderr or "")
                try:
                    self._raise_if_rate_limited(combined_output, command)
                except GitHubApiRateLimitError as rate_limit_exc:
                    raise rate_limit_exc from exc
                self._raise_if_permission_denied(combined_output, check=check)
                is_retryable = self._is_retryable_gh_error(exc)
                if not is_retryable:
                    raise
                if attempt >= requested_attempts or time.monotonic() >= retry_deadline:
                    if not check:
                        return CommandResult(
                            command=tuple(command),
                            return_code=exc.returncode,
                            stdout=exc.stdout or "",
                            stderr=exc.stderr or "",
                        )
                    failure_detail = (exc.stderr or exc.stdout or str(exc)).strip()
                    raise GitHubApiUnavailableError(
                        "GitHub API remained unavailable after "
                        f"{attempt} attempts: {failure_detail}",
                        is_write=_github_command_write_hint(command),
                    ) from exc
                retry_delay_seconds = _retry_delay_for_attempt(attempt, retry_deadline)
                _logger.warning(
                    "GitHub CLI transient error (attempt %d/%d), retrying in %.1fs: %s",
                    attempt,
                    requested_attempts,
                    retry_delay_seconds,
                    exc.stderr.strip() if exc.stderr else str(exc),
                )
                time.sleep(retry_delay_seconds)
        # 退避可能恰好耗尽总预算，导致循环顶部在下一次调用前退出。此时必须
        # 保留瞬时故障类型；否则上层会把它当成普通命令失败，丢失延期语义。
        if last_exc is not None and self._is_retryable_gh_error(last_exc):
            if not check:
                return CommandResult(
                    command=tuple(command),
                    return_code=last_exc.returncode,
                    stdout=last_exc.stdout or "",
                    stderr=last_exc.stderr or "",
                )
            failure_detail = (last_exc.stderr or last_exc.stdout or str(last_exc)).strip()
            raise GitHubApiUnavailableError(
                f"GitHub API retry budget expired before recovery: {failure_detail}",
                is_write=_github_command_write_hint(command),
            ) from last_exc
        if last_exc is not None:
            raise last_exc
        raise GitHubApiUnavailableError(
            "GitHub API retry budget expired before the request could be attempted.",
            is_write=_github_command_write_hint(command),
        )

    def _write_body_file(self, temp_dir: str, filename: str, body: str) -> Path:
        """清理 Markdown 正文并写入临时文件，供 GitHub CLI 文件字段读取。

        所有正文都经过 :func:`sanitize_github_body`，避免控制字符或超长内容触发 GitHub
        ``400 Bad Request`` 拒绝。
        """
        body_path = Path(temp_dir) / filename
        body_path.write_text(sanitize_github_body(body), encoding="utf-8")
        return body_path

    def _get_owner_repo(self) -> str:
        """从仓库配置或 Git remote 读取 ``owner/name`` 并缓存结果。"""
        if self._owner_repo_cache is not None:
            return self._owner_repo_cache

        owner_repo = self._get_owner_repo_from_repository_config()
        if owner_repo is None:
            owner_repo = self._get_owner_repo_from_git_remotes()
        if owner_repo is not None:
            self._owner_repo_cache = owner_repo
            return owner_repo
        raise RuntimeError(
            "Unable to determine repository owner/name: set "
            "[agent_runner.repository].github_repo in .kedacode.toml or add a GitHub remote."
        )

    def get_declared_github_repository(self) -> str | None:
        """只返回本地配置中明确声明的 GitHub 仓库。"""
        return self._get_owner_repo_from_repository_config()

    def bind_coordinated_repository(self, repository_slug: str) -> None:
        """将只读协调客户端的后续请求限定在已核对的仓库。"""
        declared_slug = self._get_owner_repo_from_repository_config()
        if declared_slug and declared_slug.casefold() != repository_slug.casefold():
            raise ValueError("Registered and local GitHub repository identities differ.")
        self._owner_repo_cache = repository_slug

    def _get_owner_repo_from_repository_config(self) -> str | None:
        """读取仓库级 KedaCode 配置中的 GitHub 仓库名。"""
        config_path = self.repo_path / ".kedacode.toml"
        try:
            raw_config = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            return None
        runner_config = raw_config.get("agent_runner")
        if not isinstance(runner_config, dict):
            return None
        repository_config = runner_config.get("repository")
        if not isinstance(repository_config, dict):
            return None
        return _normalize_owner_repo(repository_config.get("github_repo"))

    def _get_owner_repo_from_git_remotes(self) -> str | None:
        """从任意本地 Git remote 读取仓库名，兼容 remote 不叫 origin 的仓库。"""
        result = self._runner.run(
            ["git", "remote", "-v"],
            cwd=self.repo_path,
            check=False,
        )
        for remote_line in (result.stdout or "").splitlines():
            remote_fields = remote_line.split()
            if len(remote_fields) < 2:
                continue
            owner_repo = _owner_repo_from_remote_url(remote_fields[1])
            if owner_repo is not None:
                return owner_repo
        return None

    def _list_issue_label_names(self, issue_number: int) -> set[str]:
        """Convenience wrapper retained for backward compatibility."""
        return list_issue_label_names(self, issue_number)

    # --- auth + labels --------------------------------------------------

    def auth_rate_limit_wait(self) -> float:
        """仅在实际 REST 余量为零且重置时间可信时，返回启动等待秒数。"""
        from backend.infrastructure.github_quota import authenticated_core

        core = authenticated_core(self._runner, self.repo_path, self._api_budget)
        if not core or core["remaining"] != 0:
            return 0
        delay = core["reset"] - time.time()
        return delay + 2 if 0 < delay <= 3600 else 0

    def check_auth_status(self) -> GhAuthStatus:
        """Run ``gh auth status`` and parse the result.

        Returns:
            GhAuthStatus indicating whether the user is authenticated.
        """
        result = self._run_with_retry(
            ["gh", "auth", "status", "--hostname", "github.com"],
            cwd=self.repo_path,
            check=False,
        )
        combined_output = (result.stdout or "") + "\n" + (result.stderr or "")

        if "✓ Logged in" in combined_output:
            account: str | None = None
            for line in combined_output.splitlines():
                if "✓ Logged in" not in line:
                    continue
                for marker in (" account ", " as "):
                    if marker in line:
                        account = line.split(marker, 1)[1].strip().split()[0]
                        break
                if account:
                    break
            return GhAuthStatus(authenticated=True, account=account)

        failure_reason: str | None = None
        for line in combined_output.splitlines():
            stripped = line.strip()
            if stripped.startswith("X Failed to log in"):
                failure_reason = stripped
                break
            if "invalid" in stripped.lower() or "expired" in stripped.lower():
                failure_reason = stripped

        if not failure_reason:
            failure_reason = "GitHub CLI 认证失败"

        return GhAuthStatus(authenticated=False, failure_reason=failure_reason)

    def get_authenticated_login(self) -> str | None:
        """返回当前 ``gh`` 已登录的 GitHub 用户名（真实进程执行器按 10 分钟缓存）。"""
        cached_login = getattr(self, "_authenticated_login_cache", None)
        if isinstance(cached_login, str) and cached_login:
            return cached_login
        use_process_cache = type(self._runner) is SubprocessRunner
        now_monotonic = time.monotonic()
        if use_process_cache:
            cached_entry = _GITHUB_AUTH_LOGIN_CACHE.get("github.com")
            if cached_entry is not None and cached_entry[0] > now_monotonic:
                self._authenticated_login_cache = cached_entry[1]
                return cached_entry[1]
        auth_status = self.check_auth_status()
        if auth_status.authenticated and auth_status.account:
            account = auth_status.account.strip()
            if account:
                self._authenticated_login_cache = account
                if use_process_cache:
                    _GITHUB_AUTH_LOGIN_CACHE["github.com"] = (
                        now_monotonic + _AUTH_LOGIN_CACHE_TTL_SECONDS,
                        account,
                    )
                return account
        return None

    def sync_labels(
        self,
        labels: LabelConfig,
        agent_registry: dict[str, AgentSpec] | None = None,
    ) -> None:
        """Create or update standard labels."""
        sync_labels(self, labels, agent_registry)

    def sync_workflow_labels(self, label_names: Sequence[str]) -> None:
        """为当前仓库定义的工作流创建可供 Issue 绑定的标签。"""
        from backend.infrastructure.github_workflow_ops import sync_workflow_labels

        sync_workflow_labels(self, label_names)

    # --- issue delegations ---------------------------------------------

    def list_ready_issues(self, ready_label: str, limit: int) -> list[IssueSummary]:
        """列出带就绪标签的未关闭 Issue。

        Args:
            ready_label: 表示就绪状态的标签名。
            limit: 最多返回的 Issue 数量。

        Returns:
            匹配标签的 Issue 摘要。
        """
        return list_ready_issues(self, ready_label, limit)

    def list_rework_prd_issues(self, rework_prd_label: str, limit: int) -> list[IssueSummary]:
        """列出带 rework-prd 标签的未关闭 Issue。

        Args:
            rework_prd_label: 表示 PRD 需要返工的标签名。
            limit: 最多返回的 Issue 数量。

        Returns:
            匹配标签的 Issue 摘要。
        """
        return list_rework_prd_issues(self, rework_prd_label, limit)

    def list_review_candidate_issues(self, labels: Sequence[str], limit: int) -> list[IssueSummary]:
        """列出带任一给定标签的未关闭 Issue。

        Args:
            labels: 用于筛选候选 Issue 的标签集合。
            limit: 最多返回的 Issue 数量。

        Returns:
            匹配任一标签的 Issue 摘要。
        """
        return list_review_candidate_issues(self, labels, limit)

    def list_issues_by_label(
        self, label: str | None, limit: int, state: str = "all"
    ) -> list[IssueSummary]:
        """按标签读取指定状态的 Issue。

        Args:
            label: 筛选用标签；为 ``None`` 时不按标签过滤。
            limit: 最多返回的 Issue 数量。
            state: GitHub Issue 状态筛选值。

        Returns:
            匹配标签和状态的 Issue 摘要。
        """
        return list_issues_by_label(self, label, limit, state)

    def list_repository_items(self, *, state: str = "open") -> list[IssueSummary]:
        """完整列出仓库的 Issue 与 PR，保留每个条目的正文和状态。

        Args:
            state: GitHub 项目状态筛选值。

        Returns:
            仓库中符合状态筛选的 Issue 与 PR 摘要。
        """
        return list_repository_items(self, state=state)

    def get_issue(self, issue_number: int) -> IssueSummary:
        """读取指定编号的 Issue 摘要。

        Args:
            issue_number: GitHub Issue 编号。

        Returns:
            指定 Issue 的摘要。
        """
        return get_issue(self, issue_number)

    def edit_issue_labels(
        self,
        issue_number: int,
        *,
        add: Sequence[str] = (),
        remove: Sequence[str] = (),
    ) -> None:
        """添加或移除 Issue 标签。

        Args:
            issue_number: GitHub Issue 编号。
            add: 要添加的标签名。
            remove: 要移除的标签名。

        Returns:
            无返回值。
        """
        edit_issue_labels(self, issue_number, add=add, remove=remove)

    def get_issue_label_actor_permission(
        self, issue_number: int, label_name: str
    ) -> tuple[str, str] | None:
        """核实当前工作流标签最近一次添加者及其仓库写权限。"""
        from backend.infrastructure.github_workflow_ops import (
            get_issue_label_actor_permission,
        )

        return get_issue_label_actor_permission(self, issue_number, label_name)

    def comment_issue(self, issue_number: int, body: str) -> None:
        """向 Issue 发布 Markdown 评论。

        Args:
            issue_number: GitHub Issue 编号。
            body: 评论正文。

        Returns:
            无返回值。
        """
        comment_issue(self, issue_number, body)

    def edit_issue_body(self, issue_number: int, body: str) -> None:
        """替换 Issue 正文。

        Args:
            issue_number: GitHub Issue 编号。
            body: 要设置的完整 Issue 正文。

        Returns:
            无返回值。
        """
        edit_issue_body(self, issue_number, body)

    def presence_creation_lock(self) -> AbstractContextManager[None]:
        """按 GitHub 仓库名锁定本机的状态板初始化。"""
        repo_slug = self._get_owner_repo().lower()
        return file_lock(state_home() / "presence-locks" / f"{repo_slug}.lock")

    @contextmanager
    def issue_supervision_lock(self, issue_number: int) -> Iterator[bool]:
        """按 GitHub 仓库和 Issue 编号争用本机监督权。

        Args:
            issue_number: 目标 Issue 编号。

        Yields:
            取得锁时为 True，已有持有者时为 False。
        """
        repo_slug = self._get_owner_repo().lower()
        lock_path = state_home() / "supervision-locks" / repo_slug / f"{issue_number}.lock"
        with ExitStack() as lock_stack:
            try:
                lock_stack.enter_context(file_lock(lock_path, timeout_seconds=0))
            except TimeoutError:
                yield False
                return
            yield True

    def close_issue(self, issue_number: int) -> None:
        """通过 GitHub REST API 关闭指定 Issue。"""
        owner_repo = self._get_owner_repo()
        endpoint = f"repos/{owner_repo}/issues/{issue_number}"
        command = ["gh", "api", "-X", "PATCH", endpoint, "-f", "state=closed"]

        send_close_issue = partial(send_github_write_command, self, command)

        def reconcile_closed_issue() -> str | None:
            issue = get_issue(self, issue_number)
            return f"issue:{issue_number}" if issue.state == "closed" else None

        if self.recovery_store is None:
            send_close_issue()
            return
        execute_journaled_write(
            recovery_store=self.recovery_store,
            intent=build_operation_intent(
                repository_id=owner_repo,
                issue_number=issue_number,
                operation_kind="issue_close",
                target=endpoint,
                payload_text="state=closed",
            ),
            send=send_close_issue,
            reconcile=reconcile_closed_issue,
        )

    def create_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """创建 GitHub Issue 并返回其 URL。

        Args:
            title: Issue 标题。
            body: Issue 正文。
            labels: 创建时附加的标签名。

        Returns:
            新建 Issue 的 URL。
        """
        return create_issue(self, title=title, body=body, labels=labels)

    def list_issue_comments(self, issue_number: int, *, require_success: bool = False) -> list[str]:
        """读取 Issue 评论的非空正文，默认按尽力读取处理失败。

        Args:
            issue_number: GitHub Issue 编号。
            require_success: 是否要求 GitHub 查询成功。

        Returns:
            Issue 中非空的评论正文。
        """
        return list_issue_comments(self, issue_number, require_success=require_success)

    def list_issue_comment_entries(
        self,
        issue_number: int,
        *,
        trusted_only: bool = False,
        body_contains: str | None = None,
        require_success: bool = False,
    ) -> list[tuple[int, str]]:
        """读取评论，可按正文过滤并只保留可管理 Issue 的作者。

        Args:
            issue_number: Issue 编号。
            trusted_only: 是否核验当前作者或当前仓库 triage 及以上权限。
            body_contains: 可选正文子串过滤，避免对无关作者查询权限。

        Returns:
            评论 ID 与正文条目。

        Raises:
            RuntimeError: 可信模式无法确认读取结果或作者权限。
        """
        return list_issue_comment_entries(
            self,
            issue_number,
            trusted_only=trusted_only,
            body_contains=body_contains,
            require_success=require_success,
        )

    def list_issue_comment_records(
        self,
        issue_number: int,
        *,
        trusted_only: bool = False,
        body_contains: str | None = None,
        require_success: bool = False,
    ):
        """读取评论及服务端更新时间和作者。"""
        return list_issue_comment_records(
            self,
            issue_number,
            trusted_only=trusted_only,
            body_contains=body_contains,
            require_success=require_success,
        )

    def edit_issue_comment(self, comment_id: int, body: str) -> None:
        """修改一条已有的 Issue 评论。

        Args:
            comment_id: 要修改的 GitHub 评论编号。
            body: 要设置的完整评论正文。

        Returns:
            无返回值。
        """
        edit_issue_comment(self, comment_id, body)

    def delete_issue_comment(self, comment_id: int) -> None:
        """删除一条 Issue 评论。

        Args:
            comment_id: 要删除的 GitHub 评论编号。

        Returns:
            无返回值。
        """
        delete_issue_comment(self, comment_id)

    # --- PR delegations -------------------------------------------------

    def create_draft_pr(
        self,
        *,
        title: str,
        body: str,
        base_branch: str,
        cwd: Path,
        issue_number: int = 0,
    ) -> str:
        """基于当前分支创建 Draft PR 并返回其 URL。

        Args:
            title: PR 标题。
            body: PR 正文。
            base_branch: PR 目标分支。
            cwd: 执行 GitHub CLI 的仓库工作目录。
            issue_number: 关联的 Issue 编号；批次级 PR 可省略。

        Returns:
            新建 Draft PR 的 URL。
        """
        return create_draft_pr(
            self,
            title=title,
            body=body,
            base_branch=base_branch,
            cwd=cwd,
            issue_number=issue_number,
        )

    def get_pull_request_context(
        self, branch: str, *, require_success: bool = False
    ) -> PullRequestContext | None:
        """读取 PR 上下文，可选要求权威成功查询才返回不存在。

        Args:
            branch: 远端 head 分支。
            require_success: 是否拒绝查询失败和身份不完整的返回结构。

        Returns:
            开放 PR 上下文；没有 PR 时为 None。

        Raises:
            RuntimeError: 严格查询无法证明 PR 状态。
        """
        return get_pull_request_context(self, branch, require_success=require_success)

    def get_pull_request_monitor_state(self, pr_number: int) -> dict:
        """用一次 REST 请求读取看板需要的 PR 字段。"""
        return get_pull_request_monitor_state(self, pr_number)

    def get_coordinated_merge_metadata(self, pr_number: int) -> dict:
        """只读获取协调预览所需的远端身份与资格信息。"""
        from backend.infrastructure.github_pr_ops import get_coordinated_merge_metadata

        return get_coordinated_merge_metadata(self, pr_number)

    def get_pull_request_context_by_number(
        self, pr_number: int, *, require_success: bool = False
    ) -> PullRequestContext | None:
        """按编号读取开放或已关闭 PR 的上下文。"""
        return get_pull_request_context_by_number(self, pr_number, require_success=require_success)

    def comment_pr(self, pr_number: int, body: str) -> None:
        """向 PR 发布 Markdown 评论。

        Args:
            pr_number: GitHub PR 编号。
            body: 评论正文。

        Returns:
            无返回值。
        """
        comment_pr(self, pr_number, body)

    def update_pull_request_body(self, pr_number: int, body: str) -> None:
        """替换 PR 的描述正文。

        Args:
            pr_number: GitHub PR 编号。
            body: 要设置的完整 PR 正文。

        Returns:
            无返回值。
        """
        update_pull_request_body(self, pr_number, body)

    def set_pull_request_base(self, pr_number: int, base_branch: str) -> None:
        """修改 PR 的目标分支。

        Args:
            pr_number: GitHub PR 编号。
            base_branch: 新的目标分支名。

        Returns:
            无返回值。
        """
        set_pull_request_base(self, pr_number, base_branch)

    def mark_pull_request_ready(self, pr_number: int) -> None:
        """将 Draft PR 转为可审阅状态。"""
        mark_pull_request_ready(self, pr_number)

    def merge_pull_request(
        self, pr_number: int, *, method: str = "squash", expected_head: str | None = None
    ) -> None:
        """按指定方式（默认 squash）合并 PR。

        Args:
            pr_number: GitHub PR 编号。
            method: GitHub 支持的合并方式。
            expected_head: 可选的已复验提交，远端漂移时拒绝合并。

        Returns:
            无返回值。
        """
        merge_pull_request(self, pr_number, method=method, expected_head=expected_head)

    def close_pull_request(self, pr_number: int, *, comment: str | None = None) -> None:
        """关闭 PR，并可选地留下取代说明。"""
        close_pull_request(self, pr_number, comment=comment)

    def list_pr_comments(self, pr_number: int) -> list[str]:
        """读取 PR 对话区中的评论正文。

        Args:
            pr_number: GitHub PR 编号。

        Returns:
            PR 中非空的评论正文。
        """
        return list_pr_comments(self, pr_number)

    def find_open_pr_by_head(self, branch: str, *, require_success: bool = False) -> str | None:
        """若分支存在开放 PR，则返回其 URL。

        Args:
            branch: 远端 head 分支名。
            require_success: 是否要求查询成功。

        Returns:
            开放 PR 的 URL；没有匹配 PR 时返回 ``None``。
        """
        return find_open_pr_by_head(self, branch, require_success=require_success)

    def find_merged_pr_by_head(self, branch: str, *, require_success: bool = False) -> str | None:
        """若分支存在已合并 PR，则返回其 URL。

        Args:
            branch: 远端 head 分支名。
            require_success: 是否要求查询成功。

        Returns:
            已合并 PR 的 URL；没有匹配 PR 时返回 ``None``。
        """
        return find_merged_pr_by_head(self, branch, require_success=require_success)

    def get_remote_base_sha(self, remote: str, base_branch: str) -> str:
        """返回远端基线分支当前的提交 SHA。

        Args:
            remote: Git 远端名称。
            base_branch: 基线分支名。

        Returns:
            远端基线分支对应的提交 SHA。
        """
        return get_remote_base_sha(self, remote, base_branch)

    def list_pull_requests_for_issue(
        self, repo: str, issue_number: int
    ) -> list[PullRequestSummary]:
        """列出引用或关闭指定 Issue 的 PR。

        Args:
            repo: GitHub 仓库标识，格式为 ``owner/name``。
            issue_number: GitHub Issue 编号。

        Returns:
            正文引用或关闭该 Issue 的 PR 摘要。
        """
        return list_pull_requests_for_issue(self, repo, issue_number)
