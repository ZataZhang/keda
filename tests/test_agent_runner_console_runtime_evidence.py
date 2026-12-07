"""Agent Runner Console 对 verifier 前人审证据的发现测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.api.routes import agent_runner_console_runtime as runtime_route
from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus
from backend.core.use_cases.agent_runner_evidence_branch import BranchListingResult
from backend.core.use_cases.agent_runner_evidence_media import EvidenceMedia


def test_runtime_summary_uses_cached_evidence_listing_and_requests_refresh_for_pr(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """任务摘要只查缓存索引，并合并每仓库的后台刷新需求。"""
    branch_lookup_arguments: list[tuple[bool, bool]] = []

    monkeypatch.setattr(runtime_route, "find_evidence_media", lambda *_args: EvidenceMedia())

    def list_branches(
        _repo_path: Path,
        *,
        refresh: bool = False,
        use_cache_only: bool = False,
    ) -> BranchListingResult:
        branch_lookup_arguments.append((refresh, use_cache_only))
        return BranchListingResult({7: "iar-evidence/issue-7", 8: "iar-evidence/issue-8"})

    monkeypatch.setattr(runtime_route, "list_evidence_branches", list_branches)

    repository_paths = {"keda": tmp_path}
    evidence_branch_refresh_by_repo: dict[str, bool] = {}
    issue_seven = RuntimeTask(
        repo_id="keda",
        issue_number=7,
        pr_url="https://github.com/example/keda/pull/7",
        status=RuntimeTaskStatus.RUNNING,
    )
    issue_eight = RuntimeTask(
        repo_id="keda",
        issue_number=8,
        pr_url="https://github.com/example/keda/pull/8",
        status=RuntimeTaskStatus.FAILED,
    )

    issue_seven_media = runtime_route._evidence_media(
        repository_paths, issue_seven, evidence_branch_refresh_by_repo
    )
    issue_eight_media = runtime_route._evidence_media(
        repository_paths, issue_eight, evidence_branch_refresh_by_repo
    )

    assert issue_seven_media is not None
    assert issue_seven_media.page_ref == "iar-evidence/issue-7"
    assert issue_eight_media is not None
    assert issue_eight_media.page_ref == "iar-evidence/issue-8"
    assert branch_lookup_arguments == [(False, True), (False, True)]
    assert evidence_branch_refresh_by_repo == {"keda": True}


def test_runtime_summary_keeps_review_entry_when_branch_index_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """有 PR 的任务遇到证据索引故障时仍显示 Review，供弹窗显错并重试。"""
    monkeypatch.setattr(runtime_route, "find_evidence_media", lambda *_args: EvidenceMedia())
    monkeypatch.setattr(
        runtime_route,
        "list_evidence_branches",
        lambda *_args, **_kwargs: BranchListingResult({}, error_code="remote_timeout"),
    )
    task = RuntimeTask(
        repo_id="keda",
        issue_number=4,
        pr_url="https://github.com/example/secondbrain/pull/4",
        status=RuntimeTaskStatus.RUNNING,
    )

    media = runtime_route._evidence_media({"keda": tmp_path}, task, {})

    assert media is not None
    assert media.page_ref == "evidence"


def test_review_page_api_distinguishes_missing_page_and_remote_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """真实 HTTP 路由返回缺页及证据分支入口，并把远端失败保留为 503。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.core.use_cases.agent_runner_evidence_branch import (
        BranchPage,
        EvidenceBranchReadError,
    )

    monkeypatch.setattr(runtime_route, "_repository_paths", lambda: {"repo": tmp_path})
    monkeypatch.setattr(runtime_route, "find_evidence_media", lambda *_args: EvidenceMedia())
    monkeypatch.setattr(runtime_route, "local_evidence_attachments", lambda *_args: {})
    monkeypatch.setattr(
        runtime_route,
        "read_branch_page",
        lambda *_args, **_kwargs: BranchPage(
            branch="iar-evidence/issue-4",
            page_name="证据文件",
            markdown="- [report](report.md)",
            siblings=("report.md",),
            is_evidence_overview=True,
            revision="revision-4",
        ),
    )
    monkeypatch.setattr(
        runtime_route,
        "evidence_branch_url",
        lambda _repo_path, _branch: (
            "https://github.com/example/SecondBrain/tree/iar-evidence/issue-4"
        ),
    )
    app = FastAPI()
    app.include_router(runtime_route.router, prefix="/api/v1")
    client = TestClient(app)

    missing_response = client.get(
        "/api/v1/agent-runner/console/runtime/evidence/page",
        params={"repo_id": "repo", "issue": 4},
    )

    assert missing_response.status_code == 200
    missing_payload = missing_response.json()
    assert missing_payload["status"] == "missing"
    assert "尚未发布人审页" in missing_payload["message"]
    assert missing_payload["evidence_branch_url"].endswith("iar-evidence/issue-4")
    assert "report.md" in missing_payload["markdown"]

    def remote_timeout(*_args: object, **_kwargs: object) -> None:
        raise EvidenceBranchReadError("remote_timeout")

    monkeypatch.setattr(runtime_route, "read_branch_page", remote_timeout)
    retry_response = client.get(
        "/api/v1/agent-runner/console/runtime/evidence/page",
        params={"repo_id": "repo", "issue": 4, "retry": "true"},
    )

    assert retry_response.status_code == 503
    assert retry_response.json()["detail"]["code"] == "evidence_branch_timeout"
    assert retry_response.json()["detail"]["message"] == "读取证据分支超时，请重试。"


