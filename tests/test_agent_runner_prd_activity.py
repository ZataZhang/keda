"""验证 IAR 与 PRD 看板的 Issue 关联和活动锁生命周期。"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.core.use_cases.agent_runner_prd_activity import (
    PrdActivityConflictError,
    PrdActivityLease,
)


def _load_locator_module():
    # worktree 匹配规则随模板拆分从 prd_status.py 移到了 prd_locator.py。
    script_dir = Path(__file__).resolve().parents[1] / "scripts/shared/just"
    sys.path.insert(0, str(script_dir))
    module_spec = importlib.util.spec_from_file_location(
        "prd_locator", script_dir / "prd_locator.py"
    )
    assert module_spec is not None and module_spec.loader is not None
    locator_module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = locator_module
    module_spec.loader.exec_module(locator_module)
    return locator_module


def test_issue_branch_matches_explicit_prd_link(tmp_path: Path) -> None:
    """PRD 的唯一 Issue 锚点可定位 IAR worktree，slug 分支仍优先。"""
    locator_module = _load_locator_module()
    prd_path = tmp_path / "P1-FEAT-20260928-example.md"
    prd_path.write_text(
        "# Example\n- GitHub Issue: https://github.com/acme/repo/issues/39\n",
        encoding="utf-8",
    )
    issue_worktree = tmp_path / "issue-39"
    issue_branches = [("issue-39", issue_worktree)]
    assert locator_module.match_worktree_for_prd(issue_branches, "example", prd_path) == (
        "issue-39",
        issue_worktree,
    )
    slug_worktree = tmp_path / "example"
    both_branches = [("issue-39", issue_worktree), ("feat/example", slug_worktree)]
    assert locator_module.match_worktree_for_prd(both_branches, "example", prd_path) == (
        "feat/example",
        slug_worktree,
    )


def test_iar_activity_lock_visible_to_status(tmp_path: Path) -> None:
    """真实锁脚本创建、续期和释放的锁可被看板读取。"""
    source_root = Path(__file__).resolve().parents[1]
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    subprocess.run(["git", "init", "-q", str(repo_path)], check=True)
    script_dir = repo_path / "scripts/shared/just"
    script_dir.mkdir(parents=True)
    shutil.copy2(source_root / "scripts/shared/just/prd_lock.py", script_dir / "prd_lock.py")
    pending_dir = repo_path / "tasks/pending"
    pending_dir.mkdir(parents=True)
    prd_name = "P1-FEAT-20260928-example.md"
    (pending_dir / prd_name).write_text("# Example\n", encoding="utf-8")

    lease = PrdActivityLease(repo_path, f"tasks/pending/{prd_name}", 39, "qoder")
    lease.start()
    lock_path = repo_path / "tasks/evidence/P1-FEAT-20260928-example/active.lock"
    try:
        lock_metadata = json.loads(lock_path.read_text(encoding="utf-8"))
        assert lock_metadata["ai_tool"] == "kc/qoder"
        assert lock_metadata["branch"] == "issue-39"
        assert lock_metadata["heartbeat_at"]
    finally:
        lease.close()
    assert not lock_path.exists()


def test_iar_does_not_run_through_existing_prd_lock(tmp_path: Path) -> None:
    """权威锁脚本拒绝已有锁时，lease 不改写它。"""
    repo_path = tmp_path / "repo"
    prd_path = repo_path / "tasks/pending/P1-FEAT-20260928-example.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text("# Example\n", encoding="utf-8")
    lock_script = repo_path / "scripts/shared/just/prd_lock.py"
    lock_script.parent.mkdir(parents=True)
    lock_script.write_text("# existing script\n", encoding="utf-8")
    lock_path = repo_path / "tasks/evidence/P1-FEAT-20260928-example/active.lock"
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text('{"ai_tool": "just"}', encoding="utf-8")

    lease = PrdActivityLease(repo_path, "tasks/pending/P1-FEAT-20260928-example.md", 39, "qoder")
    with pytest.raises(PrdActivityConflictError):
        lease.start()
    assert lock_path.read_text(encoding="utf-8") == '{"ai_tool": "just"}'


def test_iar_claim_reclaims_stale_prd_lock(tmp_path: Path) -> None:
    """旧锁由共享 PRD 锁脚本判 stale 并留档后接管，不被文件存在性挡住。"""
    source_root = Path(__file__).resolve().parents[1]
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    subprocess.run(["git", "init", "-q", str(repo_path)], check=True)
    script_dir = repo_path / "scripts/shared/just"
    script_dir.mkdir(parents=True)
    shutil.copy2(source_root / "scripts/shared/just/prd_lock.py", script_dir / "prd_lock.py")
    prd_name = "P1-FEAT-20260928-example.md"
    pending_dir = repo_path / "tasks/pending"
    pending_dir.mkdir(parents=True)
    (pending_dir / prd_name).write_text("# Example\n", encoding="utf-8")
    lock_path = repo_path / "tasks/evidence/P1-FEAT-20260928-example/active.lock"
    lock_path.parent.mkdir(parents=True)
    stale_heartbeat = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    lock_path.write_text(
        json.dumps(
            {
                "pid": 123,
                "hostname": "dead-runner",
                "worktree": "deleted-old-worktree",
                "started_at": stale_heartbeat,
                "heartbeat_at": stale_heartbeat,
                "ai_tool": "iar/qoder",
                "branch": "issue-39",
            }
        ),
        encoding="utf-8",
    )

    lease = PrdActivityLease(repo_path, f"tasks/pending/{prd_name}", 39, "codebuddy")
    lease.start()
    try:
        claimed_metadata = json.loads(lock_path.read_text(encoding="utf-8"))
        assert claimed_metadata["ai_tool"] == "kc/codebuddy"
        assert claimed_metadata["branch"] == "issue-39"
        stale_archives = list(lock_path.parent.glob("active.lock.*.stale"))
        assert len(stale_archives) == 1
    finally:
        lease.close()


def test_status_reads_issue_worktree_prd_progress(tmp_path: Path) -> None:
    """真实看板入口从 issue-N 分支读取清单，并展示该分支位置。"""
    source_root = Path(__file__).resolve().parents[1]
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    subprocess.run(["git", "init", "-q", str(repo_path)], check=True)
    subprocess.run(["git", "-C", str(repo_path), "config", "user.name", "Test"], check=True)
    subprocess.run(
        ["git", "-C", str(repo_path), "config", "user.email", "test@example.com"],
        check=True,
    )
    pending_dir = repo_path / "tasks/pending"
    pending_dir.mkdir(parents=True)
    script_dir = repo_path / "scripts/shared/just"
    script_dir.mkdir(parents=True)
    shutil.copy2(source_root / "scripts/shared/just/prd_lock.py", script_dir / "prd_lock.py")
    prd_name = "P1-FEAT-20260928-example.md"
    prd_path = pending_dir / prd_name
    prd_path.write_text(
        "# Example\n- GitHub Issue: https://github.com/acme/repo/issues/39\n"
        "\n## Acceptance Checklist\n- [ ] A\n- [ ] B\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo_path), "add", "tasks", "scripts"], check=True)
    subprocess.run(["git", "-C", str(repo_path), "commit", "-qm", "Fixture"], check=True)
    worktree_path = tmp_path / "issue-39"
    subprocess.run(
        ["git", "-C", str(repo_path), "worktree", "add", "-qb", "issue-39", str(worktree_path)],
        check=True,
    )
    (worktree_path / "tasks/pending" / prd_name).write_text(
        "# Example\n- GitHub Issue: https://github.com/acme/repo/issues/39\n"
        "\n## Acceptance Checklist\n- [x] A\n- [ ] B\n",
        encoding="utf-8",
    )
    lease = PrdActivityLease(repo_path, f"tasks/pending/{prd_name}", 39, "qoder")
    lease.start()
    try:
        status_result = subprocess.run(
            [sys.executable, str(source_root / "scripts/shared/just/prd_status.py"), "pending"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "1/2" in status_result.stdout
        assert "RUNNING kc/qoder" in status_result.stdout
        assert "@issue-39" in status_result.stdout
    finally:
        lease.close()


def test_daemon_skips_same_refused_prd_lock_until_release(tmp_path, monkeypatch):
    """权威拒绝后退避，心跳更新不产生新认领，释放后立即重查。"""
    prd = "tasks/pending/lock.md"
    script = tmp_path / "scripts/shared/just/prd_lock.py"
    lock = tmp_path / "tasks/evidence/lock/active.lock"
    for path in (script, tmp_path / prd, lock):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    lock.write_text('{"started_at":"first","heartbeat_at":"1"}', encoding="utf-8")
    lease = PrdActivityLease(tmp_path, prd, 377, "demo")
    monkeypatch.setattr(
        lease, "_run_lock_command", lambda *_: subprocess.CompletedProcess([], 1, "busy", "")
    )
    assert not lease.defer_conflicting_claim()
    with pytest.raises(PrdActivityConflictError):
        lease.start()
    lock.write_text('{"started_at":"first","heartbeat_at":"2"}', encoding="utf-8")
    assert PrdActivityLease(tmp_path, prd, 377, "demo").defer_conflicting_claim()
    lock.unlink()
    assert not lease.defer_conflicting_claim()


def test_github_issue_reclaims_same_worktree_lock(tmp_path):
    """从真实 GitHub 模型恢复时，在原工作树刷新锁，不从主仓库抢锁。"""
    from backend.infrastructure.github_models import IssueSummary
    from tests.support.agent_runner import create_commit, init_git_repo, run_git

    repo = init_git_repo(tmp_path / "repo")
    script = Path("scripts/shared/just/prd_lock.py")
    (repo / script.parent).mkdir(parents=True)
    shutil.copy2(Path(__file__).resolve().parents[1] / script, repo / script)
    relative = "tasks/pending/example.md"
    (repo / relative).parent.mkdir(parents=True)
    (repo / relative).write_text("# Example", encoding="utf-8")
    run_git(repo, "add", str(script), relative)
    create_commit(repo, "seed")
    issue = IssueSummary(42, "example", "https://github.com/org/repo/issues/42", "", ())
    branch = "kc/org/repo/issue-42"
    tree = repo / ".kc-worktrees" / branch
    run_git(repo, "worktree", "add", "-b", branch, str(tree))
    subprocess.run(["python3", str(script), "claim", relative], cwd=tree, check=True)
    lock = repo / "tasks/evidence/example/active.lock"
    original = json.loads(lock.read_text(encoding="utf-8"))
    lease = PrdActivityLease(repo, relative, issue, "codex")
    lease.start()
    try:
        refreshed = json.loads(lock.read_text(encoding="utf-8"))
        assert refreshed["started_at"] == original["started_at"]
        assert refreshed["worktree"] == str(tree.relative_to(repo).as_posix())
    finally:
        lease.close()
    assert not lock.exists()
