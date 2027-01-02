"""为合并队列保留发送前的身份，回执不明时只允许读回。"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import PullRequestContext
from backend.core.shared.models.product_identity import state_home


@dataclass(frozen=True)
class MergeReceipt:
    """只记录已通过合并门禁的一次请求，不保存授权或审核结论。"""

    number: int
    branch: str
    head: str
    url: str
    method: str

    @staticmethod
    def location(root: Path, issue_number: int) -> Path:
        """按仓库根目录和工单隔离未确认的合并。"""
        key = hashlib.sha256(os.fsencode(root.resolve())).hexdigest()
        return state_home() / "merge-receipts" / key / f"{issue_number}.json"

    @classmethod
    def reserve(cls, path: Path, number: int, pr: PullRequestContext, method: str) -> bool:
        """先独占落盘再允许发送，文件残缺也不重新发起。"""
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as stream:
                json.dump(asdict(cls(number, pr.branch, pr.head_sha, pr.pr_url, method)), stream)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            return False
        return True

    @classmethod
    def confirmed(cls, path: Path, client: IGitHubClient, base: str) -> bool:
        """严格核对原分支、提交、目标分支和托管端的合入记录。"""
        try:
            receipt = cls(**json.loads(path.read_text(encoding="utf-8")))
            remote = client.get_pull_request_context_by_number(receipt.number, require_success=True)
            return bool(
                remote
                and remote.number == receipt.number
                and remote.head_sha == receipt.head
                and remote.branch == receipt.branch
                and remote.pr_url == receipt.url
                and remote.merge_commit_sha
                and remote.merged_base == base
                and client.find_merged_pr_by_head(receipt.branch, require_success=True)
                == receipt.url
                and receipt._confirm_operation(client)
            )
        except (ValueError, TypeError, OSError, RuntimeError):
            return False

    def _confirm_operation(self, client: IGitHubClient) -> bool:
        from backend.core.shared.models.runner_recovery import OperationState
        from backend.core.shared.models.runner_recovery_operations import merge_intent
        from backend.core.use_cases.active_issue_etag_poller import parse_repo_slug_from_issue_url

        store = getattr(client, "recovery_store", None)
        if store is None:
            return True
        slug = parse_repo_slug_from_issue_url(self.url)
        if not slug:
            return False
        intent = merge_intent(slug, self.number, self.method, self.head)
        record = store.get_operation(intent.operation_key)
        if not record:
            return False
        if record.state == OperationState.CONFIRMED:
            return True
        return store.transition_operation(
            intent.operation_key,
            [OperationState.UNKNOWN, OperationState.IN_FLIGHT],
            OperationState.CONFIRMED,
            remote_reference=f"pr:{self.number}:merged",
        )
