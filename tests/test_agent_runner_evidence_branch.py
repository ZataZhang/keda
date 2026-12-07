"""证据分支读取的单元测试。

人审页常常只在远端 orphan 分支上，看板要能按分支回退；这些用例覆盖分支清单解析、
缓存、页面发现顺序（清单声明优先于文件名）与文件名防护，全部用假 git 输出，
不依赖网络。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from backend.core.use_cases import agent_runner_evidence_branch as branch_module


@pytest.fixture(autouse=True)
def _clear_caches() -> None:
    """每个用例前清空模块级缓存，避免用例之间互相污染。"""
    branch_module._BRANCH_CACHE.clear()
    branch_module._BRANCH_REFRESH_ATTEMPTS.clear()
    branch_module._REMOTE_CACHE.clear()


def _fake_remote(repo_path: Path) -> str:
    """假远端解析：固定返回 dw-github。"""
    return "dw-github"


def test_list_evidence_branches_maps_issue_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    """只认名字里带 evidence 且以 issue-<N> 结尾的分支。"""
    monkeypatch.setattr(branch_module, "_github_remote", _fake_remote)
    listing = (
        "abc\trefs/heads/iar-evidence/issue-49\n"
        "def\trefs/heads/iar-evidence/issue-55\n"
        "ghi\trefs/heads/feature/issue-7\n"
        "jkl\trefs/heads/evidence/manual-review\n"
    )
    monkeypatch.setattr(branch_module, "_git", lambda repo, *args: listing)
    branches = branch_module.list_evidence_branches(Path("/tmp/repo"))
    assert branches.branches == {49: "iar-evidence/issue-49", 55: "iar-evidence/issue-55"}


def test_list_evidence_branches_treats_git_timeout_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """远端查询超时按无可用证据处理，不把异常抛给看板接口。"""
    monkeypatch.setattr(branch_module, "_github_remote", _fake_remote)

    def timed_out_git(command: list[str], **_options: object) -> None:
        raise subprocess.TimeoutExpired(command, timeout=branch_module.GIT_TIMEOUT_SECONDS)

    monkeypatch.setattr(branch_module, "run", timed_out_git)

    listing = branch_module.list_evidence_branches(Path("/tmp/repo"))
    assert listing.branches == {}
    assert listing.error_code == "remote_timeout"


def test_remote_discovery_failure_can_be_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    """本地 remote 探测暂时失败后，显式重试会重新探测并恢复分支索引。"""
    remote_probe_calls = 0

    def fake_git(repo_path: Path, *args: str) -> str:
        nonlocal remote_probe_calls
        if args == ("remote", "-v"):
            remote_probe_calls += 1
            if remote_probe_calls == 1:
                raise branch_module.EvidenceBranchReadError("remote_unavailable")
            return "origin\thttps://github.com/ZataZhang/keda.git (fetch)\n"
        assert args == ("ls-remote", "--heads", "origin")
        return "abc\trefs/heads/iar-evidence/issue-4\n"

    monkeypatch.setattr(branch_module, "_git", fake_git)
    repo_path = Path("/tmp/retry-remote-discovery")

    failed_listing = branch_module.list_evidence_branches(repo_path)
    recovered_listing = branch_module.list_evidence_branches(repo_path, retry=True)

    assert failed_listing.error_code == "remote_unavailable"
    assert recovered_listing.branches == {4: "iar-evidence/issue-4"}
    assert recovered_listing.error_code is None
    assert remote_probe_calls == 2


def test_missing_github_remote_can_be_added_before_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """首次没有 GitHub remote 时不缓存负结果，允许修复配置后重试恢复。"""
    remote_probe_calls = 0

    def fake_git(repo_path: Path, *args: str) -> str:
        nonlocal remote_probe_calls
        if args == ("remote", "-v"):
            remote_probe_calls += 1
            if remote_probe_calls == 1:
                return "origin\thttps://gitlab.com/example/repo.git (fetch)\n"
            return "origin\thttps://github.com/example/repo.git (fetch)\n"
        assert args == ("ls-remote", "--heads", "origin")
        return "abc\trefs/heads/iar-evidence/issue-4\n"

    monkeypatch.setattr(branch_module, "_git", fake_git)
    repo_path = Path("/tmp/remote-added-retry")

    missing_remote = branch_module.list_evidence_branches(repo_path)
    recovered_listing = branch_module.list_evidence_branches(repo_path, retry=True)

    assert missing_remote.error_code == "github_remote_unavailable"
    assert recovered_listing.branches == {4: "iar-evidence/issue-4"}
    assert remote_probe_calls == 2


def test_list_evidence_branches_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    """同一仓库的第二次调用直接命中缓存，不再打远端。"""
    monkeypatch.setattr(branch_module, "_github_remote", _fake_remote)
    calls: list[tuple[str, ...]] = []

    def fake_git(repo: Path, *args: str) -> str:
        calls.append(args)
        return "abc\trefs/heads/iar-evidence/issue-9\n"

    monkeypatch.setattr(branch_module, "_git", fake_git)
    branch_module.list_evidence_branches(Path("/tmp/repo-a"))
    branch_module.list_evidence_branches(Path("/tmp/repo-a"))
    assert len(calls) == 1


def test_list_evidence_branches_can_refresh_cached_listing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """看板可在刷新冷却期后发现刚推送的 verifier 前证据分支。"""
    monkeypatch.setattr(branch_module, "_github_remote", _fake_remote)
    now_monotonic = [0.0]
    monkeypatch.setattr(branch_module.time, "monotonic", lambda: now_monotonic[0])
    calls: list[tuple[str, ...]] = []

    def fake_git(repo_path: Path, *args: str) -> str:
        calls.append(args)
        return "abc\trefs/heads/iar-evidence/issue-9\n" if len(calls) > 1 else ""

    monkeypatch.setattr(branch_module, "_git", fake_git)
    repo_path = Path("/tmp/repo-a")

    assert branch_module.list_evidence_branches(repo_path).branches == {}
    now_monotonic[0] = branch_module.BRANCH_REFRESH_COOLDOWN_SECONDS
    assert branch_module.list_evidence_branches(repo_path, refresh=True).branches == {
        9: "iar-evidence/issue-9"
    }
    assert branch_module.list_evidence_branches(repo_path, refresh=True).branches == {
        9: "iar-evidence/issue-9"
    }
    assert len(calls) == 2


def test_refresh_throttles_remote_failures_and_keeps_last_known_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """刷新失败时保留最近成功结果，并在冷却期内复用该结果。"""
    monkeypatch.setattr(branch_module, "_github_remote", _fake_remote)
    now_monotonic = [0.0]
    monkeypatch.setattr(branch_module.time, "monotonic", lambda: now_monotonic[0])
    calls: list[tuple[str, ...]] = []

    def fake_git(repo_path: Path, *args: str) -> str:
        calls.append(args)
        if len(calls) == 1:
            return "abc\trefs/heads/iar-evidence/issue-9\n"
        raise branch_module.EvidenceBranchReadError("remote_unavailable")

    monkeypatch.setattr(branch_module, "_git", fake_git)
    repo_path = Path("/tmp/repo-a")
    expected_branches = {9: "iar-evidence/issue-9"}

    assert branch_module.list_evidence_branches(repo_path).branches == expected_branches
    now_monotonic[0] += branch_module.BRANCH_REFRESH_COOLDOWN_SECONDS
    failed_refresh = branch_module.list_evidence_branches(repo_path, refresh=True)
    assert failed_refresh.branches == expected_branches
    assert failed_refresh.error_code == "remote_unavailable"
    now_monotonic[0] += 1
    assert (
        branch_module.list_evidence_branches(repo_path, refresh=True).branches == expected_branches
    )
    assert len(calls) == 2


def test_no_github_remote_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有 github 远端时不尝试网络，直接返回空。"""
    monkeypatch.setattr(branch_module, "_github_remote", lambda repo: None)
    listing = branch_module.list_evidence_branches(Path("/tmp/repo-b"))
    assert listing.branches == {}
    assert listing.error_code == "github_remote_unavailable"


