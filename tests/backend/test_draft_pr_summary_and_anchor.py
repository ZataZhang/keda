"""以真实 Git 工作树验证实现摘要交接和发布锚点。"""

from __future__ import annotations

import subprocess
from pathlib import Path

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    GeneratedContentConfig,
    GeneratedContentTargetConfig,
    GitConfig,
    IssueSummary,
)
from backend.core.use_cases.agent_runner_publish import create_draft_pr
from backend.core.use_cases.agent_runner_validation import ensure_evidence_dir_excluded
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient


class UnusedContentGenerator:
    """发布若触发内容生成就立刻失败。"""

    def __init__(self) -> None:
        self.calls = 0

    def generate(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        timeout: int | None = None,
        model_selection: object = None,
    ) -> CommandResult:
        self.calls += 1
        raise AssertionError("摘要存在时不应调用内容生成器")


def _git(process_runner: SubprocessRunner, cwd: Path, *arguments: str) -> str:
    """通过项目进程端口运行真实 Git 命令。"""
    return process_runner.run(["git", *arguments], cwd=cwd).stdout.strip()


def _committed_worktree(path: Path, process_runner: SubprocessRunner) -> None:
    """创建带 Issue 分支和真实提交的本地 Git 仓库。"""
    subprocess.run(["git", "init", "-b", "main", str(path)], check=True, capture_output=True)
    _git(process_runner, path, "config", "user.email", "rv@example.invalid")
    _git(process_runner, path, "config", "user.name", "RV Fixture")
    _git(process_runner, path, "commit", "--allow-empty", "-m", "base")
    _git(process_runner, path, "checkout", "-b", "issue-474")
    (path / "change.py").write_text("feature = True\n", encoding="utf-8")
    _git(process_runner, path, "add", "change.py")
    _git(process_runner, path, "commit", "-m", "feat: add feature")


def test_create_draft_pr_consumes_ignored_summary_without_generator(tmp_path: Path) -> None:
    """工作树摘要优先于配置生成，并保持 Git 状态干净。"""
    process_runner = SubprocessRunner()
    worktree_path = tmp_path / "issue-worktree"
    worktree_path.mkdir()
    _committed_worktree(worktree_path, process_runner)
    config = AppConfig(
        git=GitConfig(remote="origin", base_branch="main"),
        generated_content=GeneratedContentConfig(
            enabled=True,
            draft_pr=GeneratedContentTargetConfig(
                enabled=True,
                mode="agent",
                output="markdown",
                prompt="Generate a Draft PR",
            ),
        ),
    )
    ensure_evidence_dir_excluded(worktree_path, config, process_runner)
    summary_path = worktree_path / ".kedacode" / "draft-pr-summary.md"
    summary_path.parent.mkdir(parents=True)
    summary_path.write_text(
        "# Preserve the implementer summary\n\n## Summary\n\nThe exact useful context.\n",
        encoding="utf-8",
    )
    assert _git(process_runner, worktree_path, "status", "--porcelain") == ""
    issue = IssueSummary(
        number=474,
        title="Progress forwarding and Draft PR publishing",
        url="https://github.com/example/repo/issues/474",
        body="Feature validation",
        labels=(),
    )
    generator = UnusedContentGenerator()
    github_client = FakeGitHubClient(issue.url)
    create_draft_pr(
        issue,
        worktree_path,
        config,
        github_client,
        process_runner,
        content_generator=generator,
    )

    created_pr = next(call for call in github_client.calls if call["method"] == "create_draft_pr")
    assert created_pr["title"] == "Preserve the implementer summary"
    assert "Closes #474" in created_pr["body"]
    assert "The exact useful context." in created_pr["body"]
    assert "Preserve the implementer summary" not in created_pr["body"]
    assert generator.calls == 0
    assert _git(process_runner, worktree_path, "status", "--porcelain") == ""


def test_invalid_utf8_summary_does_not_block_publication(tmp_path: Path) -> None:
    """损坏的摘要应退回确定性正文，而不是阻断发布。"""
    process_runner = SubprocessRunner()
    _committed_worktree(tmp_path, process_runner)
    summary_path = tmp_path / ".kedacode" / "draft-pr-summary.md"
    summary_path.parent.mkdir()
    summary_path.write_bytes(b"\xff")
    issue = IssueSummary(
        number=474,
        title="Feature",
        url="https://github.com/example/repo/issues/474",
        body="",
        labels=(),
    )
    github_client = FakeGitHubClient(issue.url)
    create_draft_pr(issue, tmp_path, AppConfig(), github_client, process_runner)
    created_pr = next(call for call in github_client.calls if call["method"] == "create_draft_pr")
    assert "Closes #474" in created_pr["body"]
