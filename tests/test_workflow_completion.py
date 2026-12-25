"""工作流完成条件、真实证据和节点出口的核心回归。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubOperationOutcomeUnknownError,
)
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowNodeKind,
    WorkflowRunState,
)
from backend.core.use_cases.workflow_completion import (
    CompletionCheck,
    CompletionEvidence,
    evaluate_completion,
    validate_completion_checks,
)
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionService,
    WorkflowInvocationPlan,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_completion_capabilities import run_completion_check
from backend.engines.agent_runner.workflow_local_capabilities import (
    capture_command_baseline,
    run_local_command,
)
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from backend.infrastructure.process_runner import SubprocessRunner


class _LocalExecutor:
    def __init__(self, process_runner: SubprocessRunner) -> None:
        self._process_runner = process_runner

    def prepare(self, context) -> WorkflowInvocationPlan:
        return WorkflowInvocationPlan(
            execute=lambda: run_local_command(context, self._process_runner)
        )


class _CompletionExecutor:
    def __init__(self, process_runner: SubprocessRunner, issue_client: object = None) -> None:
        self._process_runner = process_runner
        self._issue_client = issue_client

    def prepare(self, context) -> WorkflowInvocationPlan:
        return WorkflowInvocationPlan(
            execute=lambda: run_completion_check(
                context,
                self._process_runner,
                self._issue_client,
            )
        )


class _IssueClient:
    def __init__(self, *, state: str = "OPEN", error: Exception | None = None) -> None:
        self._state = state
        self._error = error
        self.calls = 0

    def get_issue(self, issue_number: int) -> IssueSummary:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return IssueSummary(
            number=issue_number,
            title="受控巡检工单",
            url=f"https://example.test/sandbox/weekly/issues/{issue_number}",
            body="",
            labels=(),
            state=self._state,
        )


def _python_command(source: str) -> list[str]:
    return [sys.executable, "-c", source]


def _write_registry(repository_root: Path, checks: dict[str, object]) -> None:
    registry_path = repository_root / ".kedacode" / "completion-checks.json"
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    registry_path.write_text(
        json.dumps({"schema_version": 1, "checks": checks}),
        encoding="utf-8",
    )


def _run_completion_workflow(
    repository_root: Path,
    *,
    checks: list[dict[str, object]],
    producer_argv: list[str],
    expected_outputs: list[str] | None = None,
    issue_client: object = None,
) -> tuple[object, SqliteWorkflowRunStore]:
    process_runner = SubprocessRunner()
    capabilities = workflow_capability_catalog()
    run_store = SqliteWorkflowRunStore(repository_root / "workflow-runs.db")
    execution_service = WorkflowExecutionService(
        run_store,
        {
            "tool.command": capabilities["tool.command"],
            "tool.completion_check": capabilities["tool.completion_check"],
        },
        {
            "tool.command": _LocalExecutor(process_runner),
            "tool.completion_check": _CompletionExecutor(process_runner, issue_client),
        },
    )
    workflow_definition = WorkflowDefinition(
        id="completion-test",
        revision="test-revision",
        trigger="local",
        nodes=(
            WorkflowNode(
                id="produce",
                name="生产",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.command",
                parameters={
                    "argv": producer_argv,
                    "expected_outputs": expected_outputs or [],
                },
            ),
            WorkflowNode(
                id="check",
                name="完成检查",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.completion_check",
                inputs={"baseline_ref": {"node": "produce", "output": "baseline_ref"}},
                parameters={"checks": checks},
            ),
            WorkflowNode(
                id="accept",
                name="成功分支",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.command",
                parameters={"argv": _python_command("print('accepted')")},
            ),
        ),
        edges=(
            WorkflowEdge(source="produce", on_result="succeeded", target="check"),
            WorkflowEdge(source="check", on_result="success", target="accept"),
        ),
    )
    workflow_run = execution_service.start_run(
        repository_id="sandbox",
        workflow_definition=workflow_definition,
        trigger_inputs={},
    )
    completed_run = execution_service.process_run(workflow_run.run_id, repository_root)
    return completed_run, run_store


def _node_executions(run_store: SqliteWorkflowRunStore, run_id: str) -> dict[str, object]:
    return {execution.node_id: execution for execution in run_store.list_executions(run_id)}


def _init_git_repository(repository_root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repository_root, check=True)
    subprocess.run(
        ["git", "config", "user.email", "sandbox@example.test"], cwd=repository_root, check=True
    )
    subprocess.run(["git", "config", "user.name", "Sandbox"], cwd=repository_root, check=True)
    (repository_root / "tracked.txt").write_text("baseline", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt"], cwd=repository_root, check=True)
    subprocess.run(["git", "commit", "-qm", "baseline"], cwd=repository_root, check=True)


def test_condition_validation_and_priority_are_fail_closed() -> None:
    """空条件、重复标识和越界文件路径均在定义期拒绝。"""
    with pytest.raises(ValueError, match="1 到 32"):
        validate_completion_checks([])
    with pytest.raises(ValueError, match="必须唯一"):
        validate_completion_checks(
            [
                {"id": "same", "type": "git"},
                {"id": "same", "type": "git"},
            ]
        )
    with pytest.raises(ValueError, match="相对路径"):
        validate_completion_checks(
            [{"id": "escape", "type": "file", "path": "../secret", "rule": "exists"}]
        )

    checks = (
        CompletionCheck(id="ready", type="git"),
        CompletionCheck(id="permission", type="git"),
        CompletionCheck(id="missing", type="git"),
    )
    completion = evaluate_completion(
        checks,
        [
            CompletionEvidence(id="ready", status="complete", source="test", summary="通过"),
            CompletionEvidence(id="permission", status="blocked", source="test", summary="拒绝"),
            CompletionEvidence(id="missing", status="incomplete", source="test", summary="缺少"),
        ],
        baseline_ref={"head": "base"},
    )
    assert completion["verdict"] == "blocked"
    unknown_completion = evaluate_completion(
        checks,
        [CompletionEvidence(id="ready", status="complete", source="test", summary="通过")],
        baseline_ref={"head": "base"},
    )
    assert unknown_completion["verdict"] == "unknown"
    assert {gap["id"] for gap in unknown_completion["gaps"]} == {"permission", "missing"}


def test_definition_requires_explicit_upstream_baseline() -> None:
    """完成检查不能用字面量或检查时现场代替上游基线。"""
    definition = WorkflowDefinition(
        id="invalid-completion",
        revision="pending",
        trigger="local",
        nodes=(
            WorkflowNode(
                id="check",
                name="检查",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.completion_check",
                inputs={"baseline_ref": {"head": "forged"}},
                parameters={"checks": [{"id": "commit", "type": "git"}]},
            ),
        ),
    )
    with pytest.raises(WorkflowDefinitionError, match="显式引用上游基线"):
        validate_workflow_definition(definition, workflow_capability_catalog())


def test_file_rules_reject_stale_empty_and_symlink_but_accept_real_change(
    tmp_path: Path,
) -> None:
    """旧文件和空文件不通过，符号链接不会被跟随，真实非空变化才放行。"""
    scenarios = (
        (
            "stale",
            "from pathlib import Path; Path('report.md').write_text('old', encoding='utf-8')",
            "incomplete",
        ),
        (
            "empty",
            "from pathlib import Path; Path('report.md').write_text('', encoding='utf-8')",
            "incomplete",
        ),
        (
            "changed",
            "from pathlib import Path; Path('report.md').write_text('new', encoding='utf-8')",
            "complete",
        ),
    )
    for scenario_name, producer_source, expected_status in scenarios:
        repository_root = tmp_path / scenario_name
        repository_root.mkdir()
        (repository_root / "report.md").write_text("old", encoding="utf-8")
        completed_run, run_store = _run_completion_workflow(
            repository_root,
            checks=[
                {"id": "report", "type": "file", "path": "report.md", "rule": "changed_nonempty"}
            ],
            producer_argv=_python_command(producer_source),
            expected_outputs=["report.md"],
        )
        executions = _node_executions(run_store, completed_run.run_id)
        completion = executions["check"].outputs["completion"]
        assert completion["checks"][0]["status"] == expected_status
        assert ("accept" in executions) is (expected_status == "complete")

    symlink_root = tmp_path / "symlink"
    symlink_root.mkdir()
    (symlink_root / "report.md").symlink_to(tmp_path / "stale" / "report.md")
    symlink_run, symlink_store = _run_completion_workflow(
        symlink_root,
        checks=[{"id": "report", "type": "file", "path": "report.md", "rule": "exists"}],
        producer_argv=_python_command("print('no write')"),
        expected_outputs=["report.md"],
    )
    symlink_completion = _node_executions(symlink_store, symlink_run.run_id)["check"].outputs[
        "completion"
    ]
    assert symlink_completion["verdict"] == "incomplete"
    assert "符号链接" in symlink_completion["checks"][0]["summary"]


def test_named_command_checks_weekly_sections_and_rejects_unapproved_id(tmp_path: Path) -> None:
    """批准命令核对周报章节，未批准 ID 不会执行且不会被误放行。"""
    repository_root = tmp_path / "weekly"
    repository_root.mkdir()
    (repository_root / "report.md").write_text("old", encoding="utf-8")
    _write_registry(
        repository_root,
        {
            "weekly-sections": {
                "argv": _python_command(
                    "from pathlib import Path; text=Path('report.md').read_text(encoding='utf-8'); "
                    "assert '## 本周进展' in text and '## 来源' in text"
                ),
                "read_only": True,
            }
        },
    )
    checks = [
        {"id": "report", "type": "file", "path": "report.md", "rule": "changed_nonempty"},
        {"id": "sections", "type": "command", "check_id": "weekly-sections"},
    ]
    missing_run, missing_store = _run_completion_workflow(
        repository_root,
        checks=checks,
        producer_argv=_python_command(
            "from pathlib import Path; Path('report.md').write_text('new line', encoding='utf-8')"
        ),
        expected_outputs=["report.md"],
    )
    missing_completion = _node_executions(missing_store, missing_run.run_id)["check"].outputs[
        "completion"
    ]
    assert missing_completion["verdict"] == "incomplete"
    assert [gap["id"] for gap in missing_completion["gaps"]] == ["sections"]
    assert "accept" not in _node_executions(missing_store, missing_run.run_id)

    complete_run, complete_store = _run_completion_workflow(
        repository_root,
        checks=checks,
        producer_argv=_python_command(
            "from pathlib import Path; Path('report.md').write_text("
            "'## 本周进展\\n内容\\n## 来源\\n提交', encoding='utf-8')"
        ),
        expected_outputs=["report.md"],
    )
    assert complete_run.state is WorkflowRunState.SUCCEEDED
    assert "accept" in _node_executions(complete_store, complete_run.run_id)

    unapproved_run, unapproved_store = _run_completion_workflow(
        repository_root,
        checks=[{"id": "unknown", "type": "command", "check_id": "not-approved"}],
        producer_argv=_python_command("print('no write')"),
    )
    assert unapproved_run.state is WorkflowRunState.NEEDS_RECONCILIATION
    unapproved_completion = _node_executions(unapproved_store, unapproved_run.run_id)[
        "check"
    ].outputs["completion"]
    assert unapproved_completion["verdict"] == "unknown"
    assert "未经仓库批准" in unapproved_completion["gaps"][0]["summary"]


def test_git_and_command_require_both_new_commit_and_passing_check(tmp_path: Path) -> None:
    """只有旧提交或命名命令失败都会列出缺口，二者同时满足才成功。"""
    checks = [
        {"id": "commit", "type": "git"},
        {"id": "tests", "type": "command", "check_id": "unit-check"},
    ]
    for scenario_name, commit_changes, command_source, expected_gap in (
        ("old-commit", False, "print('ok')", "commit"),
        ("failed-command", True, "raise SystemExit(9)", "tests"),
        ("complete", True, "print('ok')", None),
    ):
        repository_root = tmp_path / scenario_name
        repository_root.mkdir()
        _init_git_repository(repository_root)
        _write_registry(
            repository_root,
            {"unit-check": {"argv": _python_command(command_source), "read_only": True}},
        )
        producer_source = (
            "from pathlib import Path; Path('tracked.txt').write_text('new', encoding='utf-8')"
        )
        if commit_changes:
            producer_source += (
                "; import subprocess; subprocess.run(['git','add','tracked.txt'], check=True); "
            )
            producer_source += "subprocess.run(['git','commit','-qm','delivery'], check=True)"
        completed_run, run_store = _run_completion_workflow(
            repository_root,
            checks=checks,
            producer_argv=_python_command(producer_source),
        )
        completion = _node_executions(run_store, completed_run.run_id)["check"].outputs[
            "completion"
        ]
        gap_ids = [gap["id"] for gap in completion["gaps"]]
        assert gap_ids == ([expected_gap] if expected_gap else [])
        assert ("accept" in _node_executions(run_store, completed_run.run_id)) is (
            expected_gap is None
        )


def test_issue_only_check_passes_without_git_or_new_commit(tmp_path: Path) -> None:
    """纯工单巡检不读取 Git 前提，也不要求生产者制造提交。"""
    issue_client = _IssueClient(state="OPEN")
    completed_run, run_store = _run_completion_workflow(
        tmp_path,
        checks=[
            {
                "id": "issue",
                "type": "issue",
                "repository": "sandbox/weekly",
                "number": 17,
                "state": "open",
            }
        ],
        producer_argv=_python_command("print('read only')"),
        issue_client=issue_client,
    )
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    assert issue_client.calls == 1
    completion = _node_executions(run_store, completed_run.run_id)["check"].outputs["completion"]
    assert completion["baseline_ref"]["head"] is None


def test_permission_and_unknown_receipt_have_distinct_outputs_without_successor(
    tmp_path: Path,
) -> None:
    """权限拒绝转人工，回执未知待对账，二者都保留输出且不进入成功分支。"""
    scenarios = (
        (
            "permission",
            GitHubApiPermissionError("forbidden"),
            WorkflowRunState.FAILED,
            "needs_human",
            "blocked",
        ),
        (
            "unknown",
            GitHubOperationOutcomeUnknownError("receipt lost", is_write=True),
            WorkflowRunState.NEEDS_RECONCILIATION,
            None,
            "unknown",
        ),
    )
    for scenario_name, error, expected_run_state, expected_result, expected_verdict in scenarios:
        repository_root = tmp_path / scenario_name
        repository_root.mkdir()
        issue_client = _IssueClient(error=error)
        completed_run, run_store = _run_completion_workflow(
            repository_root,
            checks=[
                {
                    "id": "issue",
                    "type": "issue",
                    "repository": "sandbox/weekly",
                    "number": 17,
                    "state": "open",
                }
            ],
            producer_argv=_python_command("print('read only')"),
            issue_client=issue_client,
        )
        executions = _node_executions(run_store, completed_run.run_id)
        check_execution = executions["check"]
        assert completed_run.state is expected_run_state
        assert check_execution.result == expected_result
        assert check_execution.outputs["completion"]["verdict"] == expected_verdict
        assert "accept" not in executions
        assert issue_client.calls == 1


def test_outside_artifact_has_no_fake_repository_baseline(tmp_path: Path) -> None:
    """仓库外产物不能借用同名仓库内文件伪造变化基线。"""
    repository_root = tmp_path / "repo"
    repository_root.mkdir()
    (repository_root / "report.md").write_text("inside", encoding="utf-8")
    outside_path = tmp_path / "outside.md"
    outside_path.write_text("outside", encoding="utf-8")
    context = SimpleNamespace(
        execution=SimpleNamespace(execution_id="producer-1"),
        node=SimpleNamespace(id="write"),
        repository_root=repository_root,
    )
    baseline = capture_command_baseline(
        context,
        SubprocessRunner(),
        [("report.md", outside_path)],
    )
    assert baseline["files"]["report.md"]["digest"] is None
    assert baseline["files"]["report.md"]["error"] == "产物路径在仓库之外"


def test_symlinked_command_registry_is_not_executed(tmp_path: Path) -> None:
    """批准命令注册表经符号链接指向仓库外时保持未知且不运行命令。"""
    repository_root = tmp_path / "repo"
    repository_root.mkdir()
    outside_config = tmp_path / "outside-config"
    outside_config.mkdir()
    marker_path = tmp_path / "command-executed"
    _write_registry(
        outside_config,
        {
            "unsafe": {
                "argv": _python_command(
                    "from pathlib import Path; "
                    f"Path({str(marker_path)!r}).write_text('executed', encoding='utf-8')"
                ),
                "read_only": True,
            }
        },
    )
    (repository_root / ".kedacode").symlink_to(outside_config, target_is_directory=True)
    completed_run, run_store = _run_completion_workflow(
        repository_root,
        checks=[{"id": "unsafe", "type": "command", "check_id": "unsafe"}],
        producer_argv=_python_command("print('no write')"),
    )
    completion = _node_executions(run_store, completed_run.run_id)["check"].outputs["completion"]
    assert completed_run.state is WorkflowRunState.NEEDS_RECONCILIATION
    assert completion["verdict"] == "unknown"
    assert "符号链接" in completion["gaps"][0]["summary"]
    assert marker_path.exists() is False


def test_approved_command_preserves_literal_operation_id(tmp_path: Path) -> None:
    """固定命令和未声明回执查询的生产者都应保留操作标识字面量。"""
    literal_argv = [
        *_python_command("import sys; print(sys.argv[1])"),
        "{{operation_id}}",
    ]
    _write_registry(tmp_path, {"literal": {"argv": literal_argv, "read_only": True}})
    completed_run, run_store = _run_completion_workflow(
        tmp_path,
        checks=[{"id": "literal", "type": "command", "check_id": "literal"}],
        producer_argv=literal_argv,
    )
    executions = _node_executions(run_store, completed_run.run_id)
    completion = executions["check"].outputs["completion"]
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    assert "{{operation_id}}" in completion["checks"][0]["summary"]
    assert executions["produce"].outputs["stdout_tail"].strip() == "{{operation_id}}"


def test_command_write_is_confined_to_isolated_copy(tmp_path: Path) -> None:
    """命名命令可在隔离副本写入，但不能在上游工作树留下副作用。"""
    repository_root = tmp_path / "repo"
    repository_root.mkdir()
    (repository_root / ".git").write_text("gitdir: ../metadata", encoding="utf-8")
    (repository_root / ".envrc").write_text("private", encoding="utf-8")
    (repository_root / ".kc-worktrees").mkdir()
    (repository_root / ".kc-worktrees/other").write_text("other", encoding="utf-8")
    (repository_root / "empty").mkdir()
    _write_registry(
        repository_root,
        {
            "write-marker": {
                "argv": _python_command(
                    "from pathlib import Path; "
                    "assert not any(Path(p).exists() for p in ('.git', '.envrc', '.kc-worktrees')); "
                    "assert Path('empty').is_dir(); "
                    "Path('written-by-check.txt').write_text("
                    "'side effect', encoding='utf-8'); "
                    "print('isolated_exists=' + str(Path('written-by-check.txt').exists()))"
                ),
                "read_only": True,
            }
        },
    )
    completed_run, run_store = _run_completion_workflow(
        repository_root,
        checks=[{"id": "command", "type": "command", "check_id": "write-marker"}],
        producer_argv=_python_command("print('producer')"),
    )
    completion = _node_executions(run_store, completed_run.run_id)["check"].outputs["completion"]
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    assert completion["verdict"] == "complete"
    assert "isolated_exists=True" in completion["checks"][0]["summary"]
    assert (repository_root / "written-by-check.txt").exists() is False


def test_dot_slash_file_path_uses_same_baseline_key(tmp_path: Path) -> None:
    """合法的 ./ 相对路径与生产者不带前缀的声明使用同一摘要。"""
    (tmp_path / "report.md").write_text("old", encoding="utf-8")
    completed_run, run_store = _run_completion_workflow(
        tmp_path,
        checks=[
            {
                "id": "report",
                "type": "file",
                "path": "./report.md",
                "rule": "changed_nonempty",
            }
        ],
        producer_argv=_python_command(
            "from pathlib import Path; Path('report.md').write_text('new', encoding='utf-8')"
        ),
        expected_outputs=["report.md"],
    )
    assert completed_run.state is WorkflowRunState.SUCCEEDED


def test_missing_command_executable_is_itemized_unknown(tmp_path: Path) -> None:
    """批准命令无法启动时保留逐项 unknown，不退化成通用失败。"""
    _write_registry(
        tmp_path,
        {
            "missing": {
                "argv": ["issue701-no-such-executable"],
                "read_only": True,
            }
        },
    )
    completed_run, run_store = _run_completion_workflow(
        tmp_path,
        checks=[{"id": "command", "type": "command", "check_id": "missing"}],
        producer_argv=_python_command("print('producer')"),
    )
    check_execution = _node_executions(run_store, completed_run.run_id)["check"]
    completion = check_execution.outputs["completion"]
    assert completed_run.state is WorkflowRunState.NEEDS_RECONCILIATION
    assert completion["verdict"] == "unknown"
    assert completion["checks"][0]["status"] == "unknown"
    assert "无法启动" in completion["checks"][0]["summary"]


def test_exists_and_nonempty_do_not_require_digest_baseline(tmp_path: Path) -> None:
    """存在性和非空规则无需 expected_outputs 摘要即可通过。"""
    (tmp_path / "already.md").write_text("present", encoding="utf-8")
    completed_run, run_store = _run_completion_workflow(
        tmp_path,
        checks=[
            {"id": "present", "type": "file", "path": "already.md", "rule": "exists"},
            {"id": "content", "type": "file", "path": "already.md", "rule": "nonempty"},
        ],
        producer_argv=_python_command("print('no changes')"),
    )
    completion = _node_executions(run_store, completed_run.run_id)["check"].outputs["completion"]
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    assert completion["verdict"] == "complete"
