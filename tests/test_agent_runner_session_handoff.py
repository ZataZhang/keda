"""新会话交接经过真实 Git、SQLite 和假执行器进程的边界测试。"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases.agent_invocation_tracing import PHASE_REVIEW
from backend.core.use_cases.issue_workspace import bind_issue_workspace, issue_branch_candidates
from tests.test_agent_invocation_flow import _InvocationRunHarness, _success_script_body
from tests.test_agent_runner_structured_evidence import _write_manifest

_ISSUE = IssueSummary(
    242, "resume", "https://github.com/org/test/issues/242", "PRD path: `tasks/pending/demo.md`", ()
)
_MARKER = "KC 新会话交接"


@pytest.fixture
def harness(tmp_path: Path) -> _InvocationRunHarness:
    """准备双向绑定的工作树，捕获实际交给执行器的提示词。"""
    flow = _InvocationRunHarness(
        tmp_path,
        script_body=(
            "import sys, pathlib\npathlib.Path('received').write_text(sys.argv[-1], encoding='utf-8')\n"
            "if 'expired-session' in sys.argv: sys.exit(1)\n" + _success_script_body()
        ),
    )
    root = flow.worktree
    branch = issue_branch_candidates(_ISSUE)[0]
    subprocess.run(["git", "branch", "-m", branch], cwd=root, check=True)
    bind_issue_workspace(root, _ISSUE, root, branch=branch)
    flow.invoke(
        issue=_ISSUE,
        prompt="old private prompt",
        model_selection=ModelSelection(agent="claude", model="old-model"),
    )
    assert _MARKER not in (root / "received").read_text(encoding="utf-8")
    return flow


@pytest.mark.parametrize("delivery", ["argv_tail", "stdin", "flag"])
def test_new_model_receives_workspace_and_evidence_gaps(
    harness: _InvocationRunHarness, delivery: str
) -> None:
    root = harness.worktree
    spec = harness.config.agents["claude"]
    profile = replace(
        spec.profiles["run"],
        prompt_delivery=delivery,
        prompt_flag="--prompt" if delivery == "flag" else None,
    )
    updated = replace(spec, profiles={**spec.profiles, "run": profile})
    harness.config = replace(harness.config, agents={**harness.config.agents, "claude": updated})
    if delivery == "stdin":
        (root / "fake_agent_flow.py").write_text(
            "import sys, pathlib\npathlib.Path('received').write_text(sys.stdin.read(), encoding='utf-8')\n"
            + _success_script_body(),
            encoding="utf-8",
        )
    prd = root / "tasks/pending/demo.md"
    prd.parent.mkdir(parents=True, exist_ok=True)
    prd.write_text(
        "## Acceptance Checklist\n- [x] 已实现\n- [ ] 补回归\n### Human-Confirmed\n- [ ] 人工验收\n"
        "## Change Log\n### 修复关联\n- Review: 84 项通过，门禁待跑 token=hidden\n",
        encoding="utf-8",
    )
    directory = root / "tasks/evidence/demo"
    _write_manifest(directory)
    (directory / "rv-1-run.txt").touch()
    (root / ".env").write_text("SECRET=hidden", encoding="utf-8")
    harness.invoke(
        issue=_ISSUE,
        prompt="keep current directions",
        model_selection=ModelSelection(agent="claude", model="new-model"),
    )
    received = (root / "received").read_text(encoding="utf-8")
    assert received.count(_MARKER) == 1, received
    for expected in (
        "keep current directions",
        "old-model",
        "new-model",
        "HEAD=",
        "已实现",
        "补回归",
        "修复关联",
        "验证自述",
        "84 项",
        "rv-1 空文件",
        "rv-2 缺失",
        "均不代表验证通过",
    ):
        assert expected in received, received
    for private in (
        "old private prompt",
        "sess-abc-123",
        "人工验收",
        ".env",
        "hidden",
        "uv run pytest",
    ):
        assert private not in received


def test_resume_review_and_other_repository_do_not_inherit(harness: _InvocationRunHarness) -> None:
    received = harness.worktree / "received"
    harness.invoke(issue=_ISSUE, resume_session_id="sess-abc-123")
    assert _MARKER not in received.read_text(encoding="utf-8")
    harness.invoke(issue=_ISSUE, phase=PHASE_REVIEW)
    assert _MARKER not in received.read_text(encoding="utf-8")
    other = IssueSummary(242, "other", "https://github.com/other/test/issues/242", "", ())
    harness.invoke(issue=other)
    assert _MARKER not in received.read_text(encoding="utf-8")


def test_broken_manifest_and_external_prd_do_not_block(
    harness: _InvocationRunHarness, tmp_path: Path
) -> None:
    root = harness.worktree
    external = tmp_path / "private.md"
    external.write_text("## Acceptance Checklist\n- [x] private marker", encoding="utf-8")
    prd = root / "tasks/pending/demo.md"
    prd.parent.mkdir(parents=True, exist_ok=True)
    prd.symlink_to(external)
    manifest = root / "tasks/evidence/demo/evidence.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("{invalid", encoding="utf-8")
    harness.invoke(issue=_ISSUE)
    received = (root / "received").read_text(encoding="utf-8")
    assert "结果未知" in received and "private marker" not in received


def test_failed_resume_uses_last_started_work(harness: _InvocationRunHarness) -> None:
    harness.invoke(issue=_ISSUE, resume_session_id="expired-session", prompt="recover now")
    received = (harness.worktree / "received").read_text(encoding="utf-8")
    assert received.count(_MARKER) == 1 and "recover now" in received
    assert "old-model" in received and "进程=ok" in received
    assert len(harness.events()) == 6
