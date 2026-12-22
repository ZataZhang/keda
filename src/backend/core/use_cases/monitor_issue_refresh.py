"""单 Issue 的远端观察和本地快照覆盖。"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from contextvars import ContextVar, Token
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from time import time_ns
from typing import Any, Protocol, cast

from backend.core.shared.models.agent_labels import HUMAN_TAKEN_OVER
from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.interfaces.runner_console import MonitorIssueRefresh, MonitorSnapshotEntry
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, RepositoryRunContext
from backend.core.use_cases.agent_runner_monitor import _minimal_issue_snapshot, _read_claim_holder

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _MonitorIssueRefreshBinding:
    """当前执行线程绑定的本地监控快照写入目标。"""

    store: IssueRefreshStore
    repository: RepositoryRunContext


_ACTIVE_MONITOR_REFRESH_BINDING: ContextVar[_MonitorIssueRefreshBinding | None] = ContextVar(
    "active_monitor_issue_refresh_binding",
    default=None,
)


class IssueRefreshStore(Protocol):
    """单 Issue 刷新的跨进程存储端口。"""

    def monitor_issue_refresh_lock(
        self, repo_id: str, issue_number: int
    ) -> AbstractContextManager[None]:
        """对同一机器的进程串行化刷新。"""
        ...

    def save_monitor_issue_refresh(self, entry: MonitorIssueRefresh) -> None:
        """保存已观察到的单条状态。"""
        ...

    def get_monitor_issue_refresh(
        self, repo_id: str, issue_number: int
    ) -> MonitorIssueRefresh | None:
        """读取目标 Issue 已保存的观察值。"""
        ...

    def monitor_issue_refresh_revision(self) -> str:
        """读取本地单条更新版本。"""
        ...

    def list_monitor_snapshots(self) -> list[MonitorSnapshotEntry]:
        """读取全仓快照以复用已确认的 PR 关联。"""
        ...


@dataclass(frozen=True)
class IssueRefreshTarget:
    """已注册仓库及其 Issue 和可选 PR 编号。"""

    repository: RepositoryRunContext
    issue_number: int
    pr_number: int | None = None


class MonitorSyncIssueRefreshStore(IssueRefreshStore, Protocol):
    """全仓同步读取现存单条观察所需的存储端口。"""

    def read_monitor_snapshot_state(
        self,
    ) -> tuple[list[MonitorSnapshotEntry], list[MonitorIssueRefresh]]:
        """读取快照及其单条观察。"""
        ...


def refresh_unscanned_monitor_issues(
    store: MonitorSyncIssueRefreshStore,
    repository: RepositoryRunContext,
    overview: dict[str, Any],
    github_client_factory: Callable[[Path], IGitHubClient],
) -> None:
    """补查全仓扫描未覆盖、仍以开放状态显示的单条观察。"""
    _, issue_refreshes = store.read_monitor_snapshot_state()
    scanned_numbers = {
        issue["number"] for key in ("issues", "tracked_issues") for issue in overview.get(key, [])
    }
    github_client = None
    for refresh in issue_refreshes:
        if refresh.repo_id != repository.repo_id or refresh.issue_number in scanned_numbers:
            continue
        try:
            if json.loads(refresh.payload_json)["issue"]["state"].lower() != "open":
                continue
            if github_client is None:
                github_client = github_client_factory(repository.repo_path)
            refresh_monitor_issue(
                store, github_client, IssueRefreshTarget(repository, refresh.issue_number)
            )
        except Exception as exc:  # noqa: BLE001 - 单条读取失败保留旧观察。
            _logger.warning(
                "Monitor refresh failed for %s#%s: %s",
                repository.repo_id,
                refresh.issue_number,
                exc,
            )


def apply_issue_refresh(overview: dict[str, Any], issue_payload: dict[str, Any]) -> None:
    """用新观察替换一张卡片的远端状态；保留其他 Issue 和本地诊断。"""
    issue_number = issue_payload["number"]
    locations = ("issues", "tracked_issues")
    old_row = next(
        (
            issue
            for key in locations
            for issue in overview.get(key, [])
            if issue.get("number") == issue_number
        ),
        None,
    )
    row = dict(
        old_row or issue_payload,
        **{
            key: issue_payload[key]
            for key in ("number", "title", "url", "labels", "state", "primary_label")
        },
    )
    if issue_payload.get("claim_holder") is not None:
        row["claim_holder"] = merge_claim_holder(
            row.get("claim_holder"), issue_payload["claim_holder"]
        )
    observed_pr = issue_payload.get("pr")
    if observed_pr is not None:
        previous_pr = row.get("pr") or {}
        row["pr"] = (
            {**previous_pr, **observed_pr}
            if previous_pr.get("head_sha") == observed_pr.get("head_sha")
            else {"checks_state": None, "checks_summary": [], **observed_pr}
        )
    if issue_payload["state"].lower() != "open" or not set(row["labels"]).intersection(
        (*overview.get("labels", {}).values(), HUMAN_TAKEN_OVER)
    ):
        target = "tracked_issues"
    else:
        target = "issues"
    for key in locations:
        rows = overview.get(key, [])
        overview[key] = [issue for issue in rows if issue.get("number") != issue_number]
        if key == target:
            overview[key].append(row)
    if overview.get("queue_counts"):
        overview["queue_counts"] = {
            label: sum(issue["primary_label"] == label for issue in overview["issues"])
            for label in overview["queue_counts"]
        }


def refresh_monitor_issue(
    store: IssueRefreshStore,
    github_client: IGitHubClient,
    target: IssueRefreshTarget,
) -> MonitorIssueRefresh:
    """读取一条 Issue 和可选的已知 PR，持久化后才报告成功。"""
    requested_ns = time_ns()
    repository, issue_number = target.repository, target.issue_number
    known_pr_number = target.pr_number
    with store.monitor_issue_refresh_lock(repository.repo_id, issue_number):
        existing = store.get_monitor_issue_refresh(repository.repo_id, issue_number)
        if existing is not None and existing.observed_ns >= requested_ns:
            cached_pr = (json.loads(existing.payload_json)["issue"].get("pr") or {}).get("number")
            if known_pr_number is None or known_pr_number == cached_pr:
                return existing
        if known_pr_number is None:
            if existing is not None:
                known_pr_number = (json.loads(existing.payload_json)["issue"].get("pr") or {}).get(
                    "number"
                )
            if known_pr_number is None:
                for snapshot in store.list_monitor_snapshots():
                    if snapshot.repo_id != repository.repo_id:
                        continue
                    overview = json.loads(snapshot.payload_json)
                    matched = next(
                        (
                            row
                            for key in ("issues", "tracked_issues")
                            for row in overview.get(key, [])
                            if row.get("number") == issue_number
                        ),
                        {},
                    )
                    known_pr_number = (matched.get("pr") or {}).get("number")
                    break
        issue = github_client.get_issue(issue_number)
        if issue.number != issue_number:
            raise RuntimeError(f"Remote returned a different Issue than #{issue_number}.")
        observed_pr = None
        if known_pr_number is not None:
            load_pr_state = getattr(github_client, "get_pull_request_monitor_state", None)
            if load_pr_state is None:
                raise ValueError("This repository does not support lightweight PR refresh.")
            observed_pr = load_pr_state(known_pr_number)
        return record_confirmed_monitor_issue(
            store,
            repository,
            issue,
            observed_pr,
            claim_holder=_read_claim_holder(
                issue_number=issue_number,
                primary_label=_minimal_issue_snapshot(issue, repository.config).primary_label,
                config_labels=repository.config.labels,
                github_client=github_client,
            ),
        )


def record_confirmed_monitor_issue(
    store: IssueRefreshStore,
    repository: RepositoryRunContext,
    issue: IssueSummary,
    observed_pr: dict[str, Any] | None = None,
    *,
    claim_holder: dict[str, Any] | None = None,
) -> MonitorIssueRefresh:
    """复用写入后已确认的 GitHub 状态，不发起额外远端请求。"""
    with store.monitor_issue_refresh_lock(repository.repo_id, issue.number):
        existing = store.get_monitor_issue_refresh(repository.repo_id, issue.number)
        existing_issue = json.loads(existing.payload_json)["issue"] if existing else {}
        issue_payload = asdict(_minimal_issue_snapshot(issue, repository.config))
        issue_payload["pr"] = observed_pr if observed_pr is not None else existing_issue.get("pr")
        issue_payload["claim_holder"] = (
            merge_claim_holder(existing_issue.get("claim_holder"), claim_holder)
            if claim_holder is not None
            else existing_issue.get("claim_holder")
        )
        payload = {
            "issue": issue_payload,
            "display_name": repository.display_name,
            "base_branch": repository.config.git.base_branch,
            "remote": repository.config.git.remote,
            "labels": {
                "ready": repository.config.labels.ready,
                "running": repository.config.labels.running,
                "supervising": repository.config.labels.supervising,
                "review": repository.config.labels.review,
                "failed": repository.config.labels.failed,
                "blocked": repository.config.labels.blocked,
            },
        }
        entry = MonitorIssueRefresh(
            repository.repo_id,
            issue.number,
            json.dumps(payload, ensure_ascii=False),
            time_ns(),
        )
        store.save_monitor_issue_refresh(entry)
        return entry


def bind_monitor_issue_refresh_context(
    *,
    store: Any,
    repo_id: str,
    repo_path: Path,
    config: AppConfig,
) -> Token[_MonitorIssueRefreshBinding | None] | None:
    """为当前执行线程绑定本地监控卡片刷新目标。

    仅当 ``store`` 实现单 Issue 刷新写入接口时生效；测试中的轻量替身或
    ``None`` 保持无副作用。

    Args:
        store: 运行历史 / Console 存储实例。
        repo_id: 当前仓库标识。
        repo_path: 当前仓库本地路径。
        config: 当前生效的应用配置。

    Returns:
        可供 :func:`reset_monitor_issue_refresh_context` 恢复的令牌；未绑定时返回 ``None``。
    """
    if (
        store is None
        or not callable(getattr(store, "save_monitor_issue_refresh", None))
        or not callable(getattr(store, "monitor_issue_refresh_lock", None))
    ):
        return None
    repository = RepositoryRunContext(
        repo_id=repo_id,
        repo_path=repo_path,
        display_name=repo_id,
        config=config,
    )
    return _ACTIVE_MONITOR_REFRESH_BINDING.set(
        _MonitorIssueRefreshBinding(store=cast(IssueRefreshStore, store), repository=repository)
    )


def reset_monitor_issue_refresh_context(
    token: Token[_MonitorIssueRefreshBinding | None] | None,
) -> None:
    """恢复当前执行线程之前的本地监控刷新绑定。

    Args:
        token: :func:`bind_monitor_issue_refresh_context` 返回的令牌。
    """
    if token is not None:
        _ACTIVE_MONITOR_REFRESH_BINDING.reset(token)


def record_transitioned_monitor_issue(
    issue: IssueSummary,
    new_labels: Sequence[str],
    *,
    claim_holder: dict[str, Any] | None = None,
) -> None:
    """在工作流标签切换成功后同步更新本地 Console 单卡快照（零额外远端请求）。

    Args:
        issue: 标签切换前已读取的 Issue 摘要。
        new_labels: 写入 GitHub 后的完整标签列表。
        claim_holder: 本轮已确认的认领机器信息。
    """
    binding = _ACTIVE_MONITOR_REFRESH_BINDING.get()
    if binding is None:
        return
    updated_issue = replace(issue, labels=list(new_labels))
    try:
        record_confirmed_monitor_issue(
            binding.store, binding.repository, updated_issue, claim_holder=claim_holder
        )
    except Exception as exc:  # noqa: BLE001 - 本地监控同步为旁路，不得中断主流程。
        _logger.warning(
            "Could not sync local monitor card for %s#%d after label transition: %s",
            binding.repository.repo_id,
            issue.number,
            exc,
        )


def merge_claim_holder(previous: dict | None, observed: dict) -> dict:
    """同一轮认领保留缺失的租约字段；不同认领绝不继承旧租约。

    Args:
        previous: 已有观察。
        observed: 本次增量观察。

    Returns:
        按机器及开始时间隔离后的认领信息。
    """
    identity_fields = ("host", "machine_id", "claim_started_at")
    if (
        not previous
        or not observed.get("claim_started_at")
        or any(previous.get(key) != observed.get(key) for key in identity_fields)
    ):
        return dict(observed)
    merged = {**previous, **{key: value for key, value in observed.items() if value is not None}}
    previous_update = previous.get("lease_updated_at")
    observed_update = observed.get("lease_updated_at")
    if previous_update and observed_update:
        try:
            if datetime.fromisoformat(previous_update) > datetime.fromisoformat(observed_update):
                merged["lease_updated_at"] = previous_update
                merged["lease_ttl_seconds"] = previous.get("lease_ttl_seconds")
        except (TypeError, ValueError):
            pass
    return merged


def capture_claim_monitor_refresh(
    github_client: IGitHubClient, issue_number: int
) -> Callable[[], None] | None:
    """捕获执行线程的快照目标，供认领及后台续租线程刷新同一张卡片。

    Args:
        github_client: 读取可信租约的客户端。
        issue_number: 已认领的 Issue。

    Returns:
        隔离同步异常的刷新回调；未绑定 Console 时返回 None。
    """
    binding = _ACTIVE_MONITOR_REFRESH_BINDING.get()
    if binding is None:
        return None

    def refresh_claim() -> None:
        """读取 GitHub 确认的租约时间，不把本机时钟当作服务器证据。"""
        try:
            claim_holder = _read_claim_holder(
                issue_number=issue_number,
                primary_label=binding.repository.config.labels.running,
                config_labels=binding.repository.config.labels,
                github_client=github_client,
            )
            if claim_holder is None:
                return
            with binding.store.monitor_issue_refresh_lock(binding.repository.repo_id, issue_number):
                existing = binding.store.get_monitor_issue_refresh(
                    binding.repository.repo_id, issue_number
                )
                if existing is None:
                    # 全量扫描会收走已合并的增量行；下一次续租重新建立单卡观察。
                    refresh_monitor_issue(
                        binding.store,
                        github_client,
                        IssueRefreshTarget(binding.repository, issue_number),
                    )
                    return
                payload = json.loads(existing.payload_json)
                payload["issue"]["claim_holder"] = merge_claim_holder(
                    payload["issue"].get("claim_holder"), claim_holder
                )
                binding.store.save_monitor_issue_refresh(
                    replace(
                        existing,
                        payload_json=json.dumps(payload, ensure_ascii=False),
                        observed_ns=time_ns(),
                    )
                )
        except Exception as refresh_error:  # noqa: BLE001 - 展示旁路不能使续租失败。
            _logger.warning("Claim monitor refresh failed for #%d: %s", issue_number, refresh_error)

    return refresh_claim


def trigger_bound_monitor_issue_refresh(
    github_client: IGitHubClient,
    issue_number: int,
    *,
    pr_number: int | None = None,
) -> bool:
    """在当前执行上下文已绑定 Console 存储时，尽力刷新单条 Issue 快照。

    用于 ``daemon`` / ``recover`` 在关键状态跃迁点（开始认领、
    进入或离开 ``waiting_for_checks``、切换标签、运行结束）即时刷新单卡快照，
    异常仅记日志，绝不阻断主执行链。

    Args:
        github_client: 读取远端最新状态的 GitHub 客户端。
        issue_number: 需要刷新的 Issue 编号。
        pr_number: 已知的关联 PR 编号，可选。

    Returns:
        成功触发并完成单卡刷新返回 ``True``，未绑定或刷新失败返回 ``False``。
    """
    binding = _ACTIVE_MONITOR_REFRESH_BINDING.get()
    if binding is None:
        return False
    try:
        refresh_monitor_issue(
            binding.store,
            github_client,
            IssueRefreshTarget(
                binding.repository,
                issue_number,
                pr_number=pr_number,
            ),
        )
        return True
    except Exception as refresh_error:  # noqa: BLE001 - 展示旁路不能阻断主流程。
        _logger.warning(
            "Bound monitor issue refresh failed for %s#%d: %s",
            binding.repository.repo_id,
            issue_number,
            refresh_error,
        )
        return False
