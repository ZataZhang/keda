"""纯 Markdown 改动跳过全量验证的回归测试。"""

from __future__ import annotations

from pathlib import Path

from backend.core.shared.models.agent_runner import CommandResult
from backend.core.use_cases.run_agent_execution_loop import _has_only_non_code_changes


class _StubRunner:
    def __init__(self, status_stdout: str, head_sha: str, diff_stdout: str = "") -> None:
        self._status_stdout = status_stdout
        self._head_sha = head_sha
        self._diff_stdout = diff_stdout

    def run(self, command, *, cwd, check=True, **kwargs):  # noqa: ANN001, ANN201
        cmd = tuple(command)
        if cmd[:2] == ("git", "status"):
            return CommandResult(cmd, 0, self._status_stdout, "")
        if cmd[:2] == ("git", "rev-parse"):
            return CommandResult(cmd, 0, f"{self._head_sha}\n", "")
        if cmd[:2] == ("git", "diff"):
            return CommandResult(cmd, 0, self._diff_stdout, "")
        return CommandResult(cmd, 0, "", "")


def test_has_only_non_code_changes_true_for_markdown_only(tmp_path: Path) -> None:
    """仅修改 .md 文件时应返回 True，跳过全量验证。"""
    runner = _StubRunner(
        status_stdout=" M tasks/pending/P1-FEAT-demo.md\n?? docs/notes.md\n",
        head_sha="abc123",
    )
    assert _has_only_non_code_changes(tmp_path, "abc123", runner) is True  # type: ignore[arg-type]


def test_has_only_non_code_changes_false_when_code_modified(tmp_path: Path) -> None:
    """包含任意非 .md 文件改动时应返回 False，继续执行完整验证。"""
    runner = _StubRunner(
        status_stdout=" M tasks/pending/P1-FEAT-demo.md\n M src/backend/app.py\n",
        head_sha="abc123",
    )
    assert _has_only_non_code_changes(tmp_path, "abc123", runner) is False  # type: ignore[arg-type]


def test_has_only_non_code_changes_false_when_clean(tmp_path: Path) -> None:
    """无任何改动时应返回 False。"""
    runner = _StubRunner(status_stdout="", head_sha="abc123")
    assert _has_only_non_code_changes(tmp_path, "abc123", runner) is False  # type: ignore[arg-type]
