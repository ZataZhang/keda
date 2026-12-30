"""托管端协调预览文件清单的完整性边界。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.infrastructure import github_coordinated_merge as github_module


def test_file_scan_keeps_both_rename_paths_and_checks_all_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """完整分页中的重命名前后都参与禁改判断。"""
    client = SimpleNamespace(_get_owner_repo=lambda: "example/repo")
    calls = []

    def read_pages(_client, endpoint, *, paginate):
        calls.append((endpoint, paginate))
        return [
            [{"filename": "new.txt", "previous_filename": ".env", "status": "renamed"}],
            [{"filename": "other.txt", "status": "modified"}],
        ]

    monkeypatch.setattr(github_module, "_request_rest_json", read_pages)
    paths = github_module.get_coordinated_merge_changed_paths(client, 12, 2)
    assert paths == ["new.txt", ".env", "other.txt"]
    assert calls == [("repos/example/repo/pulls/12/files", True)]


@pytest.mark.parametrize(
    ("pages", "count"),
    [
        ([], 0),
        ([[{"filename": "a", "status": "modified"}]], 2),
        ([[{"filename": "a", "status": "renamed"}]], 1),
        ([[{"filename": None, "status": "modified"}]], 1),
        ([[{"filename": "../outside", "status": "modified"}]], 1),
        ([[{"filename": "a", "status": "unknown"}]], 1),
        ([[{"filename": "a", "status": "modified"}, {"filename": "a", "status": "added"}]], 2),
        ([["not-an-object"]], 1),
        ([[]], 3000),
    ],
)
def test_file_scan_rejects_partial_or_ambiguous_results(
    monkeypatch: pytest.MonkeyPatch, pages: object, count: int
) -> None:
    """缺页、重复、未知路径和达到服务端上限时均不报告通过。"""
    client = SimpleNamespace(_get_owner_repo=lambda: "example/repo")
    monkeypatch.setattr(github_module, "_request_rest_json", lambda *args, **kwargs: pages)
    with pytest.raises(RuntimeError):
        github_module.get_coordinated_merge_changed_paths(client, 12, count)