def test_remote_review_image_timeout_is_503(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """图片读取超时以服务端读取失败返回，而不是误报证据图片不存在。"""
    from fastapi import HTTPException

    from backend.core.use_cases.agent_runner_evidence_branch import EvidenceBranchReadError

    monkeypatch.setattr(runtime_route, "_repository_paths", lambda: {"repo": tmp_path})

    def remote_timeout(*_args: object, **_kwargs: object) -> None:
        raise EvidenceBranchReadError("remote_timeout")

    monkeypatch.setattr(runtime_route, "read_branch_file", remote_timeout)

    with pytest.raises(HTTPException) as failure:
        runtime_route.get_runtime_evidence_file(
            "repo", 12, "image.png", source="iar-evidence/issue-12"
        )

    assert failure.value.status_code == 503
    assert failure.value.detail["code"] == "evidence_branch_timeout"


@pytest.mark.parametrize("absolute", [False, True])
def test_local_review_image_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, absolute: bool
) -> None:
    """真实 HTTP 路由支持跨目录和绝对路径，特殊字符不损坏查询参数。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    page_dir = tmp_path / "tasks/evidence/issue-181"
    page_dir.mkdir(parents=True)
    (page_dir / "human-review-checklist.md").write_text("# 验收", encoding="utf-8")
    image_path = tmp_path / ".iar/evidence/截图 &+#%.png"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"image content")
    monkeypatch.setattr(runtime_route, "_repository_paths", lambda: {"repo": tmp_path})
    app = FastAPI()
    app.include_router(runtime_route.router, prefix="/api/v1")
    client = TestClient(app)
    name = str(image_path) if absolute else "../../../.iar/evidence/" + image_path.name
    response = client.get(
        "/api/v1/agent-runner/console/runtime/evidence/file",
        params={"repo_id": "repo", "issue": 181, "name": name},
    )
    assert response.status_code == 200
    assert response.content == b"image content"
    assert response.headers["content-type"] == "image/png"


def test_local_review_rejects_escaped_paths_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """绝对路径、相对路径和符号链接均不能读出允许根目录。"""
    from fastapi import HTTPException

    repo_path = tmp_path / "repo"
    page_dir = repo_path / "tasks/evidence/issue-181"
    page_dir.mkdir(parents=True)
    (page_dir / "human-review-checklist.md").write_text("# 验收", encoding="utf-8")
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"private")
    (page_dir / "escape.png").symlink_to(outside)
    monkeypatch.setattr(runtime_route, "_repository_paths", lambda: {"repo": repo_path})
    for name in (str(outside), "../../../../outside.png", "escape.png"):
        with pytest.raises(HTTPException) as rejected:
            runtime_route.get_runtime_evidence_file("repo", 181, name)
        assert rejected.value.status_code == 404
