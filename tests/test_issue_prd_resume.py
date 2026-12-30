"""用真实 Git 工作树回放发布材料核对与中断续跑。"""

from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    GitConfig,
    IssueSummary,
    WorktreeConfig,
)
from backend.core.use_cases.agent_runner_commit import wip_checkpoint_subject
from backend.core.use_cases.agent_runner_worktree_create import create_or_reuse_worktree
from backend.core.use_cases.issue_prd_publication import ensure_published_materials
from backend.core.use_cases.issue_prd_resume import PublicationReuse
from backend.infrastructure.process_runner import SubprocessRunner
from tests.test_agent_runner_prd_delivery import _COMPLETE_CHANGE_LOG_ENTRY
from tests.test_issue_prd_publication import _create_git_remote, _run_git

_BRANCH = "kc/example/repo/issue-42"
_URL = "https://github.com/example/repo/issues/42"
_PRD = "tasks/pending/task.md"
_ARCHIVE = "tasks/archive/task.md"
_PLAN = "tasks/evidence/task/task.verification-plan.md"
_ORIGINAL = f"# PRD: Task\n\n- GitHub Issue: {_URL}\n\n## Progress\n"

_PROGRESS = _ORIGINAL + "\n## Change Log\n" + _COMPLETE_CHANGE_LOG_ENTRY


@pytest.fixture
def published_task(
    tmp_path: Path, request: pytest.FixtureRequest
) -> tuple[Path, IssueSummary, AppConfig]:
    """从本地远端发布后通过真实创建入口准备任务。"""
    repo = tmp_path / "repo"
    _create_git_remote(repo, tmp_path / "remote.git")
    if getattr(request, "param", None) == "shared":
        (repo / "guide.md").write_text("old\n" + "line\n" * 10 + "old\n", encoding="utf-8")
        _run_git(repo, "add", "guide.md")
        _run_git(repo, "commit", "-m", "shared guide")
    _run_git(repo, "checkout", "-b", _BRANCH)
    (repo / _PRD).parent.mkdir(parents=True)
    (repo / _PRD).write_text(_ORIGINAL, encoding="utf-8")
    (repo / "guide.md").write_text("published", encoding="utf-8")
    _run_git(repo, "add", _PRD, "guide.md")
    if getattr(request, "param", None) == "shared":
        (repo / "guide.md").write_text("published\n" + "line\n" * 10 + "old\n", encoding="utf-8")
        _run_git(repo, "add", "guide.md")
    elif getattr(request, "param", None) == "navigation":
        (repo / "mkdocs.yml").write_text(
            "site_name: demo\nformat: !!python/name:demo.extension\nnav:\n  - Home: index.md\n",
            encoding="utf-8",
        )
        _run_git(repo, "add", "mkdocs.yml")
    elif getattr(request, "param", False):
        (repo / _PLAN).parent.mkdir(parents=True)
        (repo / _PLAN).write_text("initial", encoding="utf-8")
        _run_git(repo, "add", _PLAN)
    _run_git(repo, "commit", "-m", "publish")
    commit = _run_git(repo, "rev-parse", "HEAD").stdout.strip()
    _run_git(repo, "push", "origin", _BRANCH)
    _run_git(repo, "checkout", "main")
    _run_git(repo, "branch", "-D", _BRANCH)
    body = (
        f"- PRD path: `{_PRD}`\n<!-- kc:submission {'a' * 32} -->\n"
        f"<!-- kc:prd-publication version=1 state=published queue_ready=true branch={_BRANCH} commit={commit} -->"
    )
    issue = IssueSummary(42, "Task", _URL, body, ())
    tree = repo / ".kc-worktrees" / _BRANCH
    config = AppConfig(
        git=GitConfig(remote="origin", base_branch="main"),
        worktree=WorktreeConfig(
            create_command=f'git worktree add -b {{issue_branch}} "{tree}" {{base_branch}}',
            reuse_command="git status --short",
            path_command=f'echo "{tree}"',
            provision_database=False,
        ),
    )
    return repo, issue, config


