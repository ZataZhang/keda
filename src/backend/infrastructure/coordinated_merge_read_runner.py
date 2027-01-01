"""限制协调预览中的 GitHub CLI 调用只能读取 github.com。"""

from __future__ import annotations

import re
import json
import subprocess
from collections.abc import Sequence
from dataclasses import replace
from hashlib import sha256
from typing import Any

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.interfaces.coordinated_merge_authority import (
    unique_coordination_json_object,
)
from backend.core.shared.models.agent_runner import CommandResult
from backend.infrastructure.github_helpers import (
    _GITHUB_API_RATE_LIMIT_PATTERN,
    _GITHUB_AUTH_REJECTION_PATTERN,
    _RETRYABLE_GH_ERROR_PATTERNS,
)
from backend.infrastructure.github_delivery import _QUERY as _DELIVERY_QUERY
from backend.infrastructure.github_delivery import _BRANCH_TIP_QUERY, _TAG_OBJECT_QUERY
from backend.infrastructure.github_quota import _core_headers

# 只允许审过的查询版本；上游查询变化后需重新核对预览的只读边界。
_DELIVERY_QUERY_DIGEST = "8d03699c0918343b16ff3903805b8252df79133c90a347eddddffe401b2655be"
_TAG_OBJECT_QUERY_DIGEST = "347517f9ebec6fd5a49d597c681d719785102e5d099a5ea25bfda9e957e5a7d2"
_BRANCH_TIP_QUERY_DIGEST = "288c3c11f3841e25ba344cf1f1932a34695406262522fd5fff21fedfe1073e96"


def _fixed_delivery_query(argv: list[str], payload: object) -> bool:
    """仅接受内置交付快照查询，不开放任意 GraphQL 或外部探针。"""
    if argv != ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"]:
        return False
    if not isinstance(payload, str) or len(payload) > 32768:
        return False
    try:
        envelope = json.loads(payload, object_pairs_hook=unique_coordination_json_object)
    except (ValueError, TypeError):
        return False
    if not isinstance(envelope, dict) or set(envelope) != {"query", "variables"}:
        return False
    variables = envelope["variables"]
    if not isinstance(variables, dict):
        return False
    query = envelope["query"]
    if (
        query == _TAG_OBJECT_QUERY
        and sha256(_TAG_OBJECT_QUERY.encode("utf-8")).hexdigest() == _TAG_OBJECT_QUERY_DIGEST
        and set(variables) == {"id", "oid"}
    ):
        return bool(
            isinstance(variables["id"], str)
            and re.fullmatch(r"[A-Za-z0-9_+/=-]{1,256}", variables["id"])
            and isinstance(variables["oid"], str)
            and re.fullmatch(r"[0-9a-f]{40}", variables["oid"])
        )
    if (
        query == _BRANCH_TIP_QUERY
        and sha256(_BRANCH_TIP_QUERY.encode("utf-8")).hexdigest() == _BRANCH_TIP_QUERY_DIGEST
        and set(variables) == {"id", "ref"}
    ):
        ref = variables["ref"]
        return bool(
            isinstance(variables["id"], str)
            and re.fullmatch(r"[A-Za-z0-9_+/=-]{1,256}", variables["id"])
            and isinstance(ref, str)
            and ref.startswith("refs/heads/")
            and 11 < len(ref) <= 256
            and all(character.isprintable() and not character.isspace() for character in ref)
            and ".." not in ref
            and "//" not in ref
            and "@{" not in ref
        )
    if (
        sha256(_DELIVERY_QUERY.encode("utf-8")).hexdigest() != _DELIVERY_QUERY_DIGEST
        or query != _DELIVERY_QUERY
    ):
        return False
    if set(variables) != {"id", "number", "tag", "ref", "published", "tagged"}:
        return False
    node_id = variables["id"]
    tag = variables["tag"]
    tag_valid = (
        isinstance(tag, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./+-]{0,127}", tag) is not None
        and variables["ref"] == f"refs/tags/{tag}"
        and variables["tagged"] is True
        and type(variables["published"]) is bool
    )
    return bool(
        isinstance(node_id, str)
        and re.fullmatch(r"[A-Za-z0-9_+/=-]{1,256}", node_id)
        and type(variables["number"]) is int
        and 0 < variables["number"] <= 2_147_483_647
        and (
            tag_valid
            or (
                tag == ""
                and variables["ref"] == "refs/tags/"
                and variables["published"] is False
                and variables["tagged"] is False
            )
        )
    )


def _safe_error(diagnostic: str) -> str:
    """保留请求失败分类，不把远端回显的私有身份写入共享日志。"""
    if _GITHUB_API_RATE_LIMIT_PATTERN.search(diagnostic):
        return "HTTP 429 GitHub API rate limit exceeded"
    auth_failure = _GITHUB_AUTH_REJECTION_PATTERN.search(diagnostic)
    if auth_failure:
        return f"HTTP {auth_failure.group(1) or auth_failure.group(2)} GitHub API access denied"
    server_failure = re.search(
        r"\b(?:500 Internal Server Error|502 Bad Gateway|503 Service Unavailable|504 Gateway Timeout)\b",
        diagnostic,
        re.IGNORECASE,
    )
    if server_failure:
        return f"HTTP {server_failure.group(0)}"
    if re.search(r"timeout|timed out", diagnostic, re.IGNORECASE):
        return "GitHub API connection timed out"
    if any(pattern.search(diagnostic) for pattern in _RETRYABLE_GH_ERROR_PATTERNS):
        return "GitHub API temporary read failure"
    return "GitHub API request failed"


