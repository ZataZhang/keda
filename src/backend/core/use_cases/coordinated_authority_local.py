"""协调服务独立核对登记仓库和已批准提交的禁改差异。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import time
from hashlib import sha256

from backend.core.shared.interfaces.coordinated_authority_host import (
    ICoordinatedGitDiff,
    ICoordinatedIssueReader,
)
from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.shared.prd_checklist import parse_prd_checklist
from backend.core.use_cases import coordinated_merge_dependencies
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.agent_runner_events import extract_pr_branch_from_comments
from backend.core.use_cases.agent_runner_feedback import extract_prd_path, resolve_prd_archive_path
from backend.core.use_cases.agent_runner_merge_authorization import (
    auto_merge_authorization_sources,
    can_auto_merge_issue,
    issue_carries_prd_auto_merge_label,
)
from backend.core.use_cases.agent_runner_pr_body_contract import has_contract_annotation
from backend.core.use_cases.agent_runner_publish import is_forbidden_path
from backend.core.use_cases.agent_runner_validation_checklist import (
    find_unrecognized_validation_block_marker,
    parse_validation_checklist_state,
)
from backend.core.use_cases.agent_runner_validation_parsing import validation_required
from backend.core.use_cases.coordinated_merge_policy import coordinated_policy_digest


@dataclass(frozen=True)
class RegisteredDependencyReaders:
    """服务端独立读取托管依赖及本地 Git 对象的组合。"""

    create_client: Callable[[dict[str, object], RepositoryRunContext], IGitHubClient]
    process_runner: IProcessRunner


class RegisteredFinalScan:
    """使用服务进程自身的登记解析器，不接受计划指定的本地路径或规则。"""

    def __init__(
        self,
        resolve_registered: Callable[[dict[str, object]], RepositoryRunContext | None],
        git_diff: ICoordinatedGitDiff,
    ) -> None:
        """绑定服务端登记查询及只读 Git 端口。"""
        self._resolve_registered = resolve_registered
        self._git_diff = git_diff

    def inspect(self, member: dict[str, object]) -> bool | None:
        """策略和登记稳定时返回终扫结果，其余情况保持未知。"""
        head, base, expected = (
            member.get("head"),
            member.get("base_head"),
            member.get("local_policy_digest"),
        )
        if not all(isinstance(value, str) for value in (head, base, expected)):
            return None
        try:
            before = self._resolve_registered(member)
            if (
                before is None
                or before.repo_id != member.get("repo_id")
                or coordinated_policy_digest(before.config) != expected
            ):
                return None
            repository = before.repo_path.resolve(strict=True)
            paths = self._git_diff.changed_paths(repository, base, head)
            after = self._resolve_registered(member)
            if (
                paths is None
                or after is None
                or after.repo_id != before.repo_id
                or after.repo_path.resolve(strict=True) != repository
                or coordinated_policy_digest(after.config) != expected
            ):
                return None
            return not any(is_forbidden_path(path, before.config) for path in paths)
        except Exception:  # noqa: BLE001 - 登记、Git 或策略未知时禁止推断通过。
            return None


class RegisteredSourceVerification:
    """从私有登记、当前 Issue 和固定 Git 对象独立复核来源。"""

    def __init__(
        self,
        resolve_registered: Callable[[dict[str, object]], RepositoryRunContext | None],
        issues: ICoordinatedIssueReader,
        git: ICoordinatedGitDiff,
        *,
        dependency_readers: RegisteredDependencyReaders | None = None,
    ) -> None:
        """绑定服务端登记、固定托管读取器和只读 Git 端口。"""
        self._resolve_registered = resolve_registered
        self._issues = issues
        self._git = git
        self._dependency_readers = dependency_readers

    def inspect_plan(self, members: list[dict[str, object]]) -> bool | None:
        """以服务端 Issue 声明复核组内硬依赖、顺序和环。"""
        try:
            observations = []
            declarations = {}
            for member in members:
                registered = self._resolve_registered(member)
                observation = self._issues.read_issue(member)
                if (
                    registered is None
                    or observation is None
                    or registered.repo_id != member.get("repo_id")
                    or coordinated_policy_digest(registered.config)
                    != member.get("local_policy_digest")
                ):
                    return None
                declaration = parse_dependency_marker(observation.issue.body)
                if declaration is not None:
                    declarations[registered.repo_id] = declaration
                observations.append((registered, observation))
            for member, (registered, observation) in zip(members, observations, strict=True):
                current = self._resolve_registered(member)
                if (
                    current is None
                    or current.repo_id != registered.repo_id
                    or current.repo_path.resolve(strict=True)
                    != registered.repo_path.resolve(strict=True)
                    or coordinated_policy_digest(current.config)
                    != member.get("local_policy_digest")
                    or self._issues.read_issue(member) != observation
                ):
                    return None
            return not coordinated_merge_dependencies.plan_dependency_blockers(
                members, declarations
            )
        except Exception:  # noqa: BLE001 - 任一成员或声明未知均不能推断组内安全。
            return None

    def inspect(self, member: dict[str, object]) -> dict[str, bool | None]:
        """仅在来源与唯一受支持的本地验证均可复核时报告通过。"""
        observed, _ = self.inspect_with_expiry(member)
        return observed

    def inspect_with_expiry(
        self, member: dict[str, object]
    ) -> tuple[dict[str, bool | None], float]:
        """返回来源观察及最早失效时间，供整组检查结束后复核。"""
        expiries: list[float] = []
        observed = self._inspect(member, expiries)
        expires_at = min(expiries, default=float("inf"))
        if time.time() >= expires_at:
            return {"source_verified": None, "local_verification": None}, expires_at
        return observed, expires_at

    def _inspect(self, member: dict[str, object], expiries: list[float]) -> dict[str, bool | None]:
        result: dict[str, bool | None] = {"source_verified": None, "local_verification": None}
        try:
            before = self._resolve_registered(member)
            observation = self._issues.read_issue(member)
            head, base = member.get("head"), member.get("base_head")
            if (
                before is None
                or observation is None
                or before.repo_id != member.get("repo_id")
                or coordinated_policy_digest(before.config) != member.get("local_policy_digest")
                or not isinstance(head, str)
                or not isinstance(base, str)
            ):
                return result
            config = before.config
            issue = observation.issue
            comment_bodies = []
            for trusted, body in observation.comments:
                if extract_pr_branch_from_comments([body]) is not None:
                    if not trusted:
                        return result
                    comment_bodies.append(body)
            if extract_pr_branch_from_comments(comment_bodies) != observation.pr_branch:
                return result
            anchor = extract_prd_path(issue.body)
            authorized = (
                issue.state.upper() == "OPEN"
                and config.labels.review in issue.labels
                and can_auto_merge_issue(issue, config)
            )
            sources = auto_merge_authorization_sources(issue, config)
            if (
                not authorized
                or not sources
                or (issue_carries_prd_auto_merge_label(issue, config) and anchor is None)
                or sources != member.get("authorization_sources")
                or anchor != member.get("prd_anchor")
            ):
                result["source_verified"] = False
            elif anchor is None:
                result["source_verified"] = member.get("prd_fingerprint") is None
            else:
                archive = resolve_prd_archive_path(anchor)
                if archive is None and anchor.startswith("tasks/archive/"):
                    archive = anchor
                if archive is None:
                    return result
                if (
                    anchor != archive
                    and self._git.read_blob(before.repo_path, head, anchor) is not None
                ):
                    result["source_verified"] = False
                    result["local_verification"] = False
                    return result
                content = self._git.read_blob(before.repo_path, head, archive)
                if content is None:
                    return result
                fingerprint = sha256(
                    json.dumps([anchor, content], ensure_ascii=False, separators=(",", ":")).encode(
                        "utf-8"
                    )
                ).hexdigest()
                if fingerprint != member.get("prd_fingerprint"):
                    result["source_verified"] = False
                elif (
                    not issue_carries_prd_auto_merge_label(issue, config)
                    and parse_prd_checklist(content).human_pending_items
                ):
                    result["source_verified"] = False
                else:
                    result["source_verified"] = True
            if result["source_verified"] is True:
                declaration = parse_dependency_marker(issue.body)
                if declaration is None:
                    result["source_verified"] = (
                        member.get("source_fingerprint")
                        == coordinated_merge_dependencies.COORDINATED_NO_SOURCE_FINGERPRINT
                    )
                elif self._dependency_readers is None:
                    result["source_verified"] = None
                else:
                    dependency_facts, dependency_blockers, _, expires_at = (
                        coordinated_merge_dependencies.observe_coordinated_dependencies(
                            coordinated_merge_dependencies.CoordinatedDependencyRequest(
                                issue=issue,
                                client=self._dependency_readers.create_client(member, before),
                                config=config,
                                repository_path=before.repo_path,
                                repository=str(member["repository"]),
                                repository_node_id=str(member["repository_node_id"]),
                                pr=int(member["pr"]),
                                target_branch=str(member["base"]),
                                head=head,
                                base=base,
                                process_runner=self._dependency_readers.process_runner,
                                # 工作树内候选报告没有服务端独立证明时不能作为跨仓 Stack 授权。
                                stack_worktree=None,
                            )
                        )
                    )
                    if dependency_blockers:
                        result["source_verified"] = None
                    else:
                        expiries.append(expires_at)
                        result["source_verified"] = dependency_facts.get(
                            "source_fingerprint"
                        ) == member.get("source_fingerprint") and isinstance(
                            member.get("source_fingerprint"), str
                        )
            if result["source_verified"] is False:
                result["local_verification"] = False
            elif result["source_verified"] is True and (
                has_contract_annotation(observation.pr_body)
                or find_unrecognized_validation_block_marker(observation.pr_body)
            ):
                result["local_verification"] = False
            elif result["source_verified"] is True and (
                config.runner.verification_commands == ("git diff --check",)
                and config.runner.pre_commit_verification_command is None
                and not validation_required(issue.body, config)
            ):
                checklist = parse_validation_checklist_state(observation.pr_body)
                if checklist is not None and (
                    checklist.unchecked_count or checklist.checked_count < checklist.total
                ):
                    result["local_verification"] = False
                else:
                    result["local_verification"] = self._git.diff_check(
                        before.repo_path, base, head
                    )
            after = self._resolve_registered(member)
            if (
                self._issues.read_issue(member) != observation
                or after is None
                or after.repo_id != before.repo_id
                or after.repo_path.resolve(strict=True) != before.repo_path.resolve(strict=True)
                or coordinated_policy_digest(after.config) != member.get("local_policy_digest")
            ):
                return {"source_verified": None, "local_verification": None}
            return result
        except Exception:  # noqa: BLE001 - 读取、验证或登记变化均不得推断授权。
            return {"source_verified": None, "local_verification": None}
