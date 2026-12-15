"""GitHub workflow label synchronization and authorization operations."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol, Sequence

from backend.core.shared.models.agent_runner import CommandResult


class _WorkflowClient(Protocol):
    """工作流标签操作依赖的 GitHub 客户端能力。"""

    repo_path: Path

    def _run_with_retry(
        self, command: Sequence[str], *, cwd: Path, check: bool = True
    ) -> CommandResult: ...

    def _get_owner_repo(self) -> str: ...


def sync_workflow_labels(client: _WorkflowClient, label_names: Sequence[str]) -> None:
    """为当前仓库定义创建可供 Issue 绑定的工作流标签。"""
    for label_name in sorted(set(label_names)):
        client._run_with_retry(
            [
                "gh",
                "label",
                "create",
                label_name,
                "--color",
                "6f42c1",
                "--description",
                "KedaCode 持久工作流选择",
                "--force",
            ],
            cwd=client.repo_path,
        )


def get_issue_label_actor_permission(
    client: _WorkflowClient, issue_number: int, label_name: str
) -> tuple[str, str] | None:
    """读取工作流标签最近添加者并核实其当前仓库权限。"""
    owner_repo = client._get_owner_repo()
    events_result = client._run_with_retry(
        [
            "gh",
            "api",
            "--paginate",
            "--slurp",
            f"repos/{owner_repo}/issues/{issue_number}/events?per_page=100",
        ],
        cwd=client.repo_path,
    )
    try:
        page_groups = json.loads(events_result.stdout or "[]")
        events = [event for page in page_groups for event in page]
    except (TypeError, ValueError) as exc:
        raise ValueError("GitHub returned invalid Issue event history.") from exc

    matching_events = [
        event
        for event in events
        if event.get("event") in {"labeled", "unlabeled"}
        and (event.get("label") or {}).get("name") == label_name
    ]
    if any(
        not isinstance(event.get("created_at"), str) or not event["created_at"]
        for event in matching_events
    ):
        return None
    latest_event = (
        max(reversed(matching_events), key=lambda event: event["created_at"])
        if matching_events
        else None
    )
    if latest_event is None or latest_event["event"] != "labeled":
        return None
    latest_actor = latest_event.get("actor") or {}
    label_actor = latest_actor.get("login")
    if not isinstance(label_actor, str) or not label_actor:
        return None

    if latest_actor.get("type") == "Bot" or label_actor.endswith("[bot]"):
        return None
    permission_result = client._run_with_retry(
        [
            "gh",
            "api",
            f"repos/{owner_repo}/collaborators/{label_actor}/permission",
        ],
        cwd=client.repo_path,
        check=False,
    )
    if permission_result.return_code != 0:
        return label_actor, "unknown"
    try:
        permission_payload = json.loads(permission_result.stdout or "{}")
    except ValueError as exc:
        raise ValueError("GitHub returned invalid collaborator permission data.") from exc
    permission = permission_payload.get("permission")
    return label_actor, permission if isinstance(permission, str) else "unknown"
