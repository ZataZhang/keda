"""仅在主分支推送与已验证的同仓 PR 完全对应时复用检查。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Any


def _api(endpoint: str) -> Any:
    """读取本仓库的 Actions 或 PR 证据，重定向时不转发令牌。"""
    root = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}"
    request = urllib.request.Request(
        f"{root}/{endpoint}", headers={"Accept": "application/vnd.github+json"}
    )
    request.add_unredirected_header("Authorization", f"Bearer {os.environ['GH_TOKEN']}")
    with urllib.request.urlopen(request, timeout=8) as response:
        return json.load(response)


def _matching_run(merge_sha: str, base_sha: str, tree_sha: str) -> int | None:
    repository = os.environ["GITHUB_REPOSITORY"]
    merged = [
        pr
        for pr in _api(f"commits/{merge_sha}/pulls")
        if pr["merged_at"]
        and pr["merge_commit_sha"] == merge_sha
        and pr["base"]["ref"] == "main"
        and pr["head"]["repo"]["full_name"] == repository
    ]
    if len(merged) != 1:
        return None
    pr = merged[0]
    head = pr["head"]["sha"]
    if _api(f"git/commits/{head}")["tree"]["sha"] != tree_sha:
        return None
    # PR 触发时的基线写入不可变的运行标题，不使用合并后可能已移动的分支名。
    title = f"CI PR #{pr['number']} base {base_sha}"
    runs = _api(f"actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}&per_page=100")
    if runs["total_count"] != len(runs["workflow_runs"]):
        return None
    candidates = [
        run
        for run in runs["workflow_runs"]
        if run["head_sha"] == head
        and run["display_title"] == title
        and run["head_repository"]["full_name"] == repository
        and run["event"] == "pull_request"
    ]
    if not candidates:
        return None
    latest = max(candidates, key=lambda run: run["id"])
    if latest["conclusion"] != "success" or latest["updated_at"] >= pr["merged_at"]:
        return None
    return int(latest["id"])


def verified_run(required_jobs: set[str]) -> int | None:
    """核对推送边界、文件树和所有必需任务，证据不完整时执行原检查。

    Args:
        required_jobs: 必须在同一次 PR 运行中成功的任务名。

    Returns:
        可复用的运行编号，无法确认时返回空值。
    """
    if os.getenv("GITHUB_EVENT_NAME") != "push" or os.getenv("GITHUB_REF") != "refs/heads/main":
        return None
    try:
        sha, tree, parent = subprocess.check_output(
            ["git", "rev-parse", "HEAD", "HEAD^{tree}", "HEAD^1"], encoding="utf-8"
        ).splitlines()
        if (
            not required_jobs
            or sha != os.environ["GITHUB_SHA"]
            or parent != os.environ["PUSH_BEFORE_SHA"]
        ):
            return None
        run_id = _matching_run(sha, parent, tree)
        if not run_id:
            return None
        report = _api(f"actions/runs/{run_id}/jobs?per_page=100")
        jobs = report["jobs"]
        if report["total_count"] != len(jobs):
            return None
        for name in required_jobs:
            if [job["conclusion"] for job in jobs if job["name"] == name] != ["success"]:
                return None
        return run_id
    except (
        OSError,
        HTTPException,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
        ValueError,
    ) as error:
        print(f"::warning::Cannot verify PR checks ({type(error).__name__}). Running CI.")
        return None


if __name__ == "__main__":
    verified = verified_run(set(sys.argv[1:]))
    if verified:
        print(f"Reusing PR checks from run {verified}")
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
            print("verified=true", file=output)
        with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
            repo = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}"
            repo = f"{repo}"
            url = f"{repo}/actions/runs/{verified}"
            print(f"Verified matching tree and base. Reused [PR checks]({url}).", file=summary)
    else:
        print("No matching PR evidence. Running CI.")