def test_resume_preserves_pending_then_archived_prd(published_task):
    repo, issue, config = published_task
    runner = SubprocessRunner()
    tree = create_or_reuse_worktree(repo, issue, config, runner)
    (tree / _PRD).write_text(_PROGRESS, encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        create_or_reuse_worktree(repo, issue, config, runner)
    (tree / _PLAN).parent.mkdir(parents=True)
    (tree / _PLAN).write_text("RV-1", encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner)
    (tree / _PRD).write_text(_ORIGINAL + "unlogged", encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    (tree / _PRD).write_text(_PROGRESS, encoding="utf-8")
    (tree / "upstream").write_text("stack", encoding="utf-8")
    _run_git(tree, "add", "upstream")
    before = _run_git(tree, "status", "--porcelain").stdout
    assert create_or_reuse_worktree(repo, issue, config, runner) == tree
    assert _run_git(tree, "status", "--porcelain").stdout == before
    assert (tree / _PRD).read_text(encoding="utf-8") == _PROGRESS
    (tree / _ARCHIVE).parent.mkdir(parents=True)
    _run_git(tree, "mv", _PRD, _ARCHIVE)
    _run_git(tree, "add", _PLAN)
    _run_git(tree, "commit", "-m", "archive")
    (tree / _ARCHIVE).write_text(_PROGRESS + "rework", encoding="utf-8")
    assert create_or_reuse_worktree(repo, issue, config, runner) == tree
    assert not (tree / _PRD).exists()
    assert (tree / _ARCHIVE).read_text(encoding="utf-8") == _PROGRESS + "rework"


def test_reject_unrelated_changes_on_resume(published_task):
    repo, issue, config = published_task
    runner = SubprocessRunner()
    tree = create_or_reuse_worktree(repo, issue, config, runner)
    (tree / _PLAN).parent.mkdir(parents=True)
    (tree / _PLAN).write_text("RV-1", encoding="utf-8")
    (tree / _ARCHIVE).parent.mkdir(parents=True)
    (tree / _PRD).unlink()
    for content in (None, _PROGRESS.replace("/42", "/43"), _PROGRESS.replace("Task", "Other")):
        if content:
            (tree / _ARCHIVE).write_text(content, encoding="utf-8")
        with pytest.raises(ValueError, match="published materials differ"):
            ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    (tree / _ARCHIVE).write_text(_ORIGINAL, encoding="utf-8")
    (tree / _PRD).write_text(_PROGRESS, encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    (tree / _ARCHIVE).unlink()
    (tree / "guide.md").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    _run_git(tree, "restore", "guide.md")
    (tree / ".agent-runner/issue-workspace.json").unlink()
    with pytest.raises(ValueError, match="published materials differ"):
        create_or_reuse_worktree(repo, issue, config, runner)
    assert not (tree / ".agent-runner/issue-workspace.json").exists()


@pytest.mark.parametrize("published_task", [True, False], indirect=True)
def test_resume_only_owned_checkpoint(published_task):
    repo, issue, config = published_task
    runner = SubprocessRunner()
    tree = create_or_reuse_worktree(repo, issue, config, runner)
    (tree / _PLAN).parent.mkdir(parents=True, exist_ok=True)
    (tree / _PLAN).write_text("RV-1", encoding="utf-8")
    (tree / "guide.md").write_text("progress", encoding="utf-8")
    (tree / _PRD).write_text(_PROGRESS, encoding="utf-8")
    _run_git(tree, "add", _PRD, _PLAN, "guide.md")
    _run_git(tree, "commit", "-m", wip_checkpoint_subject(420))
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    _run_git(tree, "commit", "--amend", "-m", wip_checkpoint_subject(42))
    assert create_or_reuse_worktree(repo, issue, config, runner) == tree
    (tree / "guide.md").write_text("unknown", encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    assert (tree / "guide.md").read_text(encoding="utf-8") == "unknown"


def test_resume_declared_stack_merge_only(published_task):
    repo, issue, config = published_task
    runner = SubprocessRunner()
    tree = create_or_reuse_worktree(repo, issue, config, runner)
    upstream = "kc/example/repo/issue-41"
    _run_git(tree, "checkout", "-b", upstream)
    (tree / "guide.md").write_text("upstream", encoding="utf-8")
    _run_git(tree, "commit", "-am", "upstream")
    _run_git(tree, "checkout", _BRANCH)
    _run_git(tree, "merge", "--no-ff", upstream, "-m", "stack")
    (tree / _PLAN).parent.mkdir(parents=True)
    (tree / _PLAN).write_text("RV-1", encoding="utf-8")
    with pytest.raises(ValueError, match="published materials differ"):
        ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
    declared = replace(issue, body=issue.body + '\n<!-- kc:depends-on #41 mode="stack" -->')
    assert create_or_reuse_worktree(repo, declared, config, runner) == tree


def test_resume_only_committed_archive_links(tmp_path):
    """真实 Git 提交的链接迁移可识别，正文改变和不存在的归档都不能放行。"""
    from backend.core.use_cases.issue_prd_resume import _only_archived_links

    def git_output(*args):
        return _run_git(tmp_path, *args).stdout

    git_output("init")
    git_output("config", "user.name", "Test Runner")
    git_output("config", "user.email", "runner@example.invalid")
    index = tmp_path / "tasks/plan.md"
    archive = tmp_path / "tasks/archive/upstream.md"
    archive.parent.mkdir(parents=True)
    index.write_text("[up](pending/upstream.md)\n", encoding="utf-8")
    git_output("add", ".")
    git_output("commit", "-m", "publish")
    baseline = git_output("rev-parse", "HEAD").strip()
    index.write_text("[up](archive/upstream.md)\n", encoding="utf-8")
    git_output("commit", "-am", "move link")
    assert not _only_archived_links("tasks/plan.md", baseline, git_output)
    archive.write_text("archived", encoding="utf-8")
    git_output("add", ".")
    git_output("commit", "-m", "archive")
    assert _only_archived_links("tasks/plan.md", baseline, git_output)
    index.write_text("[changed](archive/upstream.md)\n", encoding="utf-8")
    git_output("commit", "-am", "change content")
    assert not _only_archived_links("tasks/plan.md", baseline, git_output)


@pytest.mark.parametrize("published_task", ["shared"], indirect=True)
def test_resume_via_main_requires_clean_merge_and_unchanged_companions(published_task):
    """只认可从发布点自动合入远端主线的结果，保留后续计划但拒绝附件改写。"""
    repo, issue, config = published_task
    runner = SubprocessRunner()
    declared = replace(issue, body=issue.body + "\n<!-- kc:depends-on #41 -->")
    tree = create_or_reuse_worktree(repo, declared, config, runner)
    (repo / "guide.md").write_text("old\n" + "line\n" * 10 + "main\n", encoding="utf-8")
    _run_git(repo, "commit", "-am", "main update")
    _run_git(tree, "merge", "--no-ff", "main", "-m", "integrate")
    (tree / _PLAN).parent.mkdir(parents=True)
    (tree / _PLAN).write_text("RV-1", encoding="utf-8")
    _run_git(tree, "add", _PLAN)
    _run_git(tree, "commit", "-m", "record plan")
    with pytest.raises(ValueError, match="published materials differ"):
        create_or_reuse_worktree(repo, declared, config, runner)
    _run_git(repo, "push", "origin", "main")
    with pytest.raises(ValueError, match="published materials differ"):
        create_or_reuse_worktree(repo, issue, config, runner)
    assert create_or_reuse_worktree(repo, declared, config, runner) == tree
    (tree / "guide.md").write_text("tampered", encoding="utf-8")
    _run_git(tree, "commit", "-am", "rewrite")
    with pytest.raises(ValueError, match="published materials differ"):
        create_or_reuse_worktree(repo, declared, config, runner)


def test_via_main_sync_and_conflict_preserve_publication(published_task):
    """真实远端落后时先合并，脏树或冲突不改现场。"""
    repo, issue, config = published_task
    runner = SubprocessRunner()
    issue = replace(issue, body=issue.body + "\n<!-- kc:depends-on #41 -->")

    def advance(path, body):
        (repo / path).write_text(body, encoding="utf-8")
        _run_git(repo, "add", path)
        _run_git(repo, "commit", "-m", "upstream")
        _run_git(repo, "push", "origin", "main")

    advance("upstream", "one")
    tree = create_or_reuse_worktree(repo, issue, config, runner)
    assert (tree / "upstream").read_text(encoding="utf-8") == "one"
    ensure_published_materials(issue, tree, runner)
    before = _run_git(tree, "rev-parse", "HEAD").stdout
    advance("upstream", "two")
    (tree / "dirty").write_text("keep", encoding="utf-8")
    with pytest.raises(RuntimeError, match="未完成"):
        create_or_reuse_worktree(repo, issue, config, runner)
    assert (tree / "dirty").read_text(encoding="utf-8") == "keep"
    (tree / "dirty").unlink()
    from backend.core.shared.interfaces.runner_claim_guard import (
        clear_active_runner_claim_guard,
        set_active_runner_claim_guard,
    )
    from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost

    def revoked():
        raise ClaimLeaseLost("revoked")

    set_active_runner_claim_guard(revoked)
    try:
        with pytest.raises(ClaimLeaseLost):
            create_or_reuse_worktree(repo, issue, config, runner)
    finally:
        clear_active_runner_claim_guard()
    assert _run_git(tree, "rev-parse", "HEAD").stdout == before
    advance("guide.md", "conflicting")
    with pytest.raises(RuntimeError, match="冲突"):
        create_or_reuse_worktree(repo, issue, config, runner)
    assert _run_git(tree, "rev-parse", "HEAD").stdout == before
    assert not _run_git(tree, "status", "--porcelain").stdout


@pytest.mark.parametrize("published_task", ["navigation"], indirect=True)
def test_navigation_resume_without_plan(published_task):
    """发布清单包含导航时只接纳可定位的新文档，不准借机改变已有配置。"""
    repo, issue, config = published_task
    runner = SubprocessRunner()
    tree = create_or_reuse_worktree(repo, issue, config, runner)
    path = tree / "mkdocs.yml"
    original = path.read_text(encoding="utf-8")
    addition = "  - 新文档: guide.md\n"
    path.write_text(original + addition, encoding="utf-8")
    with pytest.raises(ValueError, match="materials differ"):
        create_or_reuse_worktree(repo, issue, config, runner)
    (tree / "docs").mkdir()
    (tree / "docs/guide.md").write_text("# guide", encoding="utf-8")
    assert create_or_reuse_worktree(repo, issue, config, runner) == tree
    for updated in (
        original + addition + "plugins: []\n",
        original.replace("index", "guide"),
        original + "  - Other: ../guide.md\n",
    ):
        path.write_text(updated, encoding="utf-8")
        with pytest.raises(ValueError, match="materials differ"):
            ensure_published_materials(issue, tree, runner, reuse=PublicationReuse())
