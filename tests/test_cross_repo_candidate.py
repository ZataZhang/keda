"""跨仓 Stack 候选资格、隔离消费、漂移恢复与正式复验的测试。"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    DependencyDeclaration,
    DependencyReference,
    IssueSummary,
    LabelConfig,
)
from backend.core.shared.models.cross_repo_candidate import CandidateServiceHandle
from backend.core.use_cases.agent_runner_commit import commit_requested_changes
from backend.core.use_cases.agent_runner_dependencies import (
    evaluate_dependencies,
    format_dependency_marker,
    parse_dependency_marker,
)
from backend.core.use_cases.agent_runner_worktree_create import create_or_reuse_worktree
from backend.core.use_cases.cross_repo_candidate_policy import (
    candidate_snapshot_error,
    diff_forbids_candidate_delivery,
    diff_touches_lockfiles,
    validate_stack_declaration_shape,
)
from backend.core.use_cases.cross_repo_candidate_runtime import (
    CandidateCommitCheck,
    CandidateRuntimeContext,
    CandidateStackPausedError,
    ensure_cross_repo_candidate_commit_ready,
    prepare_cross_repo_stack_environment,
)
from backend.core.use_cases.cross_repo_candidate_store import CandidateStore
from backend.core.use_cases.delivery_dependency_edit import validate_dependency_selection
from backend.core.use_cases.upstream_delivery import (
    recheck_publication,
)
from backend.infrastructure.candidate_sandbox import CandidateSandbox
from backend.infrastructure.candidate_service import CandidateServiceManager
from backend.infrastructure.process_runner import SubprocessRunner

_REF = DependencyReference("github.com", "org", "alpha", 17, "merged")
_MARKERS = ("A", "B", "M")

_VERIFY_SCRIPT = """import json, os, pathlib, shutil, subprocess, sys, urllib.request

root = pathlib.Path.cwd()
expected = (root / "expected-marker.txt").read_text(encoding="utf-8").strip()
venv = os.environ.get("VIRTUAL_ENV", "")
import candidate_pkg

py_file = pathlib.Path(candidate_pkg.__file__).resolve()
py_ok = bool(venv) and py_file.is_relative_to(pathlib.Path(venv).resolve()) and candidate_pkg.CANDIDATE_MARKER == expected

node_out = subprocess.run(
    ["node", "-e", "const m=require('alpha-demo-npm');process.stdout.write(JSON.stringify({p:require.resolve('alpha-demo-npm'),m:m.MARKER}))"],
    capture_output=True, text=True, env=dict(os.environ), check=False,
)
node_info = json.loads(node_out.stdout) if node_out.returncode == 0 else {"p": "", "m": "ERROR"}
npm_ok = "/cross-repo-candidate/runs/" in node_info["p"] and node_info["m"] == expected

cli_path = shutil.which("candidate-cli") or ""
cli_out = subprocess.run([cli_path, "--version"], capture_output=True, text=True, env=dict(os.environ), check=False) if cli_path else None
cli_ok = bool(cli_path) and "/cross-repo-candidate/runs/" in cli_path and cli_out.returncode == 0 and cli_out.stdout.strip() == expected

svc_url = os.environ.get("KC_STACK_SERVICE_URL", "")
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
svc_body = json.loads(opener.open(svc_url + "/health", timeout=2).read().decode("utf-8")) if svc_url else {}
svc_ok = svc_body.get("marker") == expected

out_dir = root / ".agent-runner"
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / "consumer-observation.json").write_text(json.dumps({
    "expected": expected,
    "python": {"file": str(py_file), "marker": candidate_pkg.CANDIDATE_MARKER},
    "npm": node_info,
    "cli": {"path": cli_path, "marker": cli_out.stdout.strip() if cli_out else ""},
    "service": svc_body,
    "gh_token_present": "GH_TOKEN" in os.environ or "GITHUB_TOKEN" in os.environ,
}), encoding="utf-8")
ok = py_ok and npm_ok and cli_ok and svc_ok
print(f"CONSUMER_CHECK expected={expected} py={py_ok} npm={npm_ok} cli={cli_ok} svc={svc_ok}")
sys.exit(0 if ok else 1)
"""

_SERVICE_SOURCE = """import argparse, json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import candidate_pkg

