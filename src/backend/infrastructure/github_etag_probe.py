"""基于 GitHub REST ``If-None-Match``（ETag）的轻量变更探针。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence


def _parse_http_status_and_etag(raw_headers: str) -> tuple[int | None, str | None]:
    """从 ``gh api -i`` 输出的响应头中解析 HTTP 状态码与 ETag。"""
    status_code: int | None = None
    etag: str | None = None
    for line in raw_headers.splitlines():
        stripped = line.strip()
        if not stripped:
            break
        if stripped.startswith("HTTP/"):
            parts = stripped.split()
            if len(parts) >= 2 and parts[1].isdigit():
                status_code = int(parts[1])
        elif stripped.lower().startswith("etag:"):
            etag = stripped.split(":", 1)[1].strip() or None
    return status_code, etag


def probe_github_etag(
    endpoint: str,
    *,
    etag: str | None = None,
    command_runner: Callable[[Sequence[str]], tuple[int, str, str]] | None = None,
) -> tuple[bool, str | None]:
    """对任意支持条件请求的 GitHub REST 端点发起带 ``If-None-Match`` 的请求。

    ``304 Not Modified`` 不消耗限流配额。``gh api`` 对 304 会输出响应头且不带
    ETag，因此未变化时沿用调用方传入的旧 ETag。

    Args:
        endpoint: 相对 ``https://api.github.com`` 的端点路径，如
            ``repos/owner/repo/issues/1``。
        etag: 上次缓存的 ETag；缺省时执行普通读取并记录新 ETag。
        command_runner: 可选命令执行器，便于单元测试注入。

    Returns:
        ``(is_modified, new_etag)``。

    Raises:
        RuntimeError: ``gh api`` 调用失败或返回非 200/304 状态码。
    """
    command = ["gh", "api", "-i", endpoint]
    if etag:
        command.extend(["-H", f"If-None-Match: {etag}"])

    if command_runner is not None:
        returncode, stdout, stderr = command_runner(command)
    else:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
            timeout=15,
        )
        returncode, stdout, stderr = completed.returncode, completed.stdout, completed.stderr

    status_code, parsed_etag = _parse_http_status_and_etag(stdout)
    if status_code == 304:
        return False, parsed_etag or etag
    if returncode == 0 and status_code == 200:
        return True, parsed_etag or etag
    raise RuntimeError(
        f"GitHub ETag probe failed for {endpoint} "
        f"(status={status_code}, rc={returncode}): {stderr.strip()}"
    )


def probe_github_issue_etag(
    repo_slug: str,
    issue_number: int,
    *,
    etag: str | None = None,
    command_runner: Callable[[Sequence[str]], tuple[int, str, str]] | None = None,
) -> tuple[bool, str | None]:
    """对单条 GitHub Issue 发起条件请求，见 :func:`probe_github_etag`。"""
    return probe_github_etag(
        f"repos/{repo_slug}/issues/{issue_number}",
        etag=etag,
        command_runner=command_runner,
    )
