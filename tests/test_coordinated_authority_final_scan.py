"""服务端使用自身登记的真实 Git 对象和策略执行只读禁改终扫。"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedPrincipal
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.use_cases import coordinated_authority_factory
from backend.core.use_cases.coordinated_authority_local import RegisteredFinalScan
from backend.core.use_cases.coordinated_merge_policy import coordinated_policy_digest
from backend.infrastructure.coordinated_authority_git import CoordinatedGitDiffReader
from backend.infrastructure.github_coordinated_host import GitHubCoordinatedHost
from tests.test_coordinated_merge_final_source import _git
from tests.test_cross_repo_candidate import _app_config
from tests.test_github_coordinated_protection import _Transport


def _commit(repo: Path, names: tuple[str, ...], parent: str | None = None) -> str:
    blob = _git(repo, "hash-object", "-w", "--stdin", input_text="fixture\n")
    tree = _git(
        repo,
        "mktree",
        input_text="".join(f"100644 blob {blob}\t{name}\n" for name in sorted(names)),
    )
    args = ("commit-tree", tree) if parent is None else ("commit-tree", tree, "-p", parent)
    return _git(repo, *args, input_text="fixture commit\n")


def test_final_scan_reads_approved_git_objects_and_blocks_removed_forbidden_path(
    tmp_path: Path, monkeypatch
) -> None:
    """忽略环境注入且复核重命名前路径，远端引用保持不变。"""
    repo = tmp_path / "authority.git"
    _git(tmp_path, "init", "--bare", str(repo))
    base = _commit(repo, (".env", "keep.txt"))
    blocked_head = _commit(repo, ("keep.txt", "safe.txt"), base)
    clean_base = _commit(repo, ("keep.txt",))
    clean_head = _commit(repo, ("keep.txt", "safe.txt"), clean_base)
    _git(repo, "update-ref", "refs/heads/main", base)
    config = _app_config()
    context = RepositoryRunContext("alpha", "Alpha", repo, config)
    scan = RegisteredFinalScan(lambda _member: context, CoordinatedGitDiffReader())
    member = {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "head": blocked_head,
        "base_head": base,
        "local_policy_digest": coordinated_policy_digest(config),
    }
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "untrusted.git"))
    assert scan.inspect(member) is False
    clean = {**member, "head": clean_head, "base_head": clean_base}
    assert scan.inspect(clean) is True
    assert scan.inspect({**clean, "head": "f" * 40}) is None
    assert scan.inspect({**clean, "local_policy_digest": "0" * 64}) is None
    monkeypatch.delenv("GIT_DIR")
    assert _git(repo, "rev-parse", "refs/heads/main") == base


def test_final_scan_rechecks_registered_policy_and_path_drift(tmp_path: Path) -> None:
    """扫描期间登记目标、策略或可读性变化时必须返回未知。"""
    repo = tmp_path / "authority.git"
    _git(tmp_path, "init", "--bare", str(repo))
    base = _commit(repo, ("keep.txt",))
    head = _commit(repo, ("keep.txt", "safe.txt"), base)
    config = _app_config()
    original = RepositoryRunContext("alpha", "Alpha", repo, config)
    changed = replace(original, repo_path=tmp_path / "other.git")
    observations = iter((original, changed))
    scan = RegisteredFinalScan(lambda _member: next(observations), CoordinatedGitDiffReader())
    member = {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "head": head,
        "base_head": base,
        "local_policy_digest": coordinated_policy_digest(config),
    }
    assert scan.inspect(member) is None


def test_missing_git_object_does_not_trigger_promisor_fetch(tmp_path: Path) -> None:
    """负控证明缺失对象会触发普通 Git 懒取，产品终扫不得访问该远端。"""
    repo = tmp_path / "partial"
    repo.mkdir()
    _git(repo, "init")
    base = _commit(repo, ("keep.txt",))
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - HTTP 服务器固定接口。
            requests.append(self.path)
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        _git(repo, "config", "remote.origin.url", f"http://127.0.0.1:{server.server_port}/repo")
        _git(repo, "config", "remote.origin.promisor", "true")
        _git(repo, "config", "extensions.partialClone", "origin")
        missing = "f" * 40
        environment = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull}
        negative = subprocess.run(
            ["git", "-C", str(repo), "cat-file", "-e", f"{missing}^{{commit}}"],
            env=environment,
            capture_output=True,
            timeout=20,
            check=False,
        )
        assert negative.returncode != 0
        assert requests, "negative control must reach the isolated promisor remote"
        print("negative-control: ordinary Git contacted the isolated promisor remote")
        requests.clear()
        assert CoordinatedGitDiffReader().changed_paths(repo, base, missing) is None
        assert requests == []
        print("product scan: missing object is unknown; remote requests remain zero")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_final_scan_does_not_let_git_config_hide_submodule_changes(tmp_path: Path) -> None:
    """仓库 diff 配置不得隐藏禁改路径上的子模块指针变化。"""
    repo = tmp_path / "authority.git"
    _git(tmp_path, "init", "--bare", str(repo))
    old_target = _commit(repo, ("old.txt",))
    new_target = _commit(repo, ("new.txt",), old_target)
    base_tree = _git(repo, "mktree", input_text=f"160000 commit {old_target}\t.env\n")
    head_tree = _git(repo, "mktree", input_text=f"160000 commit {new_target}\t.env\n")
    base = _git(repo, "commit-tree", base_tree, input_text="base\n")
    head = _git(repo, "commit-tree", head_tree, "-p", base, input_text="head\n")
    _git(repo, "config", "diff.ignoreSubmodules", "all")
    config = _app_config()
    context = RepositoryRunContext("alpha", "Alpha", repo, config)
    member = {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "head": head,
        "base_head": base,
        "local_policy_digest": coordinated_policy_digest(config),
    }
    scanner = RegisteredFinalScan(lambda _member: context, CoordinatedGitDiffReader())
    assert scanner.inspect(member) is False


def test_product_host_reports_real_git_final_scan_without_claiming_exclusivity(
    tmp_path: Path,
) -> None:
    """产品托管适配器返回独立终扫事实，但其他未知门禁仍阻止批准。"""
    repo = tmp_path / "authority.git"
    _git(tmp_path, "init", "--bare", str(repo))
    base = _commit(repo, ("keep.txt",))
    head = _commit(repo, ("keep.txt", "safe.txt"), base)
    config = _app_config()
    context = RepositoryRunContext("alpha", "Alpha", repo, config)
    member = {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "pr": 2,
        "base": "main",
        "head": head,
        "base_head": base,
        "local_policy_digest": coordinated_policy_digest(config),
    }
    transport = _Transport()
    transport.review.update(headRefOid=head, baseRefOid=base)
    transport.review["statusCheckRollup"]["commit"]["oid"] = head
    host = GitHubCoordinatedHost(transport, 77, 117, "policy-v1")
    host.bind_final_scan(RegisteredFinalScan(lambda _member: context, CoordinatedGitDiffReader()))
    principal = CoordinatedPrincipal("operator", frozenset({"NODE_A"}), True, True)
    result = host.assess({"digest": "d" * 64, "members": [member]}, [0], principal)
    assert result["members"][0]["evidence"]["final_forbidden_scan"] is True
    assert result["writer_control"]["exclusive_writer"] is None
    assert result["members"][0]["evidence"]["local_verification"] is None

    blocked = _commit(repo, (".env", "keep.txt"), base)
    member["head"] = blocked
    transport.review["headRefOid"] = blocked
    transport.review["statusCheckRollup"]["commit"]["oid"] = blocked
    result = host.assess({"digest": "e" * 64, "members": [member]}, [0], principal)
    assert result["members"][0]["evidence"]["final_forbidden_scan"] is False


def test_service_registry_rejects_ambiguous_or_unregistered_repositories(monkeypatch) -> None:
    """服务端仅以机器登记解析唯一仓库，不能由计划自选 checkout。"""
    first = SimpleNamespace(enabled=True, platform="github", github_repo="example/alpha")
    second = SimpleNamespace(enabled=True, platform="github", github_repo="EXAMPLE/ALPHA")
    settings = SimpleNamespace(repositories={"alpha": first})
    context = object()
    monkeypatch.setattr(
        coordinated_authority_factory, "load_authority_runner_settings", lambda: settings
    )
    monkeypatch.setattr(
        coordinated_authority_factory,
        "resolve_repository_targets",
        lambda *_args, **_kwargs: [context],
    )
    member = {"repo_id": "alpha", "repository": "example/alpha"}
    assert coordinated_authority_factory._registered_scan_target(member) is context
    assert (
        coordinated_authority_factory._registered_scan_target({**member, "repo_id": "beta"}) is None
    )
    settings.repositories["another"] = second
    assert coordinated_authority_factory._registered_scan_target(member) is None


def test_real_private_registry_is_reloaded_and_permissions_fail_closed(
    tmp_path: Path, monkeypatch
) -> None:
    """服务实际读取私有机器登记，并在权限或登记被撤销时停止。"""
    if os.name == "nt":
        pytest.skip("Windows registry ACL verification is not implemented")
    repo = tmp_path / "alpha"
    repo.mkdir()
    _git(repo, "init")
    base = _commit(repo, ("keep.txt",))
    head = _commit(repo, ("keep.txt", "safe.txt"), base)
    _git(repo, "update-ref", "refs/heads/main", base)
    registry = tmp_path / "registry.toml"
    registry.write_text(
        f'[agent_runner.repositories.alpha]\npath = "{repo.as_posix()}"\n'
        'github_repo = "example/alpha"\nenabled = true\n',
        encoding="utf-8",
    )
    registry.chmod(0o600)
    monkeypatch.setenv("KEDACODE_CONFIG", str(registry))
    monkeypatch.setenv("HOME", str(tmp_path))
    member = {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "head": head,
        "base_head": base,
    }
    context = coordinated_authority_factory._registered_scan_target(member)
    assert context is not None
    member["local_policy_digest"] = coordinated_policy_digest(context.config)
    scanner = RegisteredFinalScan(
        coordinated_authority_factory._registered_scan_target, CoordinatedGitDiffReader()
    )
    assert scanner.inspect(member) is True
    registry.chmod(0o644)
    assert scanner.inspect(member) is None
    registry.chmod(0o600)
    registry.write_text(
        registry.read_text(encoding="utf-8").replace("enabled = true", "enabled = false"),
        encoding="utf-8",
    )
    assert scanner.inspect(member) is None
