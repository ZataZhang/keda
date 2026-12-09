"""活跃任务 ETag 条件轻量轮询。

仅针对当前本地快照中处于活跃态（``agent/running`` / ``agent/supervising``）的少量
Issue 发起带 ``If-None-Match`` 的条件请求：

- 远端返回 ``304 Not Modified`` 时不重写本地快照、不消耗 GitHub API 限流配额；
- 远端返回 ``200 OK`` 时更新内存 ETag 缓存并触发单条快照局部刷新；
- 网络或权限异常仅记告警日志，绝不破坏既有快照或阻断全仓周期同步。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

_logger = logging.getLogger(__name__)

DEFAULT_ACTIVE_POLL_INTERVAL_SECONDS = 20.0
MIN_ACTIVE_POLL_INTERVAL_SECONDS = 10.0
DEFAULT_MAX_ACTIVE_TARGETS = 20
DEFAULT_ACTIVE_LABELS: tuple[str, ...] = ("agent/running", "agent/supervising")


@dataclass(frozen=True)
class ActiveIssueEtagTarget:
    """需要参与短周期 ETag 条件轮询的活跃 Issue 目标。"""

    repo_id: str
    issue_number: int
    pr_number: int | None = None
    labels: tuple[str, ...] = ()
    #: ``owner/repo``，取自快照里 Issue 的 URL；无法解析时为 ``None``。
    repo_slug: str | None = None
    #: 关联 PR 当前 head 提交，用于探测 CI 检查是否有变化。
    head_sha: str | None = None


@dataclass(frozen=True)
class ActiveEtagPollStats:
    """单轮活跃任务 ETag 轮询的统计摘要。"""

    checked: int = 0
    not_modified: int = 0
    refreshed: int = 0
    errors: int = 0


def parse_repo_slug_from_issue_url(issue_url: object) -> str | None:
    """从 ``https://github.com/owner/repo/issues/N`` 解析 ``owner/repo``。"""
    if not isinstance(issue_url, str):
        return None
    parts = [part for part in urlparse(issue_url).path.split("/") if part]
    if len(parts) < 4 or parts[2] not in {"issues", "pull"}:
        return None
    return f"{parts[0]}/{parts[1]}"


def collect_active_issue_targets(
    repositories: Sequence[tuple[str, Mapping[str, Any]]],
    *,
    active_labels: Sequence[str] = DEFAULT_ACTIVE_LABELS,
    max_targets: int = DEFAULT_MAX_ACTIVE_TARGETS,
) -> list[ActiveIssueEtagTarget]:
    """从各仓库快照中筛选当前活跃的 Issue 列表（带上限保护）。

    Args:
        repositories: ``(repo_id, overview_dict)`` 序列。
        active_labels: 视为活跃态的监控标签集合。
        max_targets: 单轮最多轮询的活跃 Issue 上限。

    Returns:
        去重且受上限保护的活跃目标列表。
    """
    active_label_set = set(active_labels)
    targets: list[ActiveIssueEtagTarget] = []
    seen: set[tuple[str, int]] = set()
    for repo_id, overview in repositories:
        issues = overview.get("issues")
        if not isinstance(issues, Sequence) or isinstance(issues, (str, bytes)):
            continue
        for entry in issues:
            if not isinstance(entry, Mapping):
                continue
            issue_number = entry.get("number")
            if not isinstance(issue_number, int):
                continue
            key = (repo_id, issue_number)
            if key in seen:
                continue
            raw_labels = entry.get("labels")
            labels = (
                tuple(str(item) for item in raw_labels)
                if isinstance(raw_labels, Sequence) and not isinstance(raw_labels, (str, bytes))
                else ()
            )
            if not active_label_set.intersection(labels):
                continue
            pr_payload = entry.get("pr")
            pr_number = (
                pr_payload.get("number")
                if isinstance(pr_payload, Mapping) and isinstance(pr_payload.get("number"), int)
                else None
            )
            raw_head_sha = pr_payload.get("head_sha") if isinstance(pr_payload, Mapping) else None
            seen.add(key)
            targets.append(
                ActiveIssueEtagTarget(
                    repo_id=repo_id,
                    issue_number=issue_number,
                    pr_number=pr_number,
                    labels=labels,
                    repo_slug=parse_repo_slug_from_issue_url(entry.get("url")),
                    head_sha=raw_head_sha
                    if isinstance(raw_head_sha, str) and raw_head_sha
                    else None,
                )
            )
            if len(targets) >= max_targets:
                return targets
    return targets


class ActiveIssueEtagPoller:
    """带内存 ETag 缓存的活跃任务轻量轮询器。"""

    def __init__(
        self,
        *,
        conditional_probe: Callable[[ActiveIssueEtagTarget, str | None], tuple[bool, str | None]],
        refresh_runner: Callable[[ActiveIssueEtagTarget], None],
    ) -> None:
        """初始化活跃任务 ETag 轮询器。

        Args:
            conditional_probe: 带 ``If-None-Match`` 的条件探针，返回
                ``(is_modified, new_etag)``。``304 Not Modified`` 返回 ``(False, etag)``。
            refresh_runner: 检测到内容变更时执行的单条快照刷新回调。
        """
        self._conditional_probe = conditional_probe
        self._refresh_runner = refresh_runner
        self._lock = threading.Lock()
        self._etag_by_key: dict[tuple[str, int], str] = {}

    def get_cached_etag(self, repo_id: str, issue_number: int) -> str | None:
        """返回指定 Issue 当前缓存的 ETag。"""
        with self._lock:
            return self._etag_by_key.get((repo_id, issue_number))

    def poll_once(self, targets: Sequence[ActiveIssueEtagTarget]) -> ActiveEtagPollStats:
        """对给定活跃目标执行一轮 ETag 条件检查，并在有变更时局部刷新。"""
        checked = 0
        not_modified = 0
        refreshed = 0
        errors = 0
        active_keys = {(target.repo_id, target.issue_number) for target in targets}
        with self._lock:
            stale_keys = [key for key in self._etag_by_key if key not in active_keys]
            for stale_key in stale_keys:
                del self._etag_by_key[stale_key]

        for target in targets:
            checked += 1
            key = (target.repo_id, target.issue_number)
            with self._lock:
                cached_etag = self._etag_by_key.get(key)
            try:
                is_modified, new_etag = self._conditional_probe(target, cached_etag)
            except Exception as exc:  # noqa: BLE001 - 单条探针异常不阻断其余目标。
                errors += 1
                _logger.warning(
                    "Active ETag probe failed for %s#%d: %s",
                    target.repo_id,
                    target.issue_number,
                    exc,
                )
                continue
            if new_etag:
                with self._lock:
                    self._etag_by_key[key] = new_etag
            if not is_modified:
                not_modified += 1
                continue
            try:
                self._refresh_runner(target)
                refreshed += 1
            except Exception as exc:  # noqa: BLE001 - 单条刷新异常不阻断其余目标。
                errors += 1
                _logger.warning(
                    "Active ETag refresh failed for %s#%d: %s",
                    target.repo_id,
                    target.issue_number,
                    exc,
                )
        return ActiveEtagPollStats(
            checked=checked,
            not_modified=not_modified,
            refreshed=refreshed,
            errors=errors,
        )