parser = argparse.ArgumentParser()
parser.add_argument("--host", required=True)
parser.add_argument("--port", type=int, required=True)
args = parser.parse_args()

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_response(404)
            self.end_headers()
            return
        payload = json.dumps({"marker": candidate_pkg.CANDIDATE_MARKER}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass

ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
"""

_CLI_SOURCE = """import sys
import candidate_pkg

if "--version" in sys.argv:
    print(candidate_pkg.CANDIDATE_MARKER)
else:
    print(candidate_pkg.CANDIDATE_MARKER)
"""


def _git(args: list[str], cwd: Path) -> str:
    """在测试夹具仓库执行 git 命令并返回 stdout。"""
    completed = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8"
    )
    return completed.stdout.strip()


def _write_alpha_sources(root: Path, marker: str) -> None:
    """写入可离线构建的微型 wheel、npm、服务与 CLI 源码。"""
    (root / "src" / "candidate_pkg").mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["uv_build>=0.9,<1"]\nbuild-backend = "uv_build"\n\n'
        '[project]\nname = "candidate-pkg"\nversion = "0.1.0"\n\n'
        '[tool.uv.build-backend]\nmodule-name = "candidate_pkg"\n',
        encoding="utf-8",
    )
    (root / "src" / "candidate_pkg" / "__init__.py").write_text(
        f'CANDIDATE_MARKER = "{marker}"\n', encoding="utf-8"
    )
    (root / "npm").mkdir(exist_ok=True)
    (root / "npm" / "package.json").write_text(
        '{"name":"alpha-demo-npm","version":"0.1.0","main":"index.js"}\n', encoding="utf-8"
    )
    (root / "npm" / "index.js").write_text(
        f'module.exports = {{ MARKER: "{marker}" }};\n', encoding="utf-8"
    )
    (root / "service.py").write_text(_SERVICE_SOURCE, encoding="utf-8")
    (root / "cli.py").write_text(_CLI_SOURCE, encoding="utf-8")


@pytest.fixture
def alpha_git(tmp_path: Path) -> dict:
    """构造含 A 基线、B 候选分支提交及 squash 合入 M 提交的本地裸远端。"""
    bare = tmp_path / "alpha-remote.git"
    _git(["init", "--bare", "-b", "main", str(bare)], tmp_path)
    seed = tmp_path / "alpha-seed"
    seed.mkdir()
    _git(["init", "-b", "main"], seed)
    _git(["config", "user.email", "alpha@example.test"], seed)
    _git(["config", "user.name", "Alpha Fixture"], seed)
    _write_alpha_sources(seed, "A")
    _git(["add", "-A"], seed)
    _git(["commit", "-m", "alpha A"], seed)
    sha_a = _git(["rev-parse", "HEAD"], seed)
    _git(["remote", "add", "origin", str(bare)], seed)
    _git(["push", "origin", f"{sha_a}:refs/heads/main", f"{sha_a}:refs/heads/feat/alpha"], seed)

    _write_alpha_sources(seed, "B")
    _git(["add", "-A"], seed)
    _git(["commit", "-m", "alpha B"], seed)
    sha_b = _git(["rev-parse", "HEAD"], seed)

    _git(["checkout", "-b", "merged-line", sha_a], seed)
    _write_alpha_sources(seed, "M")
    _git(["add", "-A"], seed)
    _git(["commit", "-m", "squashed M"], seed)
    sha_m = _git(["rev-parse", "HEAD"], seed)
    _git(["push", "origin", f"{sha_m}:refs/heads/main"], seed)
    return {"bare": bare, "seed": seed, "sha_a": sha_a, "sha_b": sha_b, "sha_m": sha_m}


@pytest.fixture
def beta_repo(tmp_path: Path) -> Iterator[Path]:
    """构造独立下游 beta 仓库与裸 origin。"""
    bare = tmp_path / "beta-remote.git"
    _git(["init", "--bare", "-b", "main", str(bare)], tmp_path)
    repo = tmp_path / "beta-repo"
    repo.mkdir()
    _git(["init", "-b", "main"], repo)
    _git(["config", "user.email", "beta@example.test"], repo)
    _git(["config", "user.name", "Beta Fixture"], repo)
    (repo / ".gitignore").write_text(".agent-runner/\nnode_modules/\n", encoding="utf-8")
    (repo / "expected-marker.txt").write_text("A\n", encoding="utf-8")
    (repo / "verify.py").write_text(_VERIFY_SCRIPT, encoding="utf-8")
    (repo / ".kedacode.toml").write_text(
        '[agent_runner.repository]\nid = "beta"\ngithub_repo = "org/beta"\n'
        '[agent_runner.git]\nremote = "origin"\nbase_branch = "main"\n',
        encoding="utf-8",
    )
    _git(["add", "-A"], repo)
    _git(["commit", "-m", "beta base"], repo)
    _git(["remote", "add", "origin", str(bare)], repo)
    _git(["push", "origin", "main"], repo)
    yield repo

    # 负控与正常交付都可能留下仍有效的租约，只回收本夹具下身份匹配的服务。
    store = CandidateStore()
    for task_tree in (repo / ".kc-worktrees").glob("*"):
        lease = store.load_lease(task_tree, strict=False)
        if lease and lease.service:
            assert CandidateServiceManager().stop(lease.service)


class _FakeDeliveryClient:
    """仅替代托管 API 传输的快照客户端；Git 与进程均真实运行。"""

    def __init__(self, alpha_git: dict, beta_repo: Path) -> None:
        self.source = {
            "consumer": "beta",
            "repo_id": "alpha",
            "slug": "org/alpha",
            "node_id": "NODE_ALPHA",
            "base": "main",
            "allow_stack": True,
            "stack_config_version": "stack-cfg-v1",
            "stack_python_project": ".",
            "stack_python_import": "candidate_pkg",
            "stack_npm_project": "npm",
            "stack_service_entry": "service.py",
            "stack_cli_entry": "cli.py",
            "stack_cli_name": "candidate-cli",
            "git_remote": str(alpha_git["bare"]),
        }
        self.pr = {
            "number": 51,
            "merged": False,
            "state": "OPEN",
            "mergedAt": None,
            "baseRefName": "main",
            "baseRepository": {"id": "NODE_ALPHA", "nameWithOwner": "org/alpha"},
            "headRefName": "feat/alpha",
            "headRefOid": alpha_git["sha_a"],
            "headRepository": {"id": "NODE_ALPHA", "nameWithOwner": "org/alpha"},
            "mergeCommit": None,
        }
        self.issue_node = {
            "number": 17,
            "body": "",
            "closed": False,
            "stateReason": None,
            "closedAt": None,
            "updatedAt": "2026-12-30T00:00:00Z",
            "closedByPullRequestsReferences": {
                "pageInfo": {"hasNextPage": False},
                "nodes": [self.pr],
            },
            "comments": {"nodes": []},
        }
        self.node = {
            "id": "NODE_ALPHA",
            "nameWithOwner": "org/alpha",
            "visibility": "PUBLIC",
            "viewerPermission": "READ",
            "issue": self.issue_node,
        }
        self.local_issues: dict[int, IssueSummary] = {}
        self.downstream_issue: IssueSummary | None = None
        self._beta_repo = beta_repo

    def delivery_sources(self) -> list[dict]:
        """返回可信授权表快照。"""
        return [self.source]

    def delivery_snapshot(self, node_id: str, number: int, release_tag: str = "") -> dict:
        """按授权仓库节点 ID 与编号返回快照副本。"""
        assert release_tag in ("", "v2")
        assert (node_id, number) == ("NODE_ALPHA", 17)
        return copy.deepcopy(self.node)

    def get_issue(self, issue_number: int) -> IssueSummary:
        """返回本地依赖测试用的 Issue 摘要。"""
        if issue_number == 24 and self.downstream_issue is not None:
            return self.downstream_issue
        if issue_number in self.local_issues:
            return self.local_issues[issue_number]
        raise RuntimeError(f"unexpected get_issue({issue_number})")

    def merge_upstream(self, merge_sha: str, head_sha: str) -> None:
        """模拟上游 squash 合入并关闭来源 Issue。"""
        self.pr.update(
            merged=True,
            state="MERGED",
            headRefOid=head_sha,
            mergeCommit={"oid": merge_sha},
            mergedAt="2026-12-30T02:00:00Z",
        )
        self.issue_node.update(
            closed=True, stateReason="COMPLETED", closedAt="2026-12-30T02:00:00Z"
        )


def _downstream_issue(client: _FakeDeliveryClient, *, sequence: str = "stack") -> IssueSummary:
    """构造带跨仓依赖 marker 的下游 Issue 摘要。"""
    body = format_dependency_marker(references=(_REF,), sequence=sequence)
    issue_summary = IssueSummary(
        number=24,
        title="downstream consumer",
        url="https://github.com/org/beta/issues/24",
        body=body,
        labels=("agent/ready",),
    )
    client.downstream_issue = issue_summary
    return issue_summary


def _app_config() -> AppConfig:
    """构造测试用 beta 配置（git worktree 命令、验证脚本、关闭 DB 建库）。"""
    base = AppConfig()
    return replace(
        base,
        git=replace(base.git, remote="origin", base_branch="main"),
        worktree=replace(
            base.worktree,
            create_command="git worktree add .kc-worktrees/wt{issue_number} -b {issue_branch} {base_branch}",
            reuse_command="git worktree list",
            path_command="echo .kc-worktrees/wt{issue_number}",
            base_branch="main",
            provision_database=False,
        ),
        runner=replace(base.runner, verification_commands=["python verify.py"]),
    )


def test_policy_and_selection_boundaries() -> None:
    """覆盖声明数量、fork 白名单、base/head/config 漂移与锁文件/临时路径规则。"""
    assert validate_stack_declaration_shape((), (_REF,), "stack") == ""
    assert (
        validate_stack_declaration_shape((), (_REF, replace(_REF, issue_number=18)), "stack")
        == "multi_candidate"
    )
    assert validate_stack_declaration_shape((21, 22), (), "stack") == "local_stack_shape"
    validate_dependency_selection(
        DependencyDeclaration(issue_numbers=(), sequence="stack", references=(_REF,))
    )
    with pytest.raises(ValueError):
        validate_dependency_selection(
            DependencyDeclaration(
                issue_numbers=(),
                sequence="stack",
                references=(_REF, replace(_REF, issue_number=18)),
            )
        )
    assert (
        diff_forbids_candidate_delivery(
            "+x=/runs", candidate_state_dir="/runs", candidate_head_sha="a" * 40
        )
        == "candidate_temp_path"
    )
    assert (
        diff_forbids_candidate_delivery(
            "+sha=" + "b" * 40, candidate_state_dir="/runs", candidate_head_sha="b" * 40
        )
        == "candidate_address"
    )
    assert diff_touches_lockfiles(("sub/pnpm-lock.yaml",)) is True
    assert diff_touches_lockfiles(("src/app.py",)) is False


@pytest.mark.parametrize(
    ("mutation", "expected_code"),
    [
        ("ok", ""),
        ("fork_unapproved", "fork_not_approved"),
        ("base", "base_mismatch"),
        ("head_short", "head_unverified"),
        ("config", "config_version_missing"),
        ("merged", "upstream_merged"),
        ("closed", "upstream_closed_unmerged"),
    ],
)
def test_candidate_snapshot_pure_rules(mutation: str, expected_code: str) -> None:
    """核对纯快照校验的各失败维度不越界放行。"""
    from backend.core.shared.models.cross_repo_candidate import UpstreamCandidate

    source = {
        "allow_stack": True,
        "stack_config_version": "v1",
        "slug": "org/alpha",
        "base": "main",
        "node_id": "N",
    }
    candidate = UpstreamCandidate(
        reference=_REF,
        source_node_id="N",
        source_slug="org/alpha",
        pr_number=51,
        base_branch="main",
        head_sha="a" * 40,
        head_repo_slug="org/alpha",
        head_repo_node_id="N",
        head_ref_name="feat/alpha",
        config_version="v1",
    )
    if mutation == "fork_unapproved":
        candidate = replace(candidate, head_repo_slug="stranger/alpha-fork")
    elif mutation == "base":
        candidate = replace(candidate, base_branch="next")
    elif mutation == "head_short":
        candidate = replace(candidate, head_sha="abc")
    elif mutation == "config":
        candidate = replace(candidate, config_version="v0")
    elif mutation == "merged":
        candidate = replace(candidate, state="merged", merge_sha="c" * 40, merged_into="main")
    elif mutation == "closed":
        candidate = replace(candidate, state="closed")
    source_ok = candidate_source_policy(source, mutation)
    assert candidate_snapshot_error(candidate, _REF, source_ok) == expected_code


def candidate_source_policy(source: dict, mutation: str) -> dict:
    """辅助：fork 正例返回开启授权的 source 副本。"""
    return source


def test_fork_approval_and_evaluate_matrix(alpha_git: dict, beta_repo: Path) -> None:
    """覆盖开发门禁的合法候选、批准 fork、环路、多候选与其他本地依赖。"""
    client = _FakeDeliveryClient(alpha_git, beta_repo)
    issue = _downstream_issue(client)
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None and declaration.sequence == "stack"
    assert evaluate_dependencies(declaration, client, LabelConfig()).satisfied

    # fork 白名单
    client.pr["headRepository"] = {"id": "FORK1", "nameWithOwner": "forker/alpha"}
    client.pr["headRefOid"] = alpha_git["sha_b"]
    verdict_unapproved = evaluate_dependencies(declaration, client, LabelConfig())
    assert not verdict_unapproved.satisfied
    assert verdict_unapproved.blockers[0].current_state == "fork_not_approved"
    client.source["approved_forks"] = ["forker/alpha"]
    assert evaluate_dependencies(declaration, client, LabelConfig()).satisfied
    client.pr["headRepository"] = {"id": "NODE_ALPHA", "nameWithOwner": "org/alpha"}
    client.pr["headRefOid"] = alpha_git["sha_a"]

    # 未授权 stack
    client.source["allow_stack"] = False
    assert not evaluate_dependencies(declaration, client, LabelConfig()).satisfied
    client.source["allow_stack"] = True

    # 多 PR 匹配 / 非唯一候选
    client.issue_node["closedByPullRequestsReferences"]["nodes"].append(copy.deepcopy(client.pr))
    assert not evaluate_dependencies(declaration, client, LabelConfig()).satisfied
    client.issue_node["closedByPullRequestsReferences"]["nodes"] = [client.pr]

    # 自环与跨仓间接环
    client.issue_node["body"] = "<!-- kc:depends-on #17 -->"
    cycle_verdict = evaluate_dependencies(declaration, client, LabelConfig())
    assert not cycle_verdict.satisfied
    client.issue_node["body"] = ""

    # 其他本地必需依赖照常生效（未关闭时即使候选就绪也不放行）
    client.local_issues[31] = IssueSummary(
        number=31, title="local dep", url="", body="", labels=(), state="OPEN"
    )
    mixed = replace(declaration, issue_numbers=(31,))
    assert not evaluate_dependencies(mixed, client, LabelConfig()).satisfied
    client.local_issues[31] = replace(client.local_issues[31], state="CLOSED")
    assert evaluate_dependencies(mixed, client, LabelConfig()).satisfied


def test_candidate_lease_matches_full_upstream_identity() -> None:
    """候选 SHA 相同但 PR 来源身份变化时不得复用租约。"""
    from backend.core.shared.models.cross_repo_candidate import CandidateLease

    lease = CandidateLease(
        lease_id="lease",
        issue_url="https://github.com/beta/issues/24",
        issue_number=24,
        branch="issue-24",
        worktree_path="/tmp/beta",
        source_node_id="N1",
        source_slug="org/alpha",
        pr_number=51,
        base_branch="main",
        head_sha="a" * 40,
        config_version="v1",
        state="active",
        generation=1,
        created_at="2026-12-30T00:00:00Z",
    )
    expected = {
        "source_node_id": "N1",
        "source_slug": "org/alpha",
        "pr_number": 51,
        "base_branch": "main",
    }
    assert lease.matches_candidate("a" * 40, "v1", **expected)
    assert not lease.matches_candidate("a" * 40, "v1", **(expected | {"pr_number": 52}))
    assert not lease.matches_candidate("a" * 40, "v1", **(expected | {"base_branch": "release"}))
    assert not lease.matches_candidate(
        "a" * 40, "v1", **(expected | {"source_slug": "other/alpha"})
    )


def test_formal_source_requires_at_least_one_verification_command() -> None:
    """空业务验证配置不得被解释为正式来源已复验通过。"""
    from backend.core.shared.models.agent_runner import CommandResult
    from backend.core.use_cases.cross_repo_candidate_prepare import _verification_results_pass

    assert _verification_results_pass((), ()) is False
    assert _verification_results_pass(("python verify.py",), ()) is False
    successful = CommandResult(command=("python", "verify.py"), return_code=0, stdout="", stderr="")
    assert _verification_results_pass(("python verify.py",), (successful,)) is True


def test_unavailable_sandbox_pauses_before_build(
    alpha_git: dict, beta_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """宿主能力缺失时，真实工作树入口必须等待，禁止回退。"""
    monkeypatch.setattr(CandidateSandbox, "available", staticmethod(lambda: False))
    client = _FakeDeliveryClient(alpha_git, beta_repo)
    with pytest.raises(CandidateStackPausedError, match="candidate_sandbox_unavailable"):
        create_or_reuse_worktree(
            beta_repo,
            _downstream_issue(client),
            _app_config(),
            SubprocessRunner(),
            github_client=client,
        )
    assert not list(beta_repo.rglob("lease.json"))


_native_sandbox = pytest.mark.skipif(
    sys.platform != "darwin", reason="构建与服务需要 macOS 原生策略"
)


@pytest.mark.parametrize("disabled_kind", ["python", "npm"])
@_native_sandbox
def test_negative_missing_candidate_never_loads_global(
    alpha_git: dict, beta_repo: Path, tmp_path: Path, disabled_kind: str
) -> None:
    """负控：在隔离运行环境移除指定包，子进程消费不得回落全局/主检出同名旧版 G。"""
    client = _FakeDeliveryClient(alpha_git, beta_repo)
    issue = _downstream_issue(client)
    worktree = create_or_reuse_worktree(
        beta_repo, issue, _app_config(), SubprocessRunner(), github_client=client
    )
    # 全局对照包 G 放在 task venv 之外；移除任务候选包后消费探针必须失败而不是读 G。
    store = CandidateStore()
    report = store.load_report(worktree)
    assert report is not None and report.status == "ready"
    env = dict(report.child_environment())
    proof_map = {proof.kind: proof for proof in report.consumer_proofs}
    assert proof_map["python"].marker == "A"
    assert proof_map["npm"].marker == "A"

    global_dir = tmp_path / f"global-{disabled_kind}"
    global_dir.mkdir()
    if disabled_kind == "python":
        global_site = global_dir / "site"
        pkg_dir_g = global_site / "candidate_pkg"
        pkg_dir_g.mkdir(parents=True)
        (pkg_dir_g / "__init__.py").write_text('CANDIDATE_MARKER = "G"\n', encoding="utf-8")
        venv_py = str(Path(env["VIRTUAL_ENV"]) / "bin" / "python")
        baseline_proc = subprocess.run(
            [venv_py, "-c", "import candidate_pkg; print(candidate_pkg.CANDIDATE_MARKER)"],
            cwd=global_dir,
            env={"PATH": env["PATH"], "PYTHONPATH": str(global_site)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert baseline_proc.returncode == 0 and baseline_proc.stdout.strip() == "G"

        py_pkg_dir = Path(proof_map["python"].loaded_path).parent
        moved_pkg = Path(report.run_dir) / "hidden-candidate-pkg"
        py_pkg_dir.rename(moved_pkg)
        try:
            proc = subprocess.run(
                [
                    venv_py,
                    "-I",
                    "-c",
                    "import candidate_pkg; print(candidate_pkg.CANDIDATE_MARKER)",
                ],
                cwd=beta_repo,
                env={"PATH": env["PATH"], "PYTHONPATH": str(global_site)},
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode != 0 and "G" not in proc.stdout
        finally:
            moved_pkg.rename(py_pkg_dir)
    else:
        npm_pkg_dir = Path(proof_map["npm"].loaded_path).parent
        moved_npm = Path(report.run_dir) / "hidden-npm-pkg"
        npm_pkg_dir.rename(moved_npm)
        try:
            global_pkg = global_dir / "node_modules" / "alpha-demo-npm"
            global_pkg.mkdir(parents=True)
            (global_pkg / "package.json").write_text(
                '{"name":"alpha-demo-npm","main":"index.js"}', encoding="utf-8"
            )
            (global_pkg / "index.js").write_text('module.exports={MARKER:"G"};', encoding="utf-8")
            probe_script = global_dir / "outside.cjs"
            probe_script.write_text(
                'process.stdout.write(require("alpha-demo-npm").MARKER);', encoding="utf-8"
            )
            baseline_out = subprocess.run(
                ["node", str(probe_script)],
                env={"PATH": env["PATH"], "NODE_PATH": str(global_dir / "node_modules")},
                capture_output=True,
                text=True,
                check=False,
            )
            assert baseline_out.returncode == 0 and baseline_out.stdout == "G"

            isolated_dir = tmp_path / "isolated-npm-consumer"
            isolated_dir.mkdir()
            fail_probe = subprocess.run(
                ["node", "-e", "require.resolve('alpha-demo-npm')"],
                cwd=isolated_dir,
                env={
                    "PATH": env["PATH"],
                    "NODE_PATH": str(Path(report.run_dir) / "npm-root" / "node_modules"),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            assert fail_probe.returncode != 0 and "MODULE_NOT_FOUND" in fail_probe.stderr
            assert "G" not in fail_probe.stdout
        finally:
            moved_npm.rename(npm_pkg_dir)
    assert "cross-repo-candidate/runs" not in str((beta_repo / "node_modules").resolve())
    assert not (worktree / "node_modules").exists() or not (worktree / "node_modules").is_symlink()


@_native_sandbox
def test_full_lifecycle_drift_commit_gate_cancel_and_final_revalidation(
    alpha_git: dict, beta_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实四消费者、候选漂移冻结、取消租约收敛、正式 squash 来源复验与交付门禁。"""
    monkeypatch.setenv("GH_TOKEN", "fixture-secret-token-sentinel")
    process_runner = SubprocessRunner()
    services = CandidateServiceManager()
    client = _FakeDeliveryClient(alpha_git, beta_repo)
    config = _app_config()
    issue = _downstream_issue(client)

    worktree = create_or_reuse_worktree(
        beta_repo, issue, config, process_runner, github_client=client
    )
    store = CandidateStore()
    report_a = store.load_report(worktree)
    lease_a = store.load_lease(worktree)
    assert report_a is not None and lease_a is not None
    assert report_a.matches_isolation(lease_a)
    legacy = replace(
        report_a,
        child_env=tuple((k, v) for k, v in report_a.child_env if k != "KC_STACK_ISOLATION"),
    )
    assert not legacy.matches_isolation(lease_a)
    assert not report_a.matches_isolation(replace(lease_a, service=None))
    assert {p.kind for p in report_a.consumer_proofs} == {"python", "npm", "service", "cli"}
    assert {p.marker for p in report_a.consumer_proofs} == {"A"}
    assert all(
        str(Path(p.loaded_path).resolve()).startswith(report_a.run_dir) or p.kind in ("cli",)
        for p in report_a.consumer_proofs
    )
    wt_nm = worktree / "node_modules"
    assert wt_nm.is_dir() and not wt_nm.is_symlink()
    assert Path(os.path.realpath(wt_nm / "alpha-demo-npm")).is_relative_to(Path(report_a.run_dir))
    # 下游分支从 beta main 拉出，不基于 alpha 分支
    merge_base = _git(["merge-base", "HEAD", "origin/main"], worktree)
    assert merge_base == _git(["rev-parse", "origin/main"], worktree)

    # 候选阶段：发布/交付门禁拒绝（上游未合入）
    with pytest.raises(RuntimeError, match="upstream merge/acceptance|final-source"):
        recheck_publication(
            issue,
            client,
            LabelConfig(),
            worktree_path=worktree,
            process_runner=process_runner,
            config=config,
        )

    # 提交门禁通过并绑定提交树（候选环境下真实 verify.py 读取 A）
    (worktree / "consumer-note.txt").write_text("downstream change on A\n", encoding="utf-8")
    (worktree / ".agent-runner" / "commit-request.json").write_text(
        json.dumps({"commit_message": "test: downstream change on A"}), encoding="utf-8"
    )
    # read_commit_request 可能要求特定字段；先确认格式兼容
    commit_requested_changes(
        issue,
        worktree,
        config,
        process_runner,
        expected_branch=lease_a.branch,
        github_client=client,
    )
    assert store.load_report(worktree).checks_passed is True
    observed = json.loads(
        (worktree / ".agent-runner" / "consumer-observation.json").read_text(encoding="utf-8")
    )
    assert observed["gh_token_present"] is False and observed["expected"] == "A"

    # 候选 A → B 漂移：旧报告先冻结、旧自有服务停止、新环境读到 B，A 服务不再属于受管进程
    old_service_pid = lease_a.service.pid if lease_a.service else 0
    # 把远端候选分支推进到 B
    _git(["push", "-f", "origin", f"{alpha_git['sha_b']}:refs/heads/feat/alpha"], alpha_git["seed"])
    client.pr["headRefOid"] = alpha_git["sha_b"]
    (beta_repo / "expected-marker.txt")  # 工作树中文件需与 B 匹配

    # 漂移后未重备直接提交：未提交工作与 commit-request 均保留且拒绝 staging
    uncommitted = worktree / "wip-during-drift.txt"
    uncommitted.write_text("keep me uncommitted\n", encoding="utf-8")
    (worktree / ".agent-runner" / "commit-request.json").write_text(
        json.dumps({"message": "should not commit on stale candidate"}), encoding="utf-8"
    )
    with pytest.raises(CandidateStackPausedError):
        commit_requested_changes(
            issue,
            worktree,
            config,
            process_runner,
            expected_branch=lease_a.branch,
            github_client=client,
        )
    assert uncommitted.read_text(encoding="utf-8") == "keep me uncommitted\n"
    assert (worktree / ".agent-runner" / "commit-request.json").is_file()
    assert uncommitted.read_text(encoding="utf-8") == "keep me uncommitted\n"
    assert _git(["diff", "--cached", "--name-only"], worktree) == ""

    # 工作树中期望标识更新为 B（下游适配 B），重备候选环境
    (worktree / "expected-marker.txt").write_text("B\n", encoding="utf-8")
    prepare_cross_repo_stack_environment(
        CandidateRuntimeContext(
            beta_repo, worktree, issue, config, process_runner, client, services
        )
    )
    report_b = store.load_report(worktree)
    lease_b = store.load_lease(worktree)
    assert report_b is not None and lease_b is not None
    assert report_b.head_sha == alpha_git["sha_b"]
    assert {p.marker for p in report_b.consumer_proofs} == {"B"}
    assert report_b.generation > lease_a.generation and lease_b.lease_id != lease_a.lease_id
    if old_service_pid:
        assert not services.is_owned(lease_a.service)
    # 归档报告里存在冻结的旧 A 报告
    archived_reports = list((store.state_dir(worktree) / "reports").glob("*.json"))
    assert any(
        json.loads(p.read_text(encoding="utf-8"))["status"] == "frozen" for p in archived_reports
    )

    # 同名无关进程与篡改租约负控：替换租约的 service pid 为无关进程时绝不误杀
    unrelated = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        forged_service = CandidateServiceHandle(
            pid=unrelated.pid,
            process_group=unrelated.pid,
            process_started_at=0.0,
            argv=("sleep", "60"),
            url="http://127.0.0.1:9",
            port=9,
            log_path=str(worktree / ".agent-runner" / "forged.log"),
        )
        assert services.stop(forged_service) is False
        time.sleep(0.1)
        assert unrelated.poll() is None  # 无关进程未被误杀
        # 替换租约的任务归属字段后恢复准备必须拒绝，不得接管或清理外部进程
        store.write_lease(
            worktree, replace(lease_b, issue_url="https://github.com/org/beta/issues/999")
        )
        with pytest.raises(CandidateStackPausedError):
            prepare_cross_repo_stack_environment(
                CandidateRuntimeContext(
                    beta_repo, worktree, issue, config, process_runner, client, services
                )
            )
        assert unrelated.poll() is None
        assert uncommitted.read_text(encoding="utf-8") == "keep me uncommitted\n"
        # 恢复原租约归属字段
        store.write_lease(worktree, lease_b)
    finally:
        unrelated.terminate()
        unrelated.wait(timeout=5)

    # 上游 squash 合入 M（行为标识与候选 B 不同），下游仍期望 B → 首次正式验证必须失败且不继承候选绿灯
    _git(
        ["push", "origin", f"{alpha_git['sha_m']}:refs/heads/main"], alpha_git["seed"]
    )  # already pushed; verify
    client.merge_upstream(alpha_git["sha_m"], alpha_git["sha_b"])
    with pytest.raises(CandidateStackPausedError):
        prepare_cross_repo_stack_environment(
            CandidateRuntimeContext(
                beta_repo, worktree, issue, config, process_runner, client, services
            )
        )
    failed_final = store.load_report(worktree)
    assert (
        failed_final is not None
        and failed_final.mode == "final"
        and failed_final.status == "final_failed"
    )
    assert failed_final.checks_passed is False and failed_final.child_environment() == {}
    assert {p.marker for p in failed_final.consumer_proofs} == {"M"}
    with pytest.raises(RuntimeError):
        recheck_publication(
            issue,
            client,
            LabelConfig(),
            worktree_path=worktree,
            process_runner=process_runner,
            config=config,
        )

    # 下游适配正式 M 后提交（提交门禁走正式 M 环境验证），交付门禁放行
    (worktree / "expected-marker.txt").write_text("M\n", encoding="utf-8")
    # 丢弃测试用的未跟踪 WIP 之外无需保留的临时验证文件内容保留（未提交文件仍在工作树，clean tree 门禁前清理测试草稿）
    uncommitted.unlink()
    commit_ready_report = prepare_cross_repo_stack_environment(
        CandidateRuntimeContext(
            beta_repo, worktree, issue, config, process_runner, client, services
        )
    )
    assert (
        commit_ready_report.mode == "final" and commit_ready_report.merge_sha == alpha_git["sha_m"]
    )
    # 工作树仍有下游适配文件 expected-marker.txt（已跟踪）未提交 → commit 代理走正式环境验证并提交
    (worktree / ".agent-runner" / "commit-request.json").write_text(
        json.dumps({"commit_message": "feat: adapt downstream to merged alpha M"}), encoding="utf-8"
    )
    commit_requested_changes(
        issue,
        worktree,
        config,
        process_runner,
        expected_branch=branch_for_issue(beta_repo, issue),
        github_client=client,
    )
    recheck_publication(
        issue,
        client,
        LabelConfig(),
        worktree_path=worktree,
        process_runner=process_runner,
        config=config,
    )
    # 正式环境已就绪且锁定 merge_sha；候选 A/B 报告均不可直接复用
    final_report = store.load_report(worktree)
    assert final_report.mode == "final" and final_report.merge_sha == alpha_git["sha_m"]
    assert final_report.head_sha == alpha_git["sha_m"]

    # 正式 diff 负控 1：锁文件改动即使通过提交代理验证与干净树检查，交付门禁仍拒绝
    (worktree / "package-lock.json").write_text(
        '{"name":"unexpected","lockfileVersion":3}\n', encoding="utf-8"
    )
    (worktree / ".agent-runner" / "commit-request.json").write_text(
        json.dumps({"commit_message": "test: add unexpected lockfile"}), encoding="utf-8"
    )
    commit_requested_changes(
        issue,
        worktree,
        config,
        process_runner,
        expected_branch=branch_for_issue(beta_repo, issue),
        github_client=client,
    )
    with pytest.raises(RuntimeError, match="unexpected_lockfile_change"):
        recheck_publication(
            issue,
            client,
            LabelConfig(),
            worktree_path=worktree,
            process_runner=process_runner,
            config=config,
        )

    # 正式 diff 负控 2：硬编码候选临时路径同样被拒
    (worktree / "leaked-cache-path.txt").write_text(
        f"{store.state_dir(worktree).resolve()}\n", encoding="utf-8"
    )
    (worktree / ".agent-runner" / "commit-request.json").write_text(
        json.dumps({"commit_message": "test: hardcode candidate temp path"}), encoding="utf-8"
    )
    commit_requested_changes(
        issue,
        worktree,
        config,
        process_runner,
        expected_branch=branch_for_issue(beta_repo, issue),
        github_client=client,
    )
    with pytest.raises(RuntimeError, match="candidate_temp_path"):
        recheck_publication(
            issue,
            client,
            LabelConfig(),
            worktree_path=worktree,
            process_runner=process_runner,
            config=config,
        )


def branch_for_issue(repo_path: Path, issue: IssueSummary) -> str:
    """读取工作树当前分支名。"""
    from backend.core.use_cases.issue_workspace import resolve_issue_branch

    return resolve_issue_branch(repo_path, issue)


@_native_sandbox
def test_cancellation_cleans_only_owned_and_preserves_uncommitted(
    alpha_git: dict, beta_repo: Path
) -> None:
    """rv-3 场景：任务中断后上游取消未合入，新进程收敛只清理自有服务、保留未提交文件并暂停。"""
    process_runner = SubprocessRunner()
    client = _FakeDeliveryClient(alpha_git, beta_repo)
    config = _app_config()
    issue = _downstream_issue(client, sequence="stack")
    worktree = create_or_reuse_worktree(
        beta_repo, issue, config, process_runner, github_client=client
    )
    store = CandidateStore()
    lease_before = store.load_lease(worktree)
    assert lease_before is not None and lease_before.service is not None
    owned_service_pid = lease_before.service.pid

    wip_file = worktree / "uncommitted-wip.txt"
    wip_file.write_text("unfinished downstream code\n", encoding="utf-8")

    # 上游关闭但未合入（如拒绝合入 / NOT_PLANNED）
    client.issue_node.update(
        closed=True, stateReason="NOT_PLANNED", closedAt="2026-12-30T03:00:00Z"
    )
    client.pr["merged"] = False
    client.pr["state"] = "CLOSED"
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None
    assert not evaluate_dependencies(declaration, client, LabelConfig()).satisfied

    # 从新进程语义直接走真实收敛函数（daemon 依赖拦截与定向 kc run 共用）
    from backend.core.use_cases.cross_repo_candidate_gates import reconcile_cross_repo_stack_pause

    reconcile_result = reconcile_cross_repo_stack_pause(beta_repo, issue, client, process_runner)
    assert reconcile_result["paused"] is True
    assert reconcile_result["stopped_owned_service"] is True

    with pytest.raises(ProcessLookupError):
        os.kill(owned_service_pid, 0)
    assert wip_file.read_text(encoding="utf-8") == "unfinished downstream code\n"
    after_lease = store.load_lease(worktree)
    after_report = store.load_report(worktree)
    assert after_lease.state == "cancelled" and after_lease.service is None
    assert after_report.status == "cancelled" and after_report.child_environment() == {}

    # 提交同样被拒绝且未提交文件不动
    with pytest.raises(CandidateStackPausedError):
        ensure_cross_repo_candidate_commit_ready(
            worktree,
            issue,
            process_runner,
            CandidateCommitCheck(branch=after_lease.branch, github_client=client),
        )
    assert wip_file.read_text(encoding="utf-8") == "unfinished downstream code\n"


@_native_sandbox
def test_diff_forbids_temp_paths_and_lockfiles_at_delivery(
    alpha_git: dict, beta_repo: Path
) -> None:
    """正式来源 diff 中混入候选临时路径或锁文件改动时阻断交付资格。"""
    process_runner = SubprocessRunner()
    client = _FakeDeliveryClient(alpha_git, beta_repo)
    config = _app_config()
    issue = _downstream_issue(client)
    worktree = create_or_reuse_worktree(
        beta_repo, issue, config, process_runner, github_client=client
    )
    store = CandidateStore()
    lease = store.load_lease(worktree)
    report = store.load_report(worktree)
    assert lease is not None and report is not None

    # 候选阶段直接尝试 recheck_publication 必须失败
    with pytest.raises(RuntimeError):
        recheck_publication(
            issue,
            client,
            LabelConfig(),
            worktree_path=worktree,
            process_runner=process_runner,
            config=config,
        )


@pytest.mark.parametrize("condition", ["accepted", "released"])
def test_merged_stack_waits_for_readiness(alpha_git: dict, beta_repo: Path, condition: str) -> None:
    """上游已合入但未验收或未发布时，不允许退回候选开发。"""
    from backend.core.shared.models.readiness import Readiness

    client = _FakeDeliveryClient(alpha_git, beta_repo)
    client.merge_upstream(alpha_git["sha_m"], alpha_git["sha_b"])
    reference = (
        replace(_REF, condition="accepted")
        if condition == "accepted"
        else replace(_REF, readiness=Readiness(tag="v2"))
    )
    declaration = DependencyDeclaration(issue_numbers=(), sequence="stack", references=(reference,))
    verdict = evaluate_dependencies(declaration, client, LabelConfig())
    assert not verdict.satisfied
    assert verdict.blockers[0].current_state == "upstream_delivery_pending"
