"""``kc handoff`` 结构化中途交接与改派原语测试。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.api import cli as cli_module
from backend.api.cli_exit_codes import ExitCode
from backend.core.shared.models.agent_runner import IssueSummary, PromptConfig
from backend.core.use_cases.agent_runner_feedback import build_prompt
from backend.core.use_cases.agent_runner_handoff import (
    HandoffError,
    collect_pending_handoffs,
    create_handoff_instruction,
    mark_handoffs_consumed,
    render_pending_handoffs_prompt_section,
)


class _FakeGitHubClient:
    """内存 GitHub 替身，记录评论并支持控制 Issue 状态。"""

    def __init__(
        self,
        *,
        issue_number: int = 530,
        state: str = "OPEN",
        comments: list[str] | None = None,
        missing: bool = False,
    ) -> None:
        """初始化内存替身。"""
        self._issue_number = issue_number
        self._state = state
        self._missing = missing
        self.comments: list[str] = list(comments or [])

    def get_issue(self, issue_number: int) -> SimpleNamespace:
        """返回模拟 Issue 或抛出不存在错误。"""
        if self._missing or issue_number != self._issue_number:
            raise RuntimeError(f"Issue #{issue_number} not found")
        return SimpleNamespace(
            number=issue_number,
            title="Test issue",
            url=f"https://github.com/example/repo/issues/{issue_number}",
            state=self._state,
            labels=("agent/running",),
            body="Initial body",
        )

    def list_issue_comments(self, issue_number: int) -> list[str]:
        """返回当前评论列表副本。"""
        return list(self.comments)

    def comment_issue(self, issue_number: int, body: str) -> None:
        """追加评论到内存列表。"""
        self.comments.append(body)


def test_create_handoff_dry_run_and_active_claim_non_interrupting() -> None:
    """活跃 claim 存在时，kc handoff 不中断运行并返回 next_handoff 与 holder 信息。"""
    claim_comment = (
        "## Agent Runner Claimed\n\n"
        '<!-- kc:claim host="workstation.local" pid="4242" agent="codex" -->'
    )
    client = _FakeGitHubClient(issue_number=530, comments=[claim_comment])

    preview = create_handoff_instruction(
        issue_number=530,
        message="请顺便在 --json 输出里补齐 delete_command 字段",
        preset="codex-terra-medium",
        dry_run=True,
        github_client=client,
        this_host="workstation.local",
        pid_alive=lambda pid: pid == 4242,
    )
    assert preview.dry_run is True
    assert preview.effective_at == "next_handoff"
    assert preview.active_claim is not None
    assert preview.active_claim.host == "workstation.local"
    assert preview.active_claim.pid == 4242
    assert len(client.comments) == 1

    written = create_handoff_instruction(
        issue_number=530,
        message="请顺便在 --json 输出里补齐 delete_command 字段",
        preset="codex-terra-medium",
        dry_run=False,
        github_client=client,
        this_host="workstation.local",
        pid_alive=lambda pid: pid == 4242,
    )
    assert written.dry_run is False
    assert written.effective_at == "next_handoff"
    assert len(client.comments) == 2
    assert "kc:handoff-instruction" in client.comments[-1]


def test_create_handoff_rejects_empty_message_and_closed_or_missing_issue() -> None:
    """空白消息、已关闭 Issue 和不存在 Issue 应返回对应错误类别且不写入评论。"""
    open_client = _FakeGitHubClient(issue_number=530, state="OPEN")
    with pytest.raises(HandoffError) as empty_exc:
        create_handoff_instruction(
            issue_number=530,
            message="   ",
            github_client=open_client,
        )
    assert empty_exc.value.code_kind == "usage"
    assert open_client.comments == []

    closed_client = _FakeGitHubClient(issue_number=530, state="CLOSED")
    with pytest.raises(HandoffError) as closed_exc:
        create_handoff_instruction(
            issue_number=530,
            message="追加需求",
            github_client=closed_client,
        )
    assert closed_exc.value.code_kind == "not_found"

    missing_client = _FakeGitHubClient(issue_number=530, missing=True)
    with pytest.raises(HandoffError) as missing_exc:
        create_handoff_instruction(
            issue_number=999,
            message="追加需求",
            github_client=missing_client,
        )
    assert missing_exc.value.code_kind == "not_found"


def test_collect_pending_handoffs_prompt_injection_and_consumed_idempotency(
    tmp_path: Path,
) -> None:
    """多条未消费指令按顺序拼接，覆盖取最新非空值，标记消费后不再重复注入。"""
    client = _FakeGitHubClient(issue_number=530)
    first = create_handoff_instruction(
        issue_number=530,
        message="第一条追加：补充 --json 字段",
        agent="claude",
        preset="claude-sonnet",
        github_client=client,
    )
    second = create_handoff_instruction(
        issue_number=530,
        message="第二条追加：补一条单元测试",
        preset="codex-terra-medium",
        github_client=client,
    )

    batch = collect_pending_handoffs(client.comments)
    assert batch.has_pending is True
    assert batch.handoff_ids == (first.handoff_id, second.handoff_id)
    assert batch.agent_override == "claude"
    assert batch.preset_override == "codex-terra-medium"

    section = render_pending_handoffs_prompt_section(batch)
    issue = IssueSummary(
        number=530,
        title="Test issue",
        url="https://github.com/example/repo/issues/530",
        body="Initial body",
        labels=(),
    )
    prompt = build_prompt(
        issue,
        tmp_path,
        PromptConfig(),
        phase="execution",
        pending_handoffs_section=section,
    )
    assert "第一条追加：补充 --json 字段" in prompt
    assert "第二条追加：补一条单元测试" in prompt

    mark_handoffs_consumed(
        issue_number=530,
        handoff_ids=batch.handoff_ids,
        commit_sha="abc1234",
        github_client=client,
    )
    after = collect_pending_handoffs(client.comments)
    assert after.has_pending is False
    assert after.handoff_ids == ()


def test_cli_handoff_json_and_dry_run_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """通过真实 CLI 入口验证 --json 纯净输出、--dry-run 返回 10 与错误退出码。"""
    fake_client = _FakeGitHubClient(issue_number=530)
    fake_context = SimpleNamespace(
        repo_path=tmp_path,
        repo_id="keda",
        config=SimpleNamespace(),
    )

    with (
        patch(
            "backend.api.cli_parsed_commands.handoff._resolve_initialized_repository_contexts",
            return_value=[fake_context],
        ),
        patch(
            "backend.api.cli_reexports.create_github_client",
            return_value=fake_client,
        ),
    ):
        dry_code = cli_module.main(
            [
                "handoff",
                "--issue",
                "530",
                "--message",
                "预览追加需求",
                "--dry-run",
                "--json",
            ]
        )
        assert dry_code == int(ExitCode.DRY_RUN_OK)
        dry_payload = json.loads(capsys.readouterr().out)
        assert dry_payload["dry_run"] is True
        assert dry_payload["effective_at"] == "next_handoff"

        ok_code = cli_module.main(
            [
                "handoff",
                "--issue",
                "530",
                "--message",
                "正式追加需求",
                "--json",
            ]
        )
        assert ok_code == 0
        ok_payload = json.loads(capsys.readouterr().out)
        assert ok_payload["dry_run"] is False
        assert ok_payload["issue_number"] == 530

        usage_code = cli_module.main(
            [
                "handoff",
                "--issue",
                "530",
                "--message",
                "   ",
                "--json",
            ]
        )
        assert usage_code == int(ExitCode.USAGE)


def test_create_handoff_ignores_stale_claim_when_running_label_absent() -> None:
    """Issue 无 agent/running 标签（如已 agent/blocked）时，旧 PID 复用不得误报 active_claim。"""
    claim_comment = (
        "## Agent Runner Claimed\n\n"
        '<!-- kc:claim host="workstation.local" pid="26583" agent="codex" -->'
    )
    client = _FakeGitHubClient(issue_number=530, comments=[claim_comment])
    original_get_issue = client.get_issue

    def _blocked_issue(issue_number: int) -> SimpleNamespace:
        issue = original_get_issue(issue_number)
        issue.labels = ("agent/blocked", "type/feature")
        return issue

    client.get_issue = _blocked_issue  # type: ignore[method-assign]

    result = create_handoff_instruction(
        issue_number=530,
        message="追加要求",
        dry_run=True,
        github_client=client,
        running_label="agent/running",
        this_host="workstation.local",
        pid_alive=lambda pid: pid == 26583,
    )
    assert result.active_claim is None
    assert result.effective_at == "next_handoff"


def test_load_pending_handoffs_and_rework_prompt() -> None:
    """从 Issue 评论加载未消费交接指令并渲染局部返工提示词。"""
    from backend.core.use_cases.agent_runner_handoff import (
        build_handoff_rework_prompt,
        load_pending_handoffs_for_issue,
    )

    client = _FakeGitHubClient(issue_number=530)
    created = create_handoff_instruction(
        issue_number=530,
        message="在 --json 输出里补充 delete_command 字段",
        agent="claude",
        github_client=client,
    )
    batch = load_pending_handoffs_for_issue(530, client)
    assert batch.handoff_ids == (created.handoff_id,)
    assert batch.agent_override == "claude"

    rework_prompt = build_handoff_rework_prompt(530, "Test issue", batch)
    assert "Issue #530" in rework_prompt
    assert "在 --json 输出里补充 delete_command 字段" in rework_prompt
