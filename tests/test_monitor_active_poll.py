"""活跃任务 ETag 轮询的装配与探测逻辑回归测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.core.shared.interfaces.runner_console import MonitorSnapshotEntry
from backend.core.shared.models.agent_runner import AppConfig, RepositoryRunContext
from backend.core.use_cases import monitor_active_poll
from backend.core.use_cases.active_issue_etag_poller import (
    ActiveIssueEtagTarget,
    collect_active_issue_targets,
    parse_repo_slug_from_issue_url,
)
from backend.core.use_cases.monitor_active_poll import (
    build_active_etag_poll_runner,
    probe_active_target,
)
from backend.infrastructure.github_etag_probe import probe_github_etag

_TARGET = ActiveIssueEtagTarget(
    repo_id="keda",
    issue_number=563,
    pr_number=566,
    repo_slug="ZataZhang/keda",
    head_sha="abc123",
)


class _FakeProbe:
    """按端点返回预设 (is_modified, etag)，并记录收到的 ETag。"""

    def __init__(self, responses: dict[str, tuple[bool, str | None]]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, endpoint: str, *, etag: str | None = None) -> tuple[bool, str | None]:
        self.calls.append((endpoint, etag))
        return self.responses[endpoint]


def test_parse_repo_slug_from_issue_url() -> None:
    """Issue 与 PR URL 都能解析出 owner/repo，其他输入返回 None。"""
    assert parse_repo_slug_from_issue_url("https://github.com/ZataZhang/keda/issues/563") == (
        "ZataZhang/keda"
    )
    assert parse_repo_slug_from_issue_url("https://github.com/o/r/pull/9") == "o/r"
    assert parse_repo_slug_from_issue_url("https://example.com/x") is None
    assert parse_repo_slug_from_issue_url(None) is None


def test_collect_targets_carries_slug_and_head_sha() -> None:
    """目标带上仓库标识和 PR head，供 check-runs 探测使用。"""
    targets = collect_active_issue_targets(
        [
            (
                "keda",
                {
                    "issues": [
                        {
                            "number": 563,
                            "url": "https://github.com/ZataZhang/keda/issues/563",
                            "labels": ["agent/supervising"],
                            "pr": {"number": 566, "head_sha": "abc123"},
                        }
                    ]
                },
            )
        ]
    )
    assert targets == [
        ActiveIssueEtagTarget(
            repo_id="keda",
            issue_number=563,
            pr_number=566,
            labels=("agent/supervising",),
            repo_slug="ZataZhang/keda",
            head_sha="abc123",
        )
    ]


def test_probe_primes_cache_without_reporting_change() -> None:
    """首次见到目标只记录 ETag，不触发刷新。"""
    probe = _FakeProbe(
        {
            "repos/ZataZhang/keda/issues/563": (True, '"i1"'),
            "repos/ZataZhang/keda/commits/abc123/check-runs": (True, '"c1"'),
        }
    )
    modified, composite = probe_active_target(_TARGET, None, probe=probe)
    assert modified is False
    assert composite == '"i1"\t"c1"'


def test_probe_detects_ci_change_even_when_issue_is_unchanged() -> None:
    """CI 结束只改变 check-runs 的 ETag，Issue 自身 304 时也要报告变化。"""
    probe = _FakeProbe(
        {
            "repos/ZataZhang/keda/issues/563": (False, '"i1"'),
            "repos/ZataZhang/keda/commits/abc123/check-runs": (True, '"c2"'),
        }
    )
    modified, composite = probe_active_target(_TARGET, '"i1"\t"c1"', probe=probe)
    assert modified is True
    assert composite == '"i1"\t"c2"'
    assert probe.calls == [
        ("repos/ZataZhang/keda/issues/563", '"i1"'),
        ("repos/ZataZhang/keda/commits/abc123/check-runs", '"c1"'),
    ]


def test_probe_reports_unchanged_when_both_return_304() -> None:
    """两个端点都 304 时不报告变化，沿用旧 ETag。"""
    probe = _FakeProbe(
        {
            "repos/ZataZhang/keda/issues/563": (False, '"i1"'),
            "repos/ZataZhang/keda/commits/abc123/check-runs": (False, '"c1"'),
        }
    )
    assert probe_active_target(_TARGET, '"i1"\t"c1"', probe=probe) == (False, '"i1"\t"c1"')


def test_probe_skips_check_runs_without_pr_and_rejects_unknown_repo() -> None:
    """没有 PR 时只探测 Issue；缺仓库标识时显式报错而不是静默跳过。"""
    probe = _FakeProbe({"repos/ZataZhang/keda/issues/9": (True, '"i9"')})
    target = ActiveIssueEtagTarget(repo_id="keda", issue_number=9, repo_slug="ZataZhang/keda")
    assert probe_active_target(target, '"old"\t', probe=probe) == (True, '"i9"\t')
    assert len(probe.calls) == 1
    with pytest.raises(RuntimeError, match="Cannot resolve GitHub repository"):
        probe_active_target(
            ActiveIssueEtagTarget(repo_id="keda", issue_number=1), None, probe=probe
        )


def test_probe_github_etag_treats_304_without_etag_header_as_unchanged() -> None:
    """gh 对 304 不返回 ETag 头，需沿用传入的旧值。"""
    is_modified, etag = probe_github_etag(
        "repos/o/r/issues/1",
        etag='W/"old"',
        command_runner=lambda _cmd: (
            1,
            "HTTP/2.0 304 Not Modified\r\nCache-Control: x\r\n\r\n",
            "",
        ),
    )
    assert (is_modified, etag) == (False, 'W/"old"')


class _FakeStore:
    def __init__(self, payload: dict[str, object]) -> None:
        self._entry = MonitorSnapshotEntry(
            repo_id="keda", payload_json=json.dumps(payload), scanned_at="2026-12-09T00:00:00Z"
        )

    def list_monitor_snapshots(self) -> list[MonitorSnapshotEntry]:
        return [self._entry]


def test_runner_primes_then_refreshes_only_changed_issue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """端到端：首轮只建缓存；CI 变化后只刷新对应 Issue；无活跃任务时零请求。"""
    repository = RepositoryRunContext(
        repo_id="keda", display_name="KEDA", repo_path=tmp_path, config=AppConfig()
    )
    store = _FakeStore(
        {
            "repo_id": "keda",
            "issues": [
                {
                    "number": 563,
                    "url": "https://github.com/ZataZhang/keda/issues/563",
                    "labels": ["agent/supervising"],
                    "pr": {"number": 566, "head_sha": "abc123"},
                },
                {
                    "number": 7,
                    "url": "https://github.com/ZataZhang/keda/issues/7",
                    "labels": ["agent/ready"],
                },
            ],
        }
    )
    refreshed: list[tuple[int, int | None]] = []
    monkeypatch.setattr(
        monitor_active_poll,
        "refresh_monitor_issue",
        lambda _store, _client, target: refreshed.append((target.issue_number, target.pr_number)),
    )
    checks_state = {"etag": '"c1"', "modified": True}

    def probe(endpoint: str, *, etag: str | None = None) -> tuple[bool, str | None]:
        if endpoint.endswith("/issues/563"):
            return False, '"i1"'
        return checks_state["modified"], checks_state["etag"]  # type: ignore[return-value]

    run_poll = build_active_etag_poll_runner(
        probe=probe,
        repositories_provider=lambda: [repository],
        store_provider=lambda: store,
        client_factory=lambda _path: object(),
    )

    run_poll()  # 首轮：仅建缓存
    assert refreshed == []

    checks_state.update(etag='"c2"', modified=True)
    run_poll()  # CI 变化：只刷新 563，不碰非活跃的 #7
    assert refreshed == [(563, 566)]

    checks_state.update(modified=False)
    run_poll()  # 无变化：不再刷新
    assert refreshed == [(563, 566)]
