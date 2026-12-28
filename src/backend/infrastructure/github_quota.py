"""从 GitHub 额度端点和实际 REST 响应头读取预算，不记录账号正文。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from backend.core.shared.interfaces.github_api_budget import API_KIND_REST, IGitHubApiBudget
from backend.infrastructure.process_runner import SubprocessRunner

_TIMEOUT = 15


def _core_headers(headers: str) -> dict[str, int] | None:
    """只接受完整的 core 配额，忽略搜索额度、错误页和损坏的重置时间。"""
    fields = {
        key.strip().lower(): value.strip()
        for line in headers.splitlines()
        for key, sep, value in [line.partition(":")]
        if sep and key.lower().startswith("x-ratelimit-")
    }
    if fields.get("x-ratelimit-resource") != "core":
        return None
    try:
        remaining, limit, reset = (
            int(fields[f"x-ratelimit-{name}"]) for name in ("remaining", "limit", "reset")
        )
    except (ValueError, KeyError):
        return None
    if not (0 <= remaining <= limit and limit > 0 and 0 < reset < 253402300800):
        return None
    return {"remaining": remaining, "limit": limit, "reset": reset}


def authenticated_core(
    runner: SubprocessRunner, repo_path: Path, budget: IGitHubApiBudget | None
) -> dict[str, int] | None:
    """只读取认证用户请求的额度头，拒绝将登录错误当成限流。"""
    try:
        if budget is not None:
            budget.record_call(API_KIND_REST, "api GET user (quota)")
        response = runner.run(
            ["gh", "api", "--include", "--silent", "user"],
            cwd=repo_path,
            check=False,
            timeout=_TIMEOUT,
        )
        # 403 也携带有效的限流头。--silent 防止把用户资料带入日志。
        headers = response.stdout or ""
        if response.return_code and not any(
            line.startswith("HTTP/") and line.split()[1:2] in (["403"], ["429"])
            for line in headers.splitlines()
        ):
            return None
        return _core_headers(headers)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def probe_resources(
    runner: SubprocessRunner, repo_path: Path, budget: IGitHubApiBudget | None
) -> dict[str, dict[str, object]]:
    """每个共享探测周期使用一次只返回头部的认证请求，保留更低的 REST 余量。"""
    resources = {}
    try:
        probe = runner.run(
            ["gh", "api", "rate_limit"], cwd=repo_path, check=False, timeout=_TIMEOUT
        )
        if probe.return_code == 0:
            payload = json.loads(probe.stdout or "{}")
            if isinstance(payload, dict) and isinstance(payload.get("resources"), dict):
                resources = payload["resources"]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    actual = authenticated_core(runner, repo_path, budget)
    reported = resources.get("core")
    remaining = reported.get("remaining") if isinstance(reported, dict) else None
    if actual and (not isinstance(remaining, int) or actual["remaining"] <= remaining):
        resources["core"] = actual
    return resources