def test_declared_page_wins_over_filename() -> None:
    """证据清单声明的页面优先于约定文件名。"""
    siblings = ["human-review-checklist.md", "review.md"]
    declared = branch_module._declared_page(siblings, '{"review_page": "review.md"}')
    assert declared == "review.md"


def test_declared_page_ignores_missing_or_broken_manifest() -> None:
    """清单缺失、坏 JSON 或声明不存在的文件时都回退到约定文件名。"""
    siblings = ["human-review-checklist.md"]
    assert branch_module._declared_page(siblings, None) is None
    assert branch_module._declared_page(siblings, "not json") is None
    assert branch_module._declared_page(siblings, '{"review_page": "nope.md"}') is None


def test_read_branch_page_falls_back_to_conventional_name(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有清单声明时按约定文件名取页面。"""
    monkeypatch.setattr(
        branch_module,
        "list_evidence_branches",
        lambda repo, **_options: branch_module.BranchListingResult({55: "iar-evidence/issue-55"}),
    )
    monkeypatch.setattr(branch_module, "_fetch_branch", lambda repo, branch: "FETCH_HEAD")

    def fake_git(repo: Path, *args: str) -> str:
        if args[0] == "ls-tree":
            return "before.png\nhuman-review-checklist.md\n"
        if args[0] == "show":
            return "# page body"
        raise AssertionError(args)

    monkeypatch.setattr(branch_module, "_git", fake_git)
    page = branch_module.read_branch_page(Path("/tmp/repo"), 55)
    assert page is not None
    assert page.page_name == "human-review-checklist.md"
    assert page.branch == "iar-evidence/issue-55"
    assert "before.png" in page.siblings


def test_read_branch_file_rejects_path_traversal(monkeypatch: pytest.MonkeyPatch) -> None:
    """图片名必须是纯文件名，不允许带路径。"""
    assert branch_module.read_branch_file(Path("/tmp/repo"), 55, "../secret.png") is None


def test_find_branch_media_marks_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """回退命中时把来源标成证据分支名，供前端展示。"""
    monkeypatch.setattr(
        branch_module,
        "read_branch_page",
        lambda repo, issue: branch_module.BranchPage(
            branch="iar-evidence/issue-49",
            page_name="human-review-checklist.md",
            markdown="# page",
            siblings=("human-review-checklist.md",),
        ),
    )
    media = branch_module.find_branch_media(Path("/tmp/repo"), 49)
    assert media is not None
    assert media.source == "iar-evidence/issue-49"
    assert media.page_ref == "human-review-checklist.md"


def test_branch_with_artifacts_and_no_review_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """证据分支只有日志和截图时，仍提供可打开的证据索引。"""
    monkeypatch.setattr(
        branch_module,
        "list_evidence_branches",
        lambda repo, **_options: branch_module.BranchListingResult({140: "iar-evidence/issue-140"}),
    )
    monkeypatch.setattr(branch_module, "_fetch_branch", lambda repo, branch: "a123")
    monkeypatch.setattr(
        branch_module, "_git", lambda repo, *args: "capture.png\nvalidation.txt\nunsafe.html\n"
    )

    page = branch_module.read_branch_page(Path("/tmp/repo"), 140)

    assert page is not None
    assert page.is_evidence_overview
    assert page.revision == "a123"
    assert "(capture.png)" in page.markdown
    assert "(validation.txt)" in page.markdown
    assert "unsafe.html" not in page.markdown


def test_branch_without_supported_artifacts_still_confirms_missing_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """分支读取成功但没有页面或可预览附件时，仍是确认缺页而非远端失败。"""
    monkeypatch.setattr(
        branch_module,
        "list_evidence_branches",
        lambda repo, **_options: branch_module.BranchListingResult({141: "iar-evidence/issue-141"}),
    )
    monkeypatch.setattr(branch_module, "_fetch_branch", lambda repo, branch: "a141")
    monkeypatch.setattr(branch_module, "_git", lambda repo, *args: "bundle.bin\n")

    page = branch_module.read_branch_page(Path("/tmp/repo"), 141)

    assert page is not None
    assert page.is_evidence_overview
    assert page.markdown == ""
    assert page.branch == "iar-evidence/issue-141"


def test_read_branch_page_propagates_index_read_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """远端分支索引读取失败不能伪装成确认缺页。"""
    monkeypatch.setattr(
        branch_module,
        "list_evidence_branches",
        lambda repo, **_options: branch_module.BranchListingResult({}, error_code="remote_timeout"),
    )

    with pytest.raises(branch_module.EvidenceBranchReadError) as failure:
        branch_module.read_branch_page(Path("/tmp/repo"), 4)

    assert failure.value.code == "remote_timeout"


@pytest.mark.parametrize(
    "remote_url",
    [
        "git@github.com:ZataZhang/keda.git",
        "https://github.com/ZataZhang/keda.git",
        "ssh://git@ssh.github.com:443/ZataZhang/keda.git",
        "https://secret:token@github.com/ZataZhang/keda.git",
    ],
)
def test_evidence_branch_url_uses_repository_and_branch(
    monkeypatch: pytest.MonkeyPatch, remote_url: str
) -> None:
    """分支入口来自注册仓库的 GitHub remote 与已解析分支名。"""
    monkeypatch.setattr(branch_module, "_github_remote", lambda repo: "origin")
    monkeypatch.setattr(branch_module, "_git", lambda repo, *args: remote_url)

    branch_url = branch_module.evidence_branch_url(Path("/tmp/keda"), "iar-evidence/issue-4")

    assert branch_url == "https://github.com/ZataZhang/keda/tree/iar-evidence/issue-4"
    assert "secret" not in branch_url
    assert "token" not in branch_url


def test_read_branch_file_propagates_remote_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """证据图片读取超时保留为远端失败，不伪装成文件缺失。"""
    monkeypatch.setattr(
        branch_module,
        "read_branch_page",
        lambda *_args, **_kwargs: branch_module.BranchPage(
            branch="iar-evidence/issue-12",
            page_name="review.md",
            markdown="![Image](image.png)",
            siblings=("review.md", "image.png"),
            revision="revision-12",
        ),
    )

    def timed_out_git(command: list[str], **_options: object) -> None:
        raise subprocess.TimeoutExpired(command, timeout=branch_module.GIT_TIMEOUT_SECONDS)

    monkeypatch.setattr(branch_module, "run", timed_out_git)

    with pytest.raises(branch_module.EvidenceBranchReadError) as failure:
        branch_module.read_branch_file(Path("/tmp/repo"), 12, "image.png")

    assert failure.value.code == "remote_timeout"
