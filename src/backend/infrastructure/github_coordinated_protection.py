"""从 GitHub 只读检查协调合并所需的分支保护事实。"""

from __future__ import annotations

from urllib.parse import quote

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.github_coordinated_writer import (
    GitHubCoordinatedWriter,
    IGitHubCoordinatedTransport,
)


def _is_enabled_as(value: object, expected: bool) -> bool | None:
    if not isinstance(value, dict) or type(value.get("enabled")) is not bool:
        return None
    return value["enabled"] is expected


def _is_app_only(value: object, app_id: int) -> bool | None:
    if not isinstance(value, dict):
        return None
    users, teams, apps = value.get("users"), value.get("teams"), value.get("apps")
    if (
        not isinstance(users, list)
        or not isinstance(teams, list)
        or not isinstance(apps, list)
        or any(not isinstance(app, dict) or type(app.get("id")) is not int for app in apps)
    ):
        return None
    return not users and not teams and len(apps) == 1 and apps[0]["id"] == app_id


def _are_reviews_required(value: object) -> bool | None:
    if not isinstance(value, dict):
        return None
    count = value.get("required_approving_review_count")
    stale = value.get("dismiss_stale_reviews")
    bypass = value.get("bypass_pull_request_allowances")
    if type(count) is not int or type(stale) is not bool or not isinstance(bypass, dict):
        return None
    groups = [bypass.get(kind) for kind in ("users", "teams", "apps")]
    if any(not isinstance(group, list) for group in groups):
        return None
    return count >= 1 and stale and not any(groups)


def _are_checks_required(value: object) -> bool | None:
    if not isinstance(value, dict) or type(value.get("strict")) is not bool:
        return None
    contexts, checks = value.get("contexts", []), value.get("checks", [])
    if not isinstance(contexts, list) or not isinstance(checks, list):
        return None
    if any(not isinstance(context, str) or not context for context in contexts):
        return None
    if any(
        not isinstance(check, dict)
        or not isinstance(check.get("context"), str)
        or not check["context"]
        for check in checks
    ):
        return None
    return value["strict"] and bool(contexts or checks)


class GitHubProtectionInspector:
    """核查可观察的经典分支保护，不声称凭据或在途写入已被约束。"""

    def __init__(self, transport: IGitHubCoordinatedTransport, writer_app_id: int) -> None:
        """绑定服务配置中的 GitHub App 稳定编号。"""
        if type(writer_app_id) is not int or writer_app_id < 1:
            raise ValueError("GitHub App identity is required.")
        self._transport = transport
        self._writer_app_id = writer_app_id

    def _read(self, member: dict[str, object]) -> dict[str, bool | None]:
        path = GitHubCoordinatedWriter.repository_path(member)
        branch = quote(member["base"], safe="")
        repository = self._transport.send("GET", path)
        protection = self._transport.send("GET", f"{path}/branches/{branch}/protection")
        rules = self._transport.send("GET", f"{path}/rules/branches/{branch}")
        if (
            repository.status != 200
            or protection.status != 200
            or rules.status != 200
            or not isinstance(repository.body, dict)
            or not isinstance(protection.body, dict)
            or not isinstance(rules.body, list)
        ):
            raise CoordinationAuthorityError("GitHub protection is unavailable.")
        repo, branch_rules = repository.body, protection.body
        name, node = repo.get("full_name"), repo.get("node_id")
        identity = (
            None
            if not isinstance(name, str) or not isinstance(node, str)
            else (
                name.casefold() == member["repository"].casefold()
                and node == member["repository_node_id"]
            )
        )
        auto_merge = repo.get("allow_auto_merge")
        return {
            "repository_identity": identity,
            "native_auto_merge_disabled": None if type(auto_merge) is not bool else not auto_merge,
            "administrators_enforced": _is_enabled_as(branch_rules.get("enforce_admins"), True),
            "restricted_to_app": _is_app_only(
                branch_rules.get("restrictions"), self._writer_app_id
            ),
            "reviews_required": _are_reviews_required(
                branch_rules.get("required_pull_request_reviews")
            ),
            "checks_required": _are_checks_required(branch_rules.get("required_status_checks")),
            "force_push_disabled": _is_enabled_as(branch_rules.get("allow_force_pushes"), False),
            "deletion_disabled": _is_enabled_as(branch_rules.get("allow_deletions"), False),
            "no_other_rulesets": True if not rules.body else None,
        }

    def inspect(self, member: dict[str, object]) -> dict[str, object]:
        """重复读取以识别漂移，缺失项为未知，竞争写者为不满足。"""
        try:
            first = self._read(member)
            second = self._read(member)
            if first != second:
                raise CoordinationAuthorityError("GitHub protection changed during inspection.")
            state = (
                "unmet"
                if False in first.values()
                else ("unknown" if None in first.values() else "verified")
            )
            checks: dict[str, bool | None] = first
        except (CoordinationAuthorityError, OSError, ValueError, TypeError, KeyError):
            state, checks = "unknown", {}
        return {
            "protection_state": state,
            "checks": checks,
            "credential_exclusivity": "unknown",
            "in_flight_writes": "unknown",
        }
