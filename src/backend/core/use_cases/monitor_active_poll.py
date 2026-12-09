"""把活跃任务 ETag 轮询装配成可交给 ``MonitorSyncScheduler`` 的回调。

每次调用只读本地快照筛出活跃 Issue；没有活跃任务时不发任何 GitHub 请求。对活跃
Issue 同时探测 Issue 自身和其 PR head 提交的 ``check-runs``：前者覆盖标签、评论、
关闭等变化，后者覆盖 CI 结束这类不会改动 Issue 自身 ETag 的变化。两者都返回
``304`` 时不重写快照、也不消耗限流配额；任一变化则只刷新该条 Issue 的卡片。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any, cast

from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.use_cases.active_issue_etag_poller import (
    DEFAULT_MAX_ACTIVE_TARGETS,
    ActiveIssueEtagPoller,
    ActiveIssueEtagTarget,
    collect_active_issue_targets,
)
from backend.core.use_cases.agent_runner_factory import (
    create_console_store,
    create_github_client,
    load_fresh_agent_runner_settings,
    probe_github_etag,
    resolve_repository_targets_with_diagnostics,
)
from backend.core.use_cases.monitor_issue_refresh import (
    IssueRefreshStore,
    IssueRefreshTarget,
    refresh_monitor_issue,
)
from backend.core.use_cases.monitor_snapshots import get_snapshot_overview

_logger = logging.getLogger(__name__)

#: Issue ETag 与 check-runs ETag 在同一个缓存字符串里的分隔符（ETag 本身不会含 TAB）。
_ETAG_SEPARATOR = "\t"

EtagProbe = Callable[..., tuple[bool, str | None]]


def _split_composite_etag(composite_etag: str | None) -> tuple[str | None, str | None]:
    """拆开 ``issue_etag<TAB>checks_etag`` 形式的组合缓存值。"""
    if not composite_etag:
        return None, None
    issue_etag, _, checks_etag = composite_etag.partition(_ETAG_SEPARATOR)
    return issue_etag or None, checks_etag or None


def probe_active_target(
    target: ActiveIssueEtagTarget,
    cached_etag: str | None,
    *,
    probe: EtagProbe,
) -> tuple[bool, str | None]:
    """探测一个活跃目标是否有变化。

    首次见到目标（没有缓存）时只记录当前 ETag、不报告变化：全仓同步刚刚才读过它，
    重启后立刻对每个活跃任务各刷新一遍没有意义。

    Args:
        target: 活跃 Issue 目标；必须带 ``repo_slug``。
        cached_etag: 上次缓存的组合 ETag。
        probe: 带 ``etag=`` 关键字的条件请求函数，返回 ``(is_modified, new_etag)``。

    Returns:
        ``(is_modified, composite_etag)``。

    Raises:
        RuntimeError: 无法确定仓库标识，或任一探测请求失败。
    """
    if not target.repo_slug:
        raise RuntimeError(
            f"Cannot resolve GitHub repository for {target.repo_id}#{target.issue_number}"
        )
    cached_issue_etag, cached_checks_etag = _split_composite_etag(cached_etag)
    issue_modified, issue_etag = probe(
        f"repos/{target.repo_slug}/issues/{target.issue_number}", etag=cached_issue_etag
    )
    modified = issue_modified
    checks_etag = cached_checks_etag
    if target.head_sha:
        checks_modified, checks_etag = probe(
            f"repos/{target.repo_slug}/commits/{target.head_sha}/check-runs",
            etag=cached_checks_etag,
        )
        modified = modified or checks_modified
    composite_etag = f"{issue_etag or ''}{_ETAG_SEPARATOR}{checks_etag or ''}"
    if cached_etag is None:
        return False, composite_etag
    return modified, composite_etag


def build_active_etag_poll_runner(
    *,
    max_targets: int = DEFAULT_MAX_ACTIVE_TARGETS,
    probe: EtagProbe = probe_github_etag,
    repositories_provider: Callable[[], Sequence[RepositoryRunContext]] | None = None,
    store_provider: Callable[[], Any] = create_console_store,
    client_factory: Callable[[Any], Any] = create_github_client,
) -> Callable[[], None]:
    """创建活跃任务 ETag 轮询回调。

    Args:
        max_targets: 单轮最多探测的活跃 Issue 数。
        probe: 条件请求函数，测试可注入。
        repositories_provider: 返回已启用仓库上下文；缺省按当前设置解析。
        store_provider: 返回控制台存储。
        client_factory: 由仓库路径创建 GitHub 客户端。

    Returns:
        无参回调，供 ``MonitorSyncScheduler(active_poll_runner=...)`` 周期调用；
        单次失败只记日志，由调度器兜底。
    """
    repo_contexts: dict[str, RepositoryRunContext] = {}

    def _resolve_repositories() -> Sequence[RepositoryRunContext]:
        if repositories_provider is not None:
            return repositories_provider()
        repositories, _failures = resolve_repository_targets_with_diagnostics(
            load_fresh_agent_runner_settings()
        )
        return repositories

    def _refresh(target: ActiveIssueEtagTarget) -> None:
        repository = repo_contexts.get(target.repo_id)
        if repository is None:
            raise RuntimeError(f"Repository {target.repo_id} is no longer enabled")
        refresh_monitor_issue(
            cast(IssueRefreshStore, store_provider()),
            client_factory(repository.repo_path),
            IssueRefreshTarget(repository, target.issue_number, target.pr_number),
        )

    poller = ActiveIssueEtagPoller(
        conditional_probe=lambda target, etag: probe_active_target(target, etag, probe=probe),
        refresh_runner=_refresh,
    )

    def run_active_poll() -> None:
        """读取活跃任务并执行一轮 ETag 条件检查。"""
        repositories = _resolve_repositories()
        repo_contexts.clear()
        repo_contexts.update({repository.repo_id: repository for repository in repositories})
        if not repo_contexts:
            return
        overview_result = get_snapshot_overview(
            store_provider(), enabled_repo_ids=list(repo_contexts)
        )
        targets = collect_active_issue_targets(
            [(item.repo_id, item.overview) for item in overview_result.repositories],
            max_targets=max_targets,
        )
        # 空目标也要调用：poll_once 会借此清掉已不再活跃任务的 ETag 缓存。
        stats = poller.poll_once(targets)
        if stats.refreshed or stats.errors:
            _logger.info(
                "Active ETag poll: checked=%d not_modified=%d refreshed=%d errors=%d",
                stats.checked,
                stats.not_modified,
                stats.refreshed,
                stats.errors,
            )

    return run_active_poll
