"""装配独立协调服务；资格由服务端用例和托管适配器检查。"""

from __future__ import annotations

from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedPrincipal
from backend.core.shared.interfaces.coordinated_merge_authority import ICoordinatedMergeAuthority
from backend.core.shared.models.coordinated_authority import CoordinatedAuthorityServerSettings
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.use_cases.agent_runner_factory import resolve_repository_targets
from backend.core.use_cases.coordinated_authority_local import (
    RegisteredDependencyReaders,
    RegisteredFinalScan,
    RegisteredSourceVerification,
)
from backend.core.use_cases.coordinated_authority_service import CoordinatedAuthorityService
from backend.infrastructure.config.coordinated_authority_server import (
    load_coordinated_authority_server_settings,
)
from backend.infrastructure.coordinated_authority_runtime import (
    create_authority_git_diff_reader,
    create_coordinated_authority_components,
    load_authority_runner_settings,
)
from backend.infrastructure.process_runner import SubprocessRunner

__all__ = ["create_coordinated_authority_server", "load_coordinated_authority_server_settings"]


def _registered_scan_target(member: dict[str, object]) -> RepositoryRunContext | None:
    """只允许服务机器中唯一启用且显式登记的仓库身份。"""
    repository, repo_id = member.get("repository"), member.get("repo_id")
    if not isinstance(repository, str) or not isinstance(repo_id, str):
        return None
    settings = load_authority_runner_settings()
    matching = [
        key
        for key, entry in settings.repositories.items()
        if entry.enabled
        and entry.platform == "github"
        and isinstance(entry.github_repo, str)
        and entry.github_repo.casefold() == repository.casefold()
    ]
    if matching != [repo_id]:
        return None
    return resolve_repository_targets(settings, repo_id=repo_id)[0]


def create_coordinated_authority_server(
    settings: CoordinatedAuthorityServerSettings,
) -> tuple[ICoordinatedMergeAuthority, str]:
    """装配受信账本、GitHub 适配器和单一认证范围。"""
    ledger, host, client_token = create_coordinated_authority_components(settings)
    git_reader = create_authority_git_diff_reader()
    host.bind_final_scan(RegisteredFinalScan(_registered_scan_target, git_reader))
    host.bind_source_verification(
        RegisteredSourceVerification(
            _registered_scan_target,
            host,
            git_reader,
            dependency_readers=RegisteredDependencyReaders(
                host.dependency_reader, SubprocessRunner()
            ),
        )
    )
    principal = CoordinatedPrincipal(
        settings.principal,
        settings.repository_nodes,
        settings.can_approve,
        settings.can_execute,
    )
    return CoordinatedAuthorityService(ledger, host, principal), client_token