def _safe_quota_headers(argv: list[str], stdout: str) -> str:
    """只为认证额度探针保留状态与已验证的数字头，不保留正文。"""
    if argv != ["gh", "api", "--include", "--silent", "user", "--hostname", "github.com"]:
        return ""
    status = next(
        (
            line.split()[1]
            for line in reversed(stdout.splitlines())
            if line.startswith("HTTP/") and line.split()[1:2] in (["403"], ["429"])
        ),
        "",
    )
    quota = _core_headers(stdout) if status else None
    if quota is None:
        return ""
    return (
        f"HTTP/1.1 {status}\nx-ratelimit-resource: core\n"
        f"x-ratelimit-remaining: {quota['remaining']}\n"
        f"x-ratelimit-limit: {quota['limit']}\n"
        f"x-ratelimit-reset: {quota['reset']}\n"
    )


class CoordinatedMergeReadRunner:
    """对既有进程端口增加仅限 GitHub.com 的只读 gh 边界。"""

    def __init__(self, runner: IProcessRunner) -> None:
        """保存底层进程端口。"""
        self._runner = runner

    def run(self, command: Sequence[str], **kwargs: Any) -> CommandResult:
        """校验 gh 请求方法和主机，再委托实际进程端口。"""
        argv = list(command)
        if not argv or argv[0] != "gh":
            raise ValueError("Coordinated preview only permits GitHub API reads.")
        if len(argv) < 3 or argv[1] != "api":
            raise ValueError("Coordinated preview only permits GitHub API reads.")
        if any(token.casefold().startswith(("https://", "http://", "//")) for token in argv[2:]):
            raise ValueError("Coordinated preview does not permit absolute API URLs.")
        hostnames = []
        for index, token in enumerate(argv):
            if token == "--hostname":
                hostnames.append(argv[index + 1] if index + 1 < len(argv) else "")
            elif token.startswith("--hostname="):
                hostnames.append(token.partition("=")[2])
        if any(hostname.casefold() != "github.com" for hostname in hostnames):
            raise ValueError("Coordinated preview only permits github.com.")
        if not hostnames:
            argv.extend(["--hostname", "github.com"])

        delivery_query = _fixed_delivery_query(argv, kwargs.get("input_text"))

        explicit_methods = []
        for index, token in enumerate(argv):
            if token in ("-X", "--method"):
                explicit_methods.append(argv[index + 1].upper() if index + 1 < len(argv) else "")
            elif token.startswith("--method="):
                explicit_methods.append(token.partition("=")[2].upper())
            elif token.startswith("-X") and len(token) > 2:
                explicit_methods.append(token[2:].upper())
        if (
            not delivery_query
            and (
                any(
                    token.lstrip("/").partition("?")[0].casefold() == "graphql"
                    for token in argv[2:]
                )
                or kwargs.get("input_text") is not None
                or any(method != "GET" for method in explicit_methods)
                or any(token == "--input" or token.startswith("--input=") for token in argv)
                # 自定义头可覆盖 Host 或请求方法，verbose 也会打印请求内容。
                or any(
                    token in {"-H", "--header", "--verbose"}
                    or token.startswith(("-H", "--header="))
                    for token in argv[2:]
                )
                # gh 的 typed field 可从文件或 stdin 读取内容并附到查询参数。
                or any(
                    "=@" in token
                    and (index > 0 and argv[index - 1] in {"-F", "--field"})
                    or token.startswith(("-F", "--field="))
                    and "=@" in token
                    for index, token in enumerate(argv)
                )
                or (
                    not explicit_methods
                    and any(
                        token in ("-f", "-F", "--field", "--raw-field")
                        or token.startswith(("--field=", "--raw-field="))
                        or (token.startswith(("-f", "-F")) and len(token) > 2)
                        for token in argv
                    )
                )
            )
        ):
            raise ValueError("Coordinated preview only permits GET requests.")
        try:
            completed = self._runner.run(argv, **kwargs)
        except subprocess.CalledProcessError as exc:
            diagnostic = f"{exc.stdout or ''}\n{exc.stderr or ''}"
            raise subprocess.CalledProcessError(
                exc.returncode, ["gh", "api"], output="", stderr=_safe_error(diagnostic)
            ) from None
        except subprocess.TimeoutExpired as exc:
            raise subprocess.TimeoutExpired(
                ["gh", "api"], exc.timeout, output="", stderr=""
            ) from None
        if completed.return_code:
            diagnostic = f"{completed.stdout or ''}\n{completed.stderr or ''}"
            return replace(
                completed,
                command=("gh", "api"),
                stdout=_safe_quota_headers(argv, completed.stdout or ""),
                stderr=_safe_error(diagnostic),
            )
        return completed
