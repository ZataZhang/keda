"""依赖策略编辑的 CLI、正文保留和真实 Git 发布验证。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.api.cli import main
from backend.core.shared.models.agent_runner import (
    AppConfig,
    DependencyReference,
    DependencyDeclaration,
    RepositoryRunContext,
)
from backend.core.use_cases.agent_runner_dependencies import (
    parse_dependency_marker,
    parse_delivery_dependencies,
)
from backend.core.use_cases.delivery_dependency_edit import replace_dependency_marker
from backend.core.use_cases.issue_dependency_update import (
    IssueDependencyUpdate,
    update_issue_dependencies,
)
from backend.infrastructure.process_runner import SubprocessRunner
from tests.test_issue_prd_publication import (
    _StatefulGitHubClient,
    _create_git_remote,
    _remote_ref_sha,
    _run_git,
    _run_issue_cli,
)


def _context(repo_path: Path) -> RepositoryRunContext:
    """生成仅供当前测试仓库使用的上下文。"""
    return RepositoryRunContext(
        repo_id="example/repo", display_name="test", repo_path=repo_path, config=AppConfig()
    )


@pytest.mark.parametrize(
    "sequence,upstream_closed", [("via-main", False), ("via-main", True), ("stack", False)]
)
def test_plain_issue_updates_preserve_body_and_use_real_gate(
    tmp_path, sequence, upstream_closed
) -> None:
    """正文不被整段覆盖，via-main 与 stack 使用同一个 Runner 判定入口。"""
    client = _StatefulGitHubClient()
    original = "# Human content\n\n<!-- kc:depends-on #17 -->\n\nKeep me exactly.\n"
    client._issue_get_bodies[199] = original
    client._issue_labels[199] = ("agent/waiting", "type/feature")
    if upstream_closed:
        client._issue_states[198] = "CLOSED"
    result = update_issue_dependencies(
        IssueDependencyUpdate(_context(tmp_path), 199, DependencyDeclaration((198,), sequence)),
        client,
        SubprocessRunner(),
    )
    updated = client.get_issue(199)
    assert updated.body.startswith("# Human content\n\n")
    assert updated.body.endswith("\n\nKeep me exactly.\n")
    assert parse_dependency_marker(updated.body) == DependencyDeclaration((198,), sequence)
    assert result["status_label"] == ("agent/ready" if upstream_closed else "agent/waiting")
    assert "type/feature" in updated.labels


@pytest.mark.parametrize(
    "labels,state",
    [
        (("agent/ready", "Human/Taken-Over"), "OPEN"),
        (("agent/running",), "OPEN"),
        (("agent/ready", "Agent/Running"), "OPEN"),
        (("agent/review",), "OPEN"),
        (("agent/waiting",), "CLOSED"),
    ],
)
def test_active_or_closed_issues_refuse_before_mutation(tmp_path, labels, state) -> None:
    """已开始或关闭的任务不能通过此命令换执行基础。"""
    client = _StatefulGitHubClient()
    client._issue_labels[199] = labels
    client._issue_states[199] = state
    with pytest.raises(ValueError):
        update_issue_dependencies(
            IssueDependencyUpdate(_context(tmp_path), 199, DependencyDeclaration((198,), "stack")),
            client,
            SubprocessRunner(),
        )
    assert not any(call["method"].startswith("edit_") for call in client.calls)


def test_dependency_editor_refuses_cross_repository_reference_without_remote_port() -> None:
    """编辑器不得静默丢弃尚无远端读取端口的跨仓依赖。"""
    client = _StatefulGitHubClient()
    declaration = DependencyDeclaration(
        references=(DependencyReference("github.com", "acme", "alpha", 17),)
    )
    with pytest.raises(ValueError, match="Cross-repository dependencies are not supported"):
        update_issue_dependencies(
            IssueDependencyUpdate(_context(Path(".")), 199, declaration),
            client,
            SubprocessRunner(),
        )
    assert client.calls == []


def test_replace_dependency_marker_preserves_repository_reference_and_condition() -> None:
    """改写 marker 策略时保留仓库身份和逐边放行条件。"""
    declaration = DependencyDeclaration(
        references=(DependencyReference("github.com", "acme", "alpha", 17, "accepted"),)
    )

    replaced = replace_dependency_marker(
        "# Description\n\n<!-- kc:depends-on #42 -->\n",
        declaration,
    )

    expected = (
        "<!-- kc:depends-on " "https://github.com/acme/alpha/issues/17 condition=accepted -->"
    )
    assert expected in replaced
    assert "#42" not in replaced


@pytest.mark.parametrize(
    "dependency_case",
    [
        (["--depends-on", "198"], "stack", '<!-- kc:depends-on #198 mode="stack" -->'),
        (
            ["--depends-on", "197", "--depends-on", "198"],
            "via-main",
            "<!-- kc:depends-on #197 #198 -->",
        ),
    ],
)
def test_real_cli_updates_published_prd_on_isolated_branch(
    tmp_path, monkeypatch, capsys, dependency_case
) -> None:
    """真实 CLI 与 Git 发布同步 PRD、Issue 标记、固定提交和等待标签。"""
    upstream_flags, expected_sequence, expected_marker = dependency_case
    repo_path = tmp_path / "repo"
    remote_path = tmp_path / "remote.git"
    _create_git_remote(repo_path, remote_path)
    prd_path = repo_path / "tasks/pending/feature.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(
        "# PRD: test\n\n## Delivery Dependencies\n- Depends on tasks/issues: #198\n- Gate type: hard\n- Sequence: via-main\n- Notes: preserve this explanation https://example.org/notes\n\n## Acceptance Checklist\n- [ ] preserve this oracle\n",
        encoding="utf-8",
    )
    client = _StatefulGitHubClient()
    assert (
        _run_issue_cli(
            repo_path,
            client,
            monkeypatch,
            ["tasks/pending/feature.md", "--publish-to-issue-branch"],
        )
        == 0
    )
    before_sha = _remote_ref_sha(remote_path, "main")
    client._issue_labels[42] = ("agent/waiting",)
    capsys.readouterr()
    cli_args = ["issue", "dependencies", "set", "42", *upstream_flags, "--json"]
    assert main(cli_args) == 0
    import json

    result = json.loads(capsys.readouterr().out)
    assert result["sequence"] == expected_sequence
    assert result["status_label"] == "agent/waiting"
    assert _remote_ref_sha(remote_path, "main") == before_sha
    updated_prd = prd_path.read_text(encoding="utf-8")
    assert parse_delivery_dependencies(updated_prd).sequence == expected_sequence
    assert "https://example.org/notes" in updated_prd
    assert "preserve this explanation" in updated_prd
    assert "preserve this oracle" in updated_prd
    published_prd = _run_git(
        repo_path, "show", f"{result['prd_commit']}:tasks/pending/feature.md"
    ).stdout
    assert published_prd == updated_prd
    assert expected_marker in client.get_issue(42).body
    # 幂等重试不产生额外提交。
    assert main(cli_args) == 0
    repeated = json.loads(capsys.readouterr().out)
    assert repeated["prd_commit"] == result["prd_commit"]


@pytest.mark.parametrize("sequence_flags", [[], ["--sequence", "stack"]])
def test_create_sequence_syncs_prd_and_issue(tmp_path, monkeypatch, sequence_flags) -> None:
    """创建时缺省或显式选择 stack 均同步写入本地 PRD 和远端 Issue。"""
    repo_path = tmp_path / "repo"
    _create_git_remote(repo_path, tmp_path / "remote.git")
    prd_path = repo_path / "tasks/pending/create.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(
        "# PRD: create\n\n## Acceptance Checklist\n- [ ] create\n", encoding="utf-8"
    )
    client = _StatefulGitHubClient()
    assert (
        _run_issue_cli(
            repo_path,
            client,
            monkeypatch,
            [
                "tasks/pending/create.md",
                "--depends-on",
                "198",
                *sequence_flags,
                "--publish-to-issue-branch",
            ],
        )
        == 0
    )
    assert parse_delivery_dependencies(prd_path.read_text(encoding="utf-8")).sequence == "stack"
    assert parse_dependency_marker(client.get_issue(42).body) == DependencyDeclaration(
        (198,), "stack"
    )


def test_prd_conflict_keeps_remote_and_task_dequeued(tmp_path, monkeypatch) -> None:
    """本地与远端 PRD 不同不得覆盖远端，也不能恢复 ready。"""
    repo_path = tmp_path / "repo"
    remote_path = tmp_path / "remote.git"
    _create_git_remote(repo_path, remote_path)
    prd_path = repo_path / "tasks/pending/conflict.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text("# PRD: conflict\n", encoding="utf-8")
    client = _StatefulGitHubClient()
    assert (
        _run_issue_cli(
            repo_path,
            client,
            monkeypatch,
            ["tasks/pending/conflict.md", "--publish-to-issue-branch"],
        )
        == 0
    )
    branch = "kc/example/repo/issue-42"
    before_sha = _remote_ref_sha(remote_path, branch)
    # 未发布的本地正文不能被当成远端当前版本。
    local_text = prd_path.read_text(encoding="utf-8") + "\nLocal unpublished edit.\n"
    prd_path.write_text(local_text, encoding="utf-8")
    with pytest.raises(RuntimeError, match="remains dequeued"):
        update_issue_dependencies(
            IssueDependencyUpdate(_context(repo_path), 42, DependencyDeclaration((198,), "stack")),
            client,
            SubprocessRunner(),
        )
    assert _remote_ref_sha(remote_path, branch) == before_sha
    assert "agent/ready" not in client.get_issue(42).labels
    assert "agent/waiting" not in client.get_issue(42).labels
    assert prd_path.read_text(encoding="utf-8") == local_text


@pytest.mark.parametrize("upstream", [(199,), (198, 197), (-1,)])
def test_invalid_dependency_selection_does_not_write(tmp_path, upstream) -> None:
    """自依赖、多上游 stack 和非法编号必须在写入前拒绝。"""
    client = _StatefulGitHubClient()
    with pytest.raises(ValueError):
        update_issue_dependencies(
            IssueDependencyUpdate(
                _context(tmp_path), 199, DependencyDeclaration(upstream, "stack")
            ),
            client,
            SubprocessRunner(),
        )
    assert not any(call["method"].startswith("edit_") for call in client.calls)


def test_dependency_edit_ignores_fenced_examples() -> None:
    """仅编辑真实声明，围栏内的教学示例保持逐字不变。"""
    from backend.core.shared.models.agent_runner import DeliveryDependencyDeclaration
    from backend.core.use_cases.delivery_dependency_edit import replace_delivery_fields

    example = "```md\n## Delivery Dependencies\n- Sequence: via-main\n```\n"
    source = (
        example
        + "\n## Delivery Dependencies\n- Depends on tasks/issues: #198\n- Gate type: hard\n- Sequence: via-main\n- Notes: retained\n"
    )
    updated = replace_delivery_fields(
        source,
        DeliveryDependencyDeclaration(depends_on_issues=(198,), gate_type="hard", sequence="stack"),
    )
    assert updated.startswith(example)
    assert parse_delivery_dependencies(updated).sequence == "stack"
    assert "Notes: retained" in updated


def test_queued_prd_issue_preserves_ready_and_queue_ready_when_waiting(
    tmp_path, monkeypatch
) -> None:
    """已入队的 PRD Issue 修改未满足依赖时保留 agent/ready 与 queue_ready=true。"""
    from backend.core.use_cases.issue_prd_publication import parse_prd_publication_metadata

    repo_path = tmp_path / "repo"
    _create_git_remote(repo_path, tmp_path / "remote.git")
    prd_path = repo_path / "tasks/pending/queued.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text("# PRD: queued\n", encoding="utf-8")
    client = _StatefulGitHubClient()
    assert (
        _run_issue_cli(
            repo_path,
            client,
            monkeypatch,
            ["tasks/pending/queued.md", "--publish-to-issue-branch"],
        )
        == 0
    )
    assert "agent/ready" in client.get_issue(42).labels
    result = update_issue_dependencies(
        IssueDependencyUpdate(_context(repo_path), 42, DependencyDeclaration((198,), "stack")),
        client,
        SubprocessRunner(),
    )
    updated = client.get_issue(42)
    assert result["status_label"] == "agent/waiting"
    assert "agent/ready" in updated.labels
    assert "agent/waiting" in updated.labels
    metadata = parse_prd_publication_metadata(updated.body)
    assert metadata is not None
    assert metadata.queue_ready is True


@pytest.mark.parametrize("upstream_closed", [False, True])
def test_unqueued_prd_issue_stays_unqueued_across_dependency_updates(
    tmp_path, monkeypatch, upstream_closed
) -> None:
    """未入队（--no-ready）的 PRD Issue 修改依赖后不意外入队。"""
    from backend.core.use_cases.issue_prd_publication import parse_prd_publication_metadata

    repo_path = tmp_path / "repo"
    _create_git_remote(repo_path, tmp_path / "remote.git")
    prd_path = repo_path / "tasks/pending/unqueued.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text("# PRD: unqueued\n", encoding="utf-8")
    client = _StatefulGitHubClient()
    assert (
        _run_issue_cli(
            repo_path,
            client,
            monkeypatch,
            ["tasks/pending/unqueued.md", "--no-ready", "--publish-to-issue-branch"],
        )
        == 0
    )
    if upstream_closed:
        client._issue_states[198] = "CLOSED"
    result = update_issue_dependencies(
        IssueDependencyUpdate(_context(repo_path), 42, DependencyDeclaration((198,), "via-main")),
        client,
        SubprocessRunner(),
    )
    updated = client.get_issue(42)
    assert "agent/ready" not in updated.labels
    if upstream_closed:
        assert result["status_label"] is None
        assert "agent/waiting" not in updated.labels
    else:
        assert result["status_label"] == "agent/waiting"
        assert "agent/waiting" in updated.labels
    metadata = parse_prd_publication_metadata(updated.body)
    assert metadata is not None
    assert metadata.queue_ready is False


@pytest.mark.parametrize("upstream", ["17 condition=accepted", "invalid"])
@pytest.mark.parametrize("location", ["issue", "marker", "inline", "list"])
def test_local_edit_preserves_remote_gate_before_dequeue(tmp_path, upstream, location) -> None:
    """本仓编号不能覆盖跨仓验收或无法识别的上游。"""
    client = _StatefulGitHubClient()
    url = f"https://github.com/acme/alpha/issues/{upstream}"
    original = f"<!-- kc:depends-on {url} -->"
    in_prd = location != "issue"
    if location in ("inline", "list"):
        prefix = "#17, " if location == "inline" else "\n  - "
        original = f"## Delivery Dependencies\n- Depends on tasks/issues: {prefix}{url}\n"
    prd_path = tmp_path / "tasks/pending/feature.md"
    if in_prd:
        prd_path.parent.mkdir(parents=True)
        prd_path.write_text(original, encoding="utf-8")
    issue_body = "PRD path: `tasks/pending/feature.md`" if in_prd else original
    client._issue_get_bodies[199] = issue_body
    client._issue_labels[199] = ("agent/waiting",)
    with pytest.raises(ValueError, match="Cross-repository"):
        update_issue_dependencies(
            IssueDependencyUpdate(_context(tmp_path), 199, DependencyDeclaration((198,))),
            client,
            SubprocessRunner(),
        )
    assert client.get_issue(199).body == issue_body
    assert client.get_issue(199).labels == ("agent/waiting",)
    if in_prd:
        assert prd_path.read_text(encoding="utf-8") == original


def test_clear_deliveries_requires_explicit_consent_and_preserves_queue(tmp_path) -> None:
    """显式删除受限边，不能悄悄把未授权的任务送入队列。"""
    client = _StatefulGitHubClient()
    client._issue_get_bodies[199] = (
        "preserve\n<!-- kc:depends-on restricted:0123456789abcdef0123456789abcdef -->"
        "\n<!-- kc:depends-on delivery-v1 #0 -->"
    )
    client._issue_labels[199] = ("type/feature",)
    request = IssueDependencyUpdate(
        _context(tmp_path), 199, DependencyDeclaration(), clear_deliveries=True
    )
    result = update_issue_dependencies(request, client, SubprocessRunner())
    assert result["status_label"] is None
    assert client.get_issue(199).body.strip() == "preserve"
    assert "agent/ready" not in client.get_issue(199).labels
