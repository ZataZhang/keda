"""工作流定义、严格运行快照与持久等待的核心行为。"""

from __future__ import annotations

from pathlib import Path
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.core.shared.interfaces.agent_runner import GitHubApiUnavailableError
from backend.core.shared.models.workflow import (
    WorkflowCapability,
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowNodeKind,
    WorkflowRunState,
    WorkflowRun,
)
from backend.core.use_cases.workflow_definitions import (
    AddWorkflowNodeRequest,
    ApplyWorkflowRequest,
    CreateWorkflowRequest,
    WorkflowDefinitionError,
    WorkflowDefinitionService,
    WorkflowRevisionConflict,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowExecutionService,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
    _effective_deadline,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_capability_executors import (
    WorkflowCapabilityAdapter,
    _agent_result,
)
from backend.engines.agent_runner.workflow_content_output import (
    _validate_prd_artifact_path,
)
from backend.infrastructure.config.workflow_definitions import JsonWorkflowDefinitionRepository
from backend.infrastructure.persistence import console_store_workflows
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore


def test_lifecycle_node_uses_its_explicit_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    """生命周期角色实例的显式预设决定实际调用配置。"""
    from backend.core.shared.models.agent_model_preset import ModelSelection
    from backend.engines.agent_runner import workflow_capability_executors

    monkeypatch.setattr(
        workflow_capability_executors,
        "resolve_model_selection",
        lambda name, config: ModelSelection("custom", "model-one", "high", name),
    )
    node = WorkflowNode(
        id="review",
        name="审核",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "review", "preset": "strict"},
    )
    adapter = WorkflowCapabilityAdapter("agent.lifecycle", SimpleNamespace(issue=None))
    effective = adapter._effective_agent_config(
        SimpleNamespace(node=node), SimpleNamespace(agents={"custom": object()})
    )
    assert effective["agent"] == "custom"
    assert effective["model"] == "model-one"
    assert effective["source"] == "preset:strict"


def test_resumed_implementation_uses_frozen_one_shot_preset() -> None:
    """新阶段读取已变更的预设后仍使用运行保存的实际模型和推理档。"""
    from backend.core.shared.models.agent_model_preset import AgentModelPreset
    from backend.core.shared.models.agent_runner_config import AppConfig

    config = AppConfig(
        lifecycle_config_loader=lambda: AppConfig(
            agent_presets={"review": AgentModelPreset("codex", "changed-model")}
        )
    )
    node = WorkflowNode(
        id="implement",
        name="实现",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "implementation"},
    )
    adapter = WorkflowCapabilityAdapter(
        "agent.lifecycle", SimpleNamespace(issue=None, config=config)
    )
    context = SimpleNamespace(
        run=SimpleNamespace(
            explicit_invocation_overrides={
                "preset": "review",
                "resolved_preset": {
                    "agent": "codex",
                    "model": "frozen-model",
                    "reasoning_effort": "high",
                },
            },
        ),
        node=node,
        inputs={},
        execution=SimpleNamespace(execution_id="implementation-attempt"),
        attempt_index=2,
    )
    plan = adapter.prepare(context)
    assert plan.effective_agent_config is not None
    assert plan.effective_agent_config["agent"] == "codex"
    assert plan.effective_agent_config["model"] == "frozen-model"
    assert plan.effective_agent_config["reasoning_effort"] == "high"


def test_daemon_dispatches_pending_successor_but_not_interrupted_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """后台接续已提交的后继待办，保留结果未知的在途调用。"""
    from backend.core.shared.models.workflow import WorkflowNodeState
    from backend.core.use_cases import agent_runner_factory, run_agent_repositories_once

    active_run = SimpleNamespace(run_id="run-1", issue_number=1, state=WorkflowRunState.RUNNING)
    execution = SimpleNamespace(state=WorkflowNodeState.PENDING)
    store = SimpleNamespace(
        list_active_runs=lambda repo_id: [active_run],
        list_executions=lambda run_id: [execution],
    )
    dispatched: list[str] = []
    service = SimpleNamespace(
        process_run=lambda run_id, repository_root, max_nodes: dispatched.append(run_id)
    )
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(
        agent_runner_factory, "create_workflow_execution_service", lambda runtime: service
    )
    monkeypatch.setattr(agent_runner_factory, "WorkflowRuntimeContext", lambda **kwargs: kwargs)
    repository = SimpleNamespace(repo_id="repo", repo_path=tmp_path, config=object())
    issue = SimpleNamespace(labels=("human/taken-over",))
    github = SimpleNamespace(get_issue=lambda issue_number: issue)

    protected = run_agent_repositories_once.process_resumable_workflows(
        context=repository, github_client=github, process_runner=object(), content_generator=None
    )
    assert protected == frozenset({1})
    assert dispatched == []
    issue.labels = ()
    run_agent_repositories_once.process_resumable_workflows(
        context=repository, github_client=github, process_runner=object(), content_generator=None
    )
    assert dispatched == ["run-1"]
    execution.state = WorkflowNodeState.RUNNING
    run_agent_repositories_once.process_resumable_workflows(
        context=repository, github_client=github, process_runner=object(), content_generator=None
    )
    assert dispatched == ["run-1"]


def test_builtin_templates_allow_added_business_role_and_detect_revision_conflict(
    tmp_path: Path,
) -> None:
    """自定义业务节点复用 Agent 能力，并通过 revision CAS 防止覆盖。"""
    service = WorkflowDefinitionService(
        JsonWorkflowDefinitionRepository(), workflow_capability_catalog()
    )
    definition = service.create(CreateWorkflowRequest(tmp_path, "secure-delivery", "delivery"))
    security_review_node = WorkflowNode(
        id="security-review",
        name="安全评审",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        inputs={"issue_number": {"source": "trigger"}, "prompt": "审查本轮实现"},
        parameters={"role": "security_review", "instructions": "检查输入输出与权限边界"},
    )

    updated_definition = service.add_node(
        AddWorkflowNodeRequest(
            tmp_path,
            definition.id,
            security_review_node,
            definition.revision,
        )
    )

    assert any(node.id == security_review_node.id for node in updated_definition.nodes)
    with pytest.raises(WorkflowRevisionConflict):
        service.add_node(
            AddWorkflowNodeRequest(
                tmp_path,
                definition.id,
                security_review_node.model_copy(update={"id": "second-security-review"}),
                definition.revision,
            )
        )


def test_workflow_validation_rejects_unbounded_cycle_and_missing_input() -> None:
    """无界环和能力必填输入缺失时不能通过校验。"""
    capability = WorkflowCapability(
        id="tool.echo",
        version="1",
        name="Echo",
        kind=WorkflowNodeKind.TOOL,
        description="用于测试的无副作用能力。",
        inputs={"value": "required:文本值"},
        outputs={"done": "操作成功"},
        recovery="idempotent_read",
    )
    definition = WorkflowDefinition(
        id="loop-check",
        revision="pending",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="first",
                name="第一步",
                kind=WorkflowNodeKind.TOOL,
                capability=capability.id,
                inputs={},
            ),
            WorkflowNode(
                id="second",
                name="第二步",
                kind=WorkflowNodeKind.TOOL,
                capability=capability.id,
                inputs={"value": {"source": "trigger"}},
            ),
        ),
    )

    with pytest.raises(WorkflowDefinitionError, match="缺少必填输入"):
        validate_workflow_definition(definition, {capability.id: capability})
    definition_payload = definition.model_dump(mode="json")
    bounded_cycle_definition = WorkflowDefinition.model_validate(
        definition_payload
        | {
            "nodes": [
                definition.nodes[0].model_dump(mode="json") | {"inputs": {"value": "seed"}},
                definition.nodes[1].model_dump(mode="json"),
                {
                    "id": "entry",
                    "name": "入口",
                    "kind": "tool",
                    "capability": capability.id,
                    "inputs": {"value": "seed"},
                },
            ],
            "edges": [
                {"source": "entry", "on_result": "done", "target": "first"},
                {"source": "first", "on_result": "done", "target": "second"},
                {"source": "second", "on_result": "done", "target": "first"},
            ],
        }
    )
    with pytest.raises(WorkflowDefinitionError, match="必须声明正数 max_activations"):
        validate_workflow_definition(bounded_cycle_definition, {capability.id: capability})


def test_tool_command_runs_argv_and_reports_artifact(tmp_path: Path) -> None:
    """通用命令通过进程端口执行参数数组并确认产物。"""
    import sys

    from backend.infrastructure.process_runner import SubprocessRunner

    output_path = tmp_path / "artifact.txt"
    command_script = (
        "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('ok', encoding='utf-8')"
    )
    node = WorkflowNode(
        id="render",
        name="渲染文件",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={
            "argv": [sys.executable, "-c", command_script, str(output_path)],
            "expected_outputs": ["artifact.txt"],
        },
    )
    context = SimpleNamespace(
        node=node,
        inputs={},
        repository_root=tmp_path,
    )

    from backend.engines.agent_runner.workflow_local_capabilities import run_local_command

    outcome = run_local_command(context, SubprocessRunner())

    assert outcome.result == "succeeded"
    assert output_path.read_text(encoding="utf-8") == "ok"
    assert outcome.outputs["artifacts"] == [str(output_path)]


def test_tool_command_failure_preserves_exit_code_and_stderr(tmp_path: Path) -> None:
    """非零命令结果走 failed 分支并保留 stderr。"""
    import sys

    from backend.engines.agent_runner.workflow_local_capabilities import run_local_command
    from backend.infrastructure.process_runner import SubprocessRunner

    node = WorkflowNode(
        id="failing-command",
        name="失败命令",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={
            "argv": [
                sys.executable,
                "-c",
                "import sys; print('command failed', file=sys.stderr); sys.exit(17)",
            ]
        },
    )
    outcome = run_local_command(
        SimpleNamespace(node=node, inputs={}, repository_root=tmp_path),
        SubprocessRunner(),
    )
    assert outcome.result == "failed"
    assert outcome.outputs["exit_code"] == 17
    assert "command failed" in outcome.outputs["stderr_tail"]


def test_tool_command_uses_explicit_environment_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """通用命令仅透传基础环境与显式列出的额外变量。"""
    import sys

    from backend.engines.agent_runner.workflow_local_capabilities import run_local_command
    from backend.infrastructure.process_runner import SubprocessRunner

    monkeypatch.setenv("WORKFLOW_COMMAND_ALLOWED", "visible")
    monkeypatch.setenv("WORKFLOW_COMMAND_SECRET", "hidden")
    monkeypatch.setenv("E2E_API_KEY", "hidden-e2e")
    monkeypatch.setenv("PLAYWRIGHT_PASSWORD", "hidden-playwright")
    monkeypatch.setenv("PUPPETEER_TOKEN", "explicitly-allowed")
    node = WorkflowNode(
        id="check-environment",
        name="检查命令环境",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={
            "argv": [
                sys.executable,
                "-c",
                "import os; print(os.getenv('WORKFLOW_COMMAND_ALLOWED')); "
                "print(os.getenv('WORKFLOW_COMMAND_SECRET')); "
                "print(os.getenv('E2E_API_KEY')); print(os.getenv('PLAYWRIGHT_PASSWORD')); "
                "print(os.getenv('PUPPETEER_TOKEN'))",
            ],
            "env_allowlist": ["WORKFLOW_COMMAND_ALLOWED", "PUPPETEER_TOKEN"],
        },
    )
    outcome = run_local_command(
        SimpleNamespace(node=node, inputs={}, repository_root=tmp_path),
        SubprocessRunner(),
    )
    assert outcome.outputs["stdout_tail"].splitlines() == [
        "visible",
        "None",
        "None",
        "None",
        "explicitly-allowed",
    ]


def test_tool_command_timeout_is_recorded_as_failure(tmp_path: Path) -> None:
    """本地命令超时返回 failed 并记录 timeout 标记。"""
    import sys

    from backend.engines.agent_runner.workflow_local_capabilities import run_local_command
    from backend.infrastructure.process_runner import SubprocessRunner

    node = WorkflowNode(
        id="timed-command",
        name="超时命令",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={
            "argv": [sys.executable, "-c", "import time; time.sleep(10)"],
            "timeout_seconds": 1,
        },
    )
    outcome = run_local_command(
        SimpleNamespace(node=node, inputs={}, repository_root=tmp_path),
        SubprocessRunner(),
    )
    assert outcome.result == "failed"
    assert outcome.outputs["timed_out"] is True
    assert "命令超时" in outcome.outputs["stderr_tail"]


def test_human_review_response_resumes_standalone_workflow(tmp_path: Path) -> None:
    """无 Issue 运行接收人工通过响应并推进后继节点。"""
    from datetime import datetime, timedelta, timezone

    waiting_capability = workflow_capability_catalog()["wait.human_review"]
    completed_capability = WorkflowCapability(
        id="test.complete",
        version="1",
        name="测试完成",
        kind=WorkflowNodeKind.TOOL,
        description="结束测试流程。",
        outputs={"completed": "完成"},
        recovery="idempotent",
    )
    definition = WorkflowDefinition(
        id="standalone-review",
        revision="pending",
        trigger="local",
        nodes=(
            WorkflowNode(
                id="start",
                name="开始",
                kind=WorkflowNodeKind.TOOL,
                capability=completed_capability.id,
            ),
            WorkflowNode(
                id="review",
                name="人工检查",
                kind=WorkflowNodeKind.WAIT,
                capability=waiting_capability.id,
                max_activations=2,
            ),
            WorkflowNode(
                id="finish",
                name="结束",
                kind=WorkflowNodeKind.TOOL,
                capability=completed_capability.id,
            ),
        ),
        edges=(
            WorkflowEdge(source="start", on_result="completed", target="review"),
            WorkflowEdge(source="review", on_result="approved", target="finish"),
            WorkflowEdge(source="review", on_result="rework", target="review"),
        ),
    )

    class _HumanWaitExecutor:
        def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            wait_until = datetime.now(timezone.utc) + timedelta(days=5)
            return WorkflowInvocationPlan(
                execute=lambda: WorkflowExecutionOutcome(
                    result="waiting",
                    outputs={"prompt": "检查文件"},
                    state="waiting",
                    checkpoint={"kind": "human_review"},
                    resume_after=wait_until.isoformat(),
                    deadline=wait_until.isoformat(),
                )
            )

    class _CompletedExecutor:
        def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            return WorkflowInvocationPlan(
                execute=lambda: WorkflowExecutionOutcome(result="completed", outputs={"done": True})
            )

    run_store = SqliteWorkflowRunStore(tmp_path / "standalone-review.db")
    execution_service = WorkflowExecutionService(
        run_store,
        {
            waiting_capability.id: waiting_capability,
            completed_capability.id: completed_capability,
        },
        {
            waiting_capability.id: _HumanWaitExecutor(),
            completed_capability.id: _CompletedExecutor(),
        },
    )
    workflow_run = execution_service.start_run(
        repository_id="repo-local",
        workflow_definition=definition,
        trigger_inputs={"topic": "测试"},
    )
    waiting_run = execution_service.process_run(workflow_run.run_id, tmp_path)
    assert waiting_run.state is WorkflowRunState.WAITING
    rework_run = execution_service.submit_human_review(
        workflow_run.run_id,
        tmp_path,
        decision="rework",
        feedback="字幕太快",
    )
    assert rework_run.state is WorkflowRunState.WAITING
    review_executions = [
        execution
        for execution in run_store.list_executions(workflow_run.run_id)
        if execution.node_id == "review"
    ]
    assert review_executions[0].outputs["feedback"] == "字幕太快"
    completed_run = execution_service.submit_human_review(
        workflow_run.run_id,
        tmp_path,
        decision="approved",
    )
    assert completed_run.issue_number is None
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    review_executions = [
        execution
        for execution in run_store.list_executions(workflow_run.run_id)
        if execution.node_id == "review"
    ]
    completed_review_execution = max(
        review_executions,
        key=lambda execution: execution.activation_index,
    )
    assert completed_review_execution.outputs["decision"] == "approved"


def test_old_workflow_run_table_migrates_without_losing_issue_history(tmp_path: Path) -> None:
    """旧表可空化后保留带 Issue 的运行记录。"""
    database_path = tmp_path / "legacy-workflows.db"
    workflow_definition = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    legacy_run = WorkflowRun(
        run_id="legacy-run",
        repository_id="repo-1",
        issue_number=555,
        workflow_id=workflow_definition.id,
        revision=workflow_definition.revision,
        definition_digest="legacy-digest",
        frozen_definition=workflow_definition,
        state=WorkflowRunState.PENDING,
        created_at="2026-12-09T00:00:00+00:00",
        updated_at="2026-12-09T00:00:00+00:00",
    )
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE workflow_runs (run_id TEXT PRIMARY KEY, repository_id TEXT NOT NULL, "
            "issue_number INTEGER NOT NULL, workflow_id TEXT NOT NULL, revision TEXT NOT NULL, "
            "definition_digest TEXT NOT NULL, frozen_definition_json TEXT NOT NULL, "
            "trigger_inputs_json TEXT NOT NULL, invocation_overrides_json TEXT NOT NULL, "
            "state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "current_commit TEXT)"
        )
        connection.execute(
            "CREATE TABLE workflow_node_executions (execution_id TEXT PRIMARY KEY, "
            "run_id TEXT NOT NULL REFERENCES workflow_runs(run_id) ON DELETE CASCADE, "
            "node_id TEXT NOT NULL, activation_index INTEGER NOT NULL, state TEXT NOT NULL, "
            "input_fingerprint TEXT NOT NULL, inputs_json TEXT NOT NULL, outputs_json TEXT NOT NULL, "
            "result TEXT, checkpoint_json TEXT, resume_after TEXT, deadline TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE workflow_node_attempts (attempt_id TEXT PRIMARY KEY, "
            "execution_id TEXT NOT NULL REFERENCES workflow_node_executions(execution_id) "
            "ON DELETE CASCADE, attempt_index INTEGER NOT NULL, state TEXT NOT NULL, "
            "effective_agent_config_json TEXT, invocation_id TEXT, error_summary TEXT, "
            "started_at TEXT NOT NULL, finished_at TEXT)"
        )
        connection.execute(
            "INSERT INTO workflow_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                legacy_run.run_id,
                legacy_run.repository_id,
                legacy_run.issue_number,
                legacy_run.workflow_id,
                legacy_run.revision,
                legacy_run.definition_digest,
                json.dumps(workflow_definition.model_dump(mode="json")),
                "{}",
                "{}",
                legacy_run.state.value,
                legacy_run.created_at,
                legacy_run.updated_at,
                None,
            ),
        )
        connection.execute(
            "INSERT INTO workflow_node_executions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-execution",
                legacy_run.run_id,
                "claim",
                1,
                "pending",
                "fingerprint",
                "{}",
                "{}",
                None,
                None,
                None,
                None,
                legacy_run.created_at,
                legacy_run.updated_at,
            ),
        )
        connection.execute(
            "INSERT INTO workflow_node_attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy-attempt",
                "legacy-execution",
                1,
                "succeeded",
                '{"agent":"legacy"}',
                "legacy-invocation",
                None,
                legacy_run.created_at,
                legacy_run.updated_at,
            ),
        )
        legacy_rows = {
            table_name: connection.execute(f"SELECT * FROM {table_name}").fetchall()
            for table_name in (
                "workflow_runs",
                "workflow_node_executions",
                "workflow_node_attempts",
            )
        }

    migrated_store = SqliteWorkflowRunStore(database_path)

    migrated_run = migrated_store.get_run("legacy-run")
    with sqlite3.connect(database_path) as connection:
        issue_number_column = next(
            column
            for column in connection.execute("PRAGMA table_info(workflow_runs)")
            if column[1] == "issue_number"
        )
        migrated_rows = {
            table_name: connection.execute(f"SELECT * FROM {table_name}").fetchall()
            for table_name in legacy_rows
        }
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
    assert migrated_run is not None
    assert migrated_store.list_runs(limit=1, offset=0) == (migrated_run,)
    assert not migrated_store.list_runs(limit=1, offset=1)
    with pytest.raises(ValueError, match="offset"):
        migrated_store.list_runs(offset=-1)
    assert migrated_run.issue_number == 555
    assert issue_number_column[3] == 0
    assert migrated_run.frozen_definition == workflow_definition
    assert migrated_rows == legacy_rows
    assert foreign_key_errors == []
    # Reopening the store must leave the migrated history untouched.
    assert SqliteWorkflowRunStore(database_path).get_run("legacy-run") == migrated_run
    print("RV3_MIGRATION: delivery run + execution + attempt rows identical; foreign keys valid")


@pytest.mark.parametrize(
    "source", ["manual", "builtin_default", "repository_default", "issue_label", "unknown"]
)
def test_workflow_selection_source_survives_sqlite_reload(tmp_path: Path, source: str) -> None:
    """从真实启动路径写入，重开 SQLite 后不依赖调用者重复注入来源。"""
    db_path = tmp_path / "selection-source.db"
    service = WorkflowExecutionService(
        SqliteWorkflowRunStore(db_path), workflow_capability_catalog(), {}
    )
    overrides = {"agent": "test"}
    run = service.start_run(
        repository_id="repo-1",
        issue_number=42,
        workflow_definition=JsonWorkflowDefinitionRepository().get_builtin_template("delivery"),
        trigger_inputs={},
        selection_source=source,
        explicit_invocation_overrides=overrides,
    )
    reloaded = SqliteWorkflowRunStore(db_path).get_run(run.run_id)
    assert reloaded is not None
    assert reloaded.selection_source == source
    assert reloaded.explicit_invocation_overrides["agent"] == "test"
    assert overrides == {"agent": "test"}


@pytest.mark.parametrize(
    "case",
    [
        ("issue", '{"issue":"# Issue"}\nKC_RESULT: issue', "issue", "issue"),
        ("issue_body", '{"issue_body":"Body"}\nKC_RESULT: issue', "issue", "issue_body"),
        ("draft_pr", '{"draft_pr":"Draft"}\nKC_RESULT: issue', "issue", "draft_pr"),
        (
            "prd",
            '{"prd":"# PRD: demo","prd_path":"tasks/pending/demo.md"}\nKC_RESULT: prd',
            "prd",
            "prd",
        ),
        ("prd", '{"prd":"# PRD: demo","prd_path":"../bad.md"}\nKC_RESULT: prd', "failed", "prd"),
        ("issue", '{"issue":""}\nKC_RESULT: issue', "failed", "issue"),
        ("issue", "invalid JSON\nKC_RESULT: issue", "failed", None),
        ("issue", '{"issue":"valid"}\nKC_RESULT: prd', "failed", "issue"),
    ],
)
def test_standalone_content_agent_maps_and_exposes_structured_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, str, str, str | None],
) -> None:
    """独立内容节点使用与 Issue 运行相同的结构化结果规则。"""
    from backend.engines.agent_runner import workflow_local_capabilities

    from backend.core.shared.models.agent_runner_execution import TokenUsage

    target, response, result, output_key = case
    monkeypatch.setattr(
        workflow_local_capabilities,
        "run_agent_with_prompt",
        lambda *args, **kwargs: SimpleNamespace(
            stdout=response,
            stderr="",
            return_code=0,
            output_protocol="plain",
            token_usage=TokenUsage(input_tokens=10, output_tokens=2),
            reported_model="sample",
        ),
    )
    node = WorkflowNode(
        id="content",
        name="内容",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "content_generation", "content_target": target},
    )
    context = SimpleNamespace(
        node=node,
        inputs={},
        repository_root=tmp_path,
        run=SimpleNamespace(issue_number=None, trigger_inputs={}),
    )
    from backend.infrastructure.process_runner import SubprocessRunner

    outcome = workflow_local_capabilities.run_standalone_agent(
        context,
        {"role": "content_generation", "agent": "stub"},
        SimpleNamespace(),
        SubprocessRunner(),
    )
    assert outcome.result == result
    assert outcome.outputs["invocation_usage"]["totals"]["total_tokens"] == 12
    if output_key is not None:
        assert output_key in outcome.outputs


def test_apply_create_requires_new_id_and_valid_command(tmp_path: Path) -> None:
    """从零创建定义成功，重复创建和空命令在保存前拒绝。"""
    service = WorkflowDefinitionService(
        JsonWorkflowDefinitionRepository(), workflow_capability_catalog()
    )
    workflow_definition = WorkflowDefinition(
        id="local-command-flow",
        revision="pending",
        trigger="manual",
        nodes=(
            WorkflowNode(
                id="command",
                name="执行本地命令",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.command",
                parameters={"argv": ["python3", "-c", "print('ok')"]},
            ),
        ),
    )
    created_definition = service.apply(
        ApplyWorkflowRequest(
            tmp_path,
            workflow_definition,
            expected_revision=None,
            create_if_missing=True,
        )
    )
    assert created_definition.id == workflow_definition.id
    with pytest.raises(FileExistsError, match="已存在"):
        service.apply(
            ApplyWorkflowRequest(
                tmp_path,
                workflow_definition,
                expected_revision=None,
                create_if_missing=True,
            )
        )
    invalid_definition = workflow_definition.model_copy(
        update={
            "id": "invalid-command-flow",
            "nodes": (
                workflow_definition.nodes[0].model_copy(update={"parameters": {"argv": []}}),
            ),
        }
    )
    with pytest.raises(WorkflowDefinitionError, match="非空字符串数组"):
        service.apply(
            ApplyWorkflowRequest(
                tmp_path,
                invalid_definition,
                expected_revision=None,
                create_if_missing=True,
            )
        )


class _CheckpointExecutor:
    """模拟持久外部目标，验证同一激活从保存的 checkpoint 接续。"""

    def __init__(self) -> None:
        self.observed_checkpoints: list[dict[str, object] | None] = []

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        self.observed_checkpoints.append(context.execution.checkpoint)
        if context.execution.checkpoint is None:
            return WorkflowInvocationPlan(
                execute=lambda: WorkflowExecutionOutcome(
                    result="waiting",
                    outputs={"external_id": "job-123"},
                    state="waiting",
                    checkpoint={"external_id": "job-123", "cursor": "event-7"},
                    resume_after="2000-01-01T00:00:00+00:00",
                    deadline="2099-01-01T00:00:00+00:00",
                ),
                effective_agent_config={"agent": "test-agent", "model": "test-model"},
                invocation_id="invocation-1",
            )
        return WorkflowInvocationPlan(
            execute=lambda: WorkflowExecutionOutcome(
                result="completed",
                outputs={"external_id": "job-123", "state": "success"},
                current_commit="commit-123",
            ),
            effective_agent_config={"agent": "test-agent", "model": "test-model"},
            invocation_id="invocation-2",
        )


def test_waiting_checkpoint_survives_store_recreation_and_finishes(tmp_path: Path) -> None:
    """进程侧重新创建 store 后沿用同一外部目标和观察游标。"""
    capability = WorkflowCapability(
        id="monitor.external",
        version="1",
        name="外部监控",
        kind=WorkflowNodeKind.WAIT,
        description="查询外部检查。",
        inputs={"external_id": "required:外部任务身份"},
        outputs={"completed": "完成", "waiting": "仍在运行", "failed": "等待超时"},
        recovery="query_same_external_id",
    )
    definition = WorkflowDefinition(
        id="monitor-flow",
        revision="revision-1",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="monitor",
                name="检查外部任务",
                kind=WorkflowNodeKind.WAIT,
                capability=capability.id,
                inputs={"external_id": "job-123"},
                parameters={},
            ),
        ),
    )
    fake_executor = _CheckpointExecutor()
    first_store = SqliteWorkflowRunStore(tmp_path / "console.db")
    first_service = WorkflowExecutionService(
        first_store, {capability.id: capability}, {capability.id: fake_executor}
    )
    workflow_run = first_service.start_run(
        repository_id="repo-1",
        issue_number=123,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 123},
    )

    waiting_run = first_service.process_run(workflow_run.run_id, tmp_path, max_nodes=1)
    assert waiting_run.state is WorkflowRunState.WAITING

    second_store = SqliteWorkflowRunStore(tmp_path / "console.db")
    second_service = WorkflowExecutionService(
        second_store, {capability.id: capability}, {capability.id: fake_executor}
    )
    completed_run = second_service.process_run(workflow_run.run_id, tmp_path, max_nodes=1)

    executions = second_store.list_executions(workflow_run.run_id)
    attempts = second_store.list_attempts(workflow_run.run_id)
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    assert completed_run.current_commit == "commit-123"
    assert len(executions) == 1
    assert executions[0].execution_id
    assert fake_executor.observed_checkpoints == [
        None,
        {"external_id": "job-123", "cursor": "event-7"},
    ]
    assert [attempt.invocation_id for attempt in attempts] == ["invocation-1", "invocation-2"]
    assert all(attempt.effective_agent_config is not None for attempt in attempts)


def test_publish_tool_read_failure_waits_before_reusing_same_activation(tmp_path: Path) -> None:
    """显式许可的发布读取故障持久等待，未声明许可的工具不重放。"""
    capability = WorkflowCapability(
        id="runner.publish_pr",
        version="1",
        name="发布",
        kind=WorkflowNodeKind.TOOL,
        description="创建或复用 Draft PR。",
        outputs={"completed": "完成", "waiting": "等待", "failed": "失败"},
        recovery="reconcile_runner_external_operation_before_retry",
    )
    definition = WorkflowDefinition(
        id="publish-recovery",
        revision="revision-1",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="publish",
                name="发布 PR",
                kind=WorkflowNodeKind.TOOL,
                capability=capability.id,
                retry_budget=1,
                budget_seconds=60,
            ),
        ),
    )

    class _PublishExecutor:
        def __init__(self, *, allow_transient_reads: bool) -> None:
            self.calls = 0
            self.allow_transient_reads = allow_transient_reads

        def prepare(self, _context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            def execute() -> WorkflowExecutionOutcome:
                self.calls += 1
                if self.calls == 1:
                    raise GitHubApiUnavailableError("read timeout", is_write=False)
                return WorkflowExecutionOutcome(result="completed", outputs={})

            return WorkflowInvocationPlan(
                execute=execute,
                retry_transient_reads=self.allow_transient_reads,
            )

    safe_executor = _PublishExecutor(allow_transient_reads=True)
    database_path = tmp_path / "publish-recovery.db"
    first_store = SqliteWorkflowRunStore(database_path)
    first_service = WorkflowExecutionService(
        first_store, {capability.id: capability}, {capability.id: safe_executor}
    )
    workflow_run = first_service.start_run(
        repository_id="repo-1",
        issue_number=27,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 27},
    )
    waiting_run = first_service.process_run(workflow_run.run_id, tmp_path, max_nodes=1)
    first_execution = first_store.list_executions(workflow_run.run_id)[0]
    first_attempt = first_store.list_attempts(workflow_run.run_id)[0]
    assert waiting_run.state is WorkflowRunState.WAITING
    assert first_execution.state.value == "waiting"
    assert first_execution.checkpoint == {
        "kind": "transient_read_retry",
        "error_summary": "read timeout",
    }
    assert first_attempt.state == "failed"
    assert first_attempt.error_summary == "read timeout"

    second_store = SqliteWorkflowRunStore(database_path)
    second_service = WorkflowExecutionService(
        second_store, {capability.id: capability}, {capability.id: safe_executor}
    )
    assert (
        second_service.process_run(workflow_run.run_id, tmp_path).state is WorkflowRunState.WAITING
    )
    # 只推进领取节点时读取的时钟，仍由真实 SQLite 比较持久化的到期时间。
    with patch.object(
        console_store_workflows, "_utc_now", return_value=first_execution.resume_after
    ):
        completed_run = second_service.process_run(workflow_run.run_id, tmp_path)
    attempts = second_store.list_attempts(workflow_run.run_id)
    executions = second_store.list_executions(workflow_run.run_id)
    assert completed_run.state is WorkflowRunState.SUCCEEDED
    assert len(executions) == 1
    assert executions[0].execution_id == first_execution.execution_id
    assert executions[0].input_fingerprint == first_execution.input_fingerprint
    assert [attempt.state for attempt in attempts] == ["failed", "succeeded"]
    assert safe_executor.calls == 2

    unsafe_executor = _PublishExecutor(allow_transient_reads=False)
    unsafe_store = SqliteWorkflowRunStore(tmp_path / "unsafe-publish.db")
    unsafe_service = WorkflowExecutionService(
        unsafe_store, {capability.id: capability}, {capability.id: unsafe_executor}
    )
    unsafe_run = unsafe_service.start_run(
        repository_id="repo-1",
        issue_number=28,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 28},
    )
    assert unsafe_service.process_run(unsafe_run.run_id, tmp_path).state is WorkflowRunState.FAILED
    assert unsafe_executor.calls == 1
    assert len(unsafe_store.list_attempts(unsafe_run.run_id)) == 1


def test_declared_publish_reconciler_waits_for_unknown_write_without_replaying_others(
    tmp_path: Path,
) -> None:
    """仅声明发布账本核对的适配器可持久等待未知写入，未声明能力仍走核对态。"""
    capability = WorkflowCapability(
        id="runner.publish_pr",
        version="1",
        name="发布",
        kind=WorkflowNodeKind.TOOL,
        description="对账后创建或复用 Draft PR。",
        outputs={"completed": "完成", "waiting": "等待", "failed": "失败"},
        recovery="reconcile_runner_external_operation_before_retry",
    )
    definition = WorkflowDefinition(
        id="unknown-write-recovery",
        revision="revision-1",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="publish",
                name="发布 PR",
                kind=WorkflowNodeKind.TOOL,
                capability=capability.id,
                retry_budget=1,
                budget_seconds=60,
            ),
        ),
    )

    class _Reconciler:
        def __init__(self) -> None:
            self.calls = 0

        def prepare(self, _context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            def execute() -> WorkflowExecutionOutcome:
                self.calls += 1
                if self.calls == 1:
                    raise WorkflowOutcomeUnknownError(
                        "create response lost; reconcile operation key"
                    )
                return WorkflowExecutionOutcome(
                    result="completed", outputs={"pr_url": "https://example.test/pr/1"}
                )

            return WorkflowInvocationPlan(execute=execute, reconcile_unknown_writes=True)

    database_path = tmp_path / "unknown-write.db"
    first_store = SqliteWorkflowRunStore(database_path)
    reconciler = _Reconciler()
    first_service = WorkflowExecutionService(
        first_store, {capability.id: capability}, {capability.id: reconciler}
    )
    run = first_service.start_run(
        repository_id="repo-1",
        issue_number=27,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 27},
    )
    waiting = first_service.process_run(run.run_id, tmp_path, max_nodes=1)
    execution = first_store.list_executions(run.run_id)[0]
    assert waiting.state is WorkflowRunState.WAITING
    assert execution.state.value == "waiting"
    assert execution.checkpoint["kind"] == "reconcile_runner_external_operation"

    second_store = SqliteWorkflowRunStore(database_path)
    second_service = WorkflowExecutionService(
        second_store, {capability.id: capability}, {capability.id: reconciler}
    )
    assert second_service.process_run(run.run_id, tmp_path).state is WorkflowRunState.WAITING
    with patch.object(console_store_workflows, "_utc_now", return_value=execution.resume_after):
        completed = second_service.process_run(run.run_id, tmp_path)
    attempts = second_store.list_attempts(run.run_id)
    assert completed.state is WorkflowRunState.SUCCEEDED
    assert len(second_store.list_executions(run.run_id)) == 1
    assert [attempt.state for attempt in attempts] == ["failed", "succeeded"]
    assert reconciler.calls == 2

    class _UndeclaredReconciler(_Reconciler):
        def prepare(self, _context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            return WorkflowInvocationPlan(
                execute=lambda: _raise_unknown_outcome(),
                reconcile_unknown_writes=False,
            )

    undeclared = _UndeclaredReconciler()
    unsafe_store = SqliteWorkflowRunStore(tmp_path / "undeclared-unknown-write.db")
    unsafe_service = WorkflowExecutionService(
        unsafe_store, {capability.id: capability}, {capability.id: undeclared}
    )
    unsafe_run = unsafe_service.start_run(
        repository_id="repo-1",
        issue_number=28,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 28},
    )
    unsafe_result = unsafe_service.process_run(unsafe_run.run_id, tmp_path)
    assert unsafe_result.state is WorkflowRunState.NEEDS_RECONCILIATION
    assert len(unsafe_store.list_attempts(unsafe_run.run_id)) == 1


def test_waiting_budget_expiry_routes_to_failed_result(tmp_path: Path) -> None:
    """等待期限耗尽时走显式失败分支，不继续查询目标。"""
    capability = WorkflowCapability(
        id="monitor.expiring",
        version="1",
        name="有期限的监控",
        kind=WorkflowNodeKind.WAIT,
        description="验证激活预算期限。",
        inputs={"external_id": "required:外部任务身份"},
        outputs={"completed": "完成", "waiting": "仍在运行", "failed": "期限耗尽"},
        recovery="query_same_external_id",
    )
    definition = WorkflowDefinition(
        id="expiring-flow",
        revision="revision-1",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="monitor",
                name="限时检查",
                kind=WorkflowNodeKind.WAIT,
                capability=capability.id,
                inputs={"external_id": "job-123"},
                budget_seconds=1,
            ),
        ),
    )
    store = SqliteWorkflowRunStore(tmp_path / "expiring.db")
    executor = _CheckpointExecutor()
    service = WorkflowExecutionService(
        store, {capability.id: capability}, {capability.id: executor}
    )
    workflow_run = service.start_run(
        repository_id="repo-1",
        issue_number=123,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 123},
    )
    waiting_run = service.process_run(workflow_run.run_id, tmp_path, max_nodes=1)
    assert waiting_run.state is WorkflowRunState.WAITING

    with store._transaction() as connection:
        connection.execute(
            "UPDATE workflow_node_executions SET created_at = ? WHERE run_id = ?",
            ("2000-01-01T00:00:00+00:00", workflow_run.run_id),
        )

    expired_run = service.process_run(
        workflow_run.run_id, tmp_path, max_nodes=1, force_waiting=True
    )

    assert expired_run.state is WorkflowRunState.FAILED
    assert store.list_executions(workflow_run.run_id)[0].result == "failed"
    assert executor.observed_checkpoints == [None]


def test_waiting_deadline_cannot_be_extended_on_later_poll(tmp_path: Path) -> None:
    """每次轮询声明的新期限不能延长已保存的等待截止时间。"""
    capability = WorkflowCapability(
        id="monitor.deadline",
        version="1",
        name="监控期限",
        kind=WorkflowNodeKind.WAIT,
        description="验证已持久化的截止时间。",
        inputs={"external_id": "required:外部任务身份"},
        outputs={"completed": "完成", "waiting": "仍在运行", "failed": "期限耗尽"},
        recovery="query_same_external_id",
    )
    node = WorkflowNode(
        id="monitor",
        name="检查外部任务",
        kind=WorkflowNodeKind.WAIT,
        capability=capability.id,
        inputs={"external_id": "job-123"},
    )
    definition = WorkflowDefinition(
        id="deadline-flow", revision="revision-1", trigger="test", nodes=(node,)
    )
    store = SqliteWorkflowRunStore(tmp_path / "deadline.db")
    service = WorkflowExecutionService(
        store, {capability.id: capability}, {capability.id: _CheckpointExecutor()}
    )
    workflow_run = service.start_run(
        repository_id="repo-1",
        issue_number=123,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 123},
    )
    service.process_run(workflow_run.run_id, tmp_path, max_nodes=1)
    execution = store.list_executions(workflow_run.run_id)[0]

    assert _effective_deadline(node, execution, "2100-01-01T00:00:00+00:00").isoformat() == (
        "2099-01-01T00:00:00+00:00"
    )


class _UnknownOnceExecutor:
    """首次调用结果未知，随后读取远端账本并返回已核对结果。"""

    def __init__(self) -> None:
        self.call_count = 0

    def prepare(self, _context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        self.call_count += 1
        if self.call_count == 1:
            return WorkflowInvocationPlan(
                execute=lambda: _raise_unknown_outcome(),
                invocation_id="external-write-1",
            )
        return WorkflowInvocationPlan(
            execute=lambda: WorkflowExecutionOutcome(
                result="completed", outputs={"external_id": "pr-42"}
            ),
            invocation_id="external-write-reconciled",
        )


def _raise_unknown_outcome() -> WorkflowExecutionOutcome:
    """触发外部操作结果待核对路径。"""
    raise WorkflowOutcomeUnknownError("远端创建完成但响应丢失。")


def test_explicit_resume_requeues_tool_reconciliation_without_losing_attempt(
    tmp_path: Path,
) -> None:
    """显式续跑会重查未知工具结果并保留原 attempt。"""
    capability = WorkflowCapability(
        id="monitor.external",
        version="1",
        name="外部监控",
        kind=WorkflowNodeKind.WAIT,
        description="查询外部对象身份。",
        inputs={"external_id": "required:外部任务身份"},
        outputs={"completed": "完成"},
        recovery="reconcile_same_external_id",
    )
    definition = WorkflowDefinition(
        id="reconcile-flow",
        revision="revision-1",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="monitor",
                name="检查外部对象",
                kind=WorkflowNodeKind.WAIT,
                capability=capability.id,
                inputs={"external_id": "object-42"},
            ),
        ),
    )
    executor = _UnknownOnceExecutor()
    store = SqliteWorkflowRunStore(tmp_path / "resume.db")
    service = WorkflowExecutionService(
        store, {capability.id: capability}, {capability.id: executor}
    )
    workflow_run = service.start_run(
        repository_id="repo-1",
        issue_number=42,
        workflow_definition=definition,
        trigger_inputs={"issue_number": 42},
    )

    unknown_run = service.process_run(workflow_run.run_id, tmp_path)
    assert unknown_run.state is WorkflowRunState.NEEDS_RECONCILIATION
    resumed_run = service.process_run(workflow_run.run_id, tmp_path, explicit_resume=True)

    assert resumed_run.state is WorkflowRunState.SUCCEEDED
    assert [attempt.state for attempt in store.list_attempts(workflow_run.run_id)] == [
        "unknown",
        "succeeded",
    ]
    assert len(store.list_executions(workflow_run.run_id)) == 1


def test_run_claim_excludes_competing_recovery_process(tmp_path: Path) -> None:
    """同机两个恢复者不能同时取得同一运行的调度权。"""
    first_store = SqliteWorkflowRunStore(tmp_path / "claims.db")
    second_store = SqliteWorkflowRunStore(tmp_path / "claims.db")
    capability = WorkflowCapability(
        id="tool.claim-test",
        version="1",
        name="Claim test",
        kind=WorkflowNodeKind.TOOL,
        description="Creates a durable run for the claim test.",
        inputs={},
        outputs={"done": "完成"},
        recovery="read_local_state",
    )
    definition = WorkflowDefinition(
        id="claim-test",
        revision="revision-1",
        trigger="test",
        nodes=(
            WorkflowNode(
                id="start",
                name="开始",
                kind=WorkflowNodeKind.TOOL,
                capability=capability.id,
            ),
        ),
    )
    service = WorkflowExecutionService(first_store, {capability.id: capability}, {})
    workflow_run = service.start_run(
        repository_id="repo-1",
        issue_number=1,
        workflow_definition=definition,
        trigger_inputs={},
    )

    assert first_store.claim_run(workflow_run.run_id)
    assert not second_store.claim_run(workflow_run.run_id)
    first_store.release_run(workflow_run.run_id)
    assert second_store.claim_run(workflow_run.run_id)
    second_store.release_run(workflow_run.run_id)


@pytest.mark.parametrize(
    ("role", "response", "expected_result"),
    [
        ("verifier", "No marker", "needs_human"),
        ("security_review", "KC_RESULT: approved", "approved"),
        ("supervisor", "No marker", "needs_human"),
        ("content_generation", "No marker", "failed"),
    ],
)
def test_agent_result_requires_explicit_non_implementation_verdict(
    role: str,
    response: str,
    expected_result: str,
) -> None:
    """非旧实现 Agent 缺少结构化结果时采取失败闭合分支。"""
    assert _agent_result(role, response) == expected_result


def test_closeout_success_selects_the_builtin_ready_branch() -> None:
    """收尾节点成功时输出与默认模板声明的 ready 分支一致。"""
    assert _agent_result("closeout", "KC_RESULT: success") == "ready"


def test_prd_content_generation_requires_a_safe_path_output() -> None:
    """PRD 内容节点只接受待处理目录内的 Markdown 相对路径。"""
    assert _validate_prd_artifact_path("tasks/pending/features/example.md") == (
        "tasks/pending/features/example.md"
    )
    for unsafe_path in (
        "../.github/workflows/build.yml",
        "tasks/pending/../../.github/workflows/build.yml",
        "/tmp/outside.md",
        "tasks/archive/example.md",
        "tasks/pending/example.txt",
        "tasks\\pending\\example.md",
    ):
        with pytest.raises(ValueError):
            _validate_prd_artifact_path(unsafe_path)
    assert (
        _agent_result(
            "content_generation",
            "KC_RESULT: prd",
            output_payload={"prd": "# PRD: Example", "prd_path": "tasks/pending/example.md"},
            content_target="prd",
        )
        == "prd"
    )
    assert (
        _agent_result(
            "content_generation",
            "KC_RESULT: prd",
            output_payload={"prd": "# PRD: Example", "prd_path": ""},
            content_target="prd",
        )
        == "failed"
    )
    assert (
        _agent_result(
            "content_generation",
            "KC_RESULT: prd",
            output_payload={
                "prd": "# PRD: Example",
                "prd_path": "tasks/pending/../../.github/workflows/build.yml",
            },
            content_target="prd",
        )
        == "failed"
    )


def test_builtin_discussion_template_has_separate_issue_and_prd_outputs() -> None:
    """内置讨论模板分别执行可配置的 Issue 与 PRD 内容节点。"""
    repository = JsonWorkflowDefinitionRepository()
    definition = repository.get_builtin_template("discussion")

    validate_workflow_definition(definition, workflow_capability_catalog())
    nodes_by_id = {node.id: node for node in definition.nodes}
    incoming_nodes = {edge.target for edge in definition.edges}
    assert [node.capability for node in definition.nodes if node.id not in incoming_nodes] == [
        "runner.claim"
    ]
    assert any(
        edge.source == "claim"
        and edge.on_result == "claimed"
        and edge.target == "wait_for_discussion"
        for edge in definition.edges
    )
    assert nodes_by_id["deliberate"].capability == "runner.deliberation"
    assert nodes_by_id["content_issue"].inputs["context"] == {
        "discussion": {"node": "wait_for_rework", "output": "discussion"},
        "comments": {"node": "wait_for_rework", "output": "comments"},
    }
    assert nodes_by_id["content_prd"].inputs["context"] == {
        "issue_url": {"node": "create_issue", "output": "issue_url"},
        "body": {"node": "create_issue", "output": "issue_content"},
    }
    assert nodes_by_id["content_issue"].parameters["content_target"] == "issue_body"
    assert nodes_by_id["content_prd"].parameters["content_target"] == "prd"
    assert any(
        edge.source == "content_prd" and edge.target == "create_prd" for edge in definition.edges
    )


def test_builtin_delivery_binds_ci_wait_to_published_pr() -> None:
    """默认交付使用发布节点确认的 PR，检查结束后进入监督。"""
    definition = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    validate_workflow_definition(definition, workflow_capability_catalog())
    wait_node = next(node for node in definition.nodes if node.id == "wait_for_ci")
    assert wait_node.inputs["external_id"] == {"node": "publish", "output": "pr_number"}
    routes = {(edge.source, edge.on_result): edge.target for edge in definition.edges}
    assert routes["publish", "created"] == wait_node.id
    assert routes[wait_node.id, "completed"] == "supervisor"
    assert routes[wait_node.id, "failed"] == "supervisor"

    supervisor = next(node for node in definition.nodes if node.id == "supervisor")
    assert supervisor.capability == "runner.post_pr_supervisor"
    assert supervisor.inputs["external_id"] == {"node": "wait_for_ci", "output": "external_id"}
    assert supervisor.inputs["builder_agent"] == {"node": "wait_for_ci", "output": "builder_agent"}


def test_builtin_delivery_binds_verifier_to_actual_builder() -> None:
    """独立验证门禁接收实际实现 Agent，并且验证通过后才进入交付门禁。"""
    definition = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    validate_workflow_definition(definition, workflow_capability_catalog())
    nodes_by_id = {node.id: node for node in definition.nodes}
    assert nodes_by_id["check"].inputs["builder"] == {
        "node": "implement",
        "output": "effective_agent",
    }
    verifier_node = nodes_by_id["verifier"]
    assert verifier_node.capability == "runner.verifier"
    assert verifier_node.inputs["builder"] == {"node": "check", "output": "builder"}
    assert any(
        edge.source == "verifier" and edge.on_result == "approved" and edge.target == "gate"
        for edge in definition.edges
    )
    assert verifier_node.inputs["commit_sha"] == {"node": "check", "output": "commit_sha"}
    assert nodes_by_id["review"].capability == "runner.pre_pr_review"
    assert nodes_by_id["review"].inputs["builder_agent"] == {
        "node": "gate",
        "output": "builder_agent",
    }
    routes = {(edge.source, edge.on_result): edge.target for edge in definition.edges}
    assert routes["verifier", "blocked"] == "repair_evidence"
    assert routes["repair_evidence", "success"] == "check"
    repair_node = nodes_by_id["repair_evidence"]
    assert repair_node.max_activations == 2
    assert repair_node.inputs["prompt"] == {"node": "verifier", "output": "repair_prompt"}
    assert repair_node.inputs["builder"] == {"node": "verifier", "output": "builder"}
    assert routes["review", "changed"] == "check"
    assert routes["gate", "changed"] == "check"
    assert nodes_by_id["closeout"].capability == "runner.delivery_closeout"
    assert routes["gate", "repairable"] == "closeout"
    assert routes["closeout", "ready"] == "check"
    assert routes["review", "approved"] == "publish"
    assert nodes_by_id["publish"].inputs["verified_sha"] == {
        "node": "review",
        "output": "verified_sha",
    }


def test_repository_check_rejects_head_change_during_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证命令运行期间更换提交时，检查结果不能绑定到新提交。"""
    from backend.engines.agent_runner import workflow_capability_executors

    runtime = SimpleNamespace(issue=object(), config=object(), process_runner=object())
    adapter = WorkflowCapabilityAdapter("runner.validation", runtime)
    observed_heads = iter(("before-validation", "after-validation"))
    monkeypatch.setattr(adapter, "_worktree", lambda: tmp_path)
    monkeypatch.setattr(
        workflow_capability_executors, "get_head_sha", lambda *_args: next(observed_heads)
    )
    monkeypatch.setattr(workflow_capability_executors, "has_changes", lambda *_args: False)
    monkeypatch.setattr(
        workflow_capability_executors, "ensure_validation_evidence_ready", lambda *_args: None
    )
    monkeypatch.setattr(
        workflow_capability_executors, "ensure_validation_commands_pass", lambda *_args: None
    )

    with pytest.raises(RuntimeError, match="仓库检查期间提交或工作树发生变化"):
        adapter._validate_repository(SimpleNamespace(inputs={}))


def test_workflow_verifier_hands_cancelled_run_to_human(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证器被接管后执行交班，并停止默认交付流程。"""
    from backend.engines.agent_runner import workflow_capability_executors as executors

    runtime = SimpleNamespace(
        issue=object(),
        config=SimpleNamespace(git=SimpleNamespace(remote="origin")),
        process_runner=object(),
        repository_id="owner/repo",
        repository_root=tmp_path,
        github_client=object(),
    )
    adapter = WorkflowCapabilityAdapter("runner.verifier", runtime)
    monkeypatch.setattr(adapter, "_worktree", lambda: tmp_path)
    monkeypatch.setattr(
        executors, "attach_prd_lifecycle_overrides", lambda *_a, **_kw: runtime.issue
    )
    monkeypatch.setattr(executors, "get_head_sha", lambda *_a: "verified")
    monkeypatch.setattr(executors, "resolve_issue_branch", lambda *_a, **_kw: "issue-73")
    handoffs = []

    def cancel(*args, repo_id):
        assert repo_id == runtime.repository_id
        raise executors.VerifierCancelledByHumanError("operator takeover")

    monkeypatch.setattr(executors, "run_verifier_gate", cancel)
    monkeypatch.setattr(
        executors, "finalize_verifier_takeover", lambda **kwargs: handoffs.append(kwargs)
    )
    outcome = adapter._run_independent_verifier(
        SimpleNamespace(inputs={"builder": {"agent": "codex"}, "commit_sha": "verified"})
    )
    assert outcome.result == "needs_human"
    assert len(handoffs) == 1
    assert handoffs[0]["expected_branch"] == "issue-73"
    definition = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    assert not any(
        edge.source == "verifier" and edge.on_result == "needs_human" for edge in definition.edges
    )


def test_workflow_publication_rejects_stale_stored_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """发布只消费原生验证节点的持久结论，当前 HEAD 漂移后停止推送。"""
    from backend.engines.agent_runner import workflow_capability_executors as executors

    runtime = SimpleNamespace(process_runner=object())
    adapter = WorkflowCapabilityAdapter("runner.publish_pr", runtime)
    monkeypatch.setattr(adapter, "_worktree", lambda: tmp_path)
    monkeypatch.setattr(executors, "get_head_sha", lambda *_args: "new-commit")
    definition = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    context = SimpleNamespace(
        inputs={},
        run=SimpleNamespace(frozen_definition=definition),
        execution_history=[
            SimpleNamespace(
                node_id="verifier",
                result="approved",
                outputs={
                    "risk": "green",
                    "verdict": {"risk": "green", "verifier_input_sha": "old-commit"},
                },
            )
        ],
    )
    with pytest.raises(RuntimeError, match="验证结论已过期"):
        adapter._publish_pull_request(context)


def test_two_entry_points_cannot_start_the_same_active_issue(tmp_path: Path) -> None:
    """两个进程使用不同连接时仍以仓库和工单为归属边界。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    path = tmp_path / "race.db"
    services = [
        WorkflowExecutionService(SqliteWorkflowRunStore(path), workflow_capability_catalog(), {})
        for _ in range(2)
    ]
    template = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    barrier = Barrier(2)

    def start(index: int) -> str:
        barrier.wait(timeout=10)
        try:
            return (
                services[index]
                .start_run(
                    repository_id="repo",
                    issue_number=45,
                    workflow_definition=template,
                    trigger_inputs={},
                    selection_source=("manual", "builtin_default")[index],
                )
                .run_id
            )
        except ValueError as exc:
            assert "已有活动工作流" in str(exc)
            return ""

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [run_id for run_id in pool.map(start, (0, 1)) if run_id]
    store = SqliteWorkflowRunStore(path)
    assert len(winners) == 1
    assert [run.run_id for run in store.list_active_runs("repo")] == winners
    assert len(store.list_executions(winners[0])) == 1
    services[0].start_run(
        repository_id="another", issue_number=45, workflow_definition=template, trigger_inputs={}
    )


def test_named_input_uses_current_producer_and_stops_when_missing(tmp_path: Path) -> None:
    """间接具名输入取本次生产者输出；缺值时不启动后继，也不回扫旧值。"""
    produce_capability = WorkflowCapability(
        id="tool.produce",
        version="1",
        name="produce",
        kind=WorkflowNodeKind.TOOL,
        description="produce",
        outputs={"succeeded": "ok", "token": "本次值"},
        recovery="rerun",
    )
    review_capability = WorkflowCapability(
        id="tool.review",
        version="1",
        name="review",
        kind=WorkflowNodeKind.TOOL,
        description="review",
        outputs={"approved": "通过"},
        recovery="rerun",
    )
    consume_capability = WorkflowCapability(
        id="tool.consume",
        version="1",
        name="consume",
        kind=WorkflowNodeKind.TOOL,
        description="consume",
        inputs={"token": "required:生产者输出"},
        outputs={"succeeded": "ok"},
        recovery="rerun",
    )
    definition = WorkflowDefinition(
        id="named-input-flow",
        revision="revision-1",
        trigger="manual",
        nodes=(
            WorkflowNode(
                id="produce",
                name="produce",
                kind=WorkflowNodeKind.TOOL,
                capability=produce_capability.id,
                max_activations=2,
            ),
            WorkflowNode(
                id="review",
                name="review",
                kind=WorkflowNodeKind.TOOL,
                capability=review_capability.id,
            ),
            WorkflowNode(
                id="consume",
                name="consume",
                kind=WorkflowNodeKind.TOOL,
                capability=consume_capability.id,
                inputs={"token": {"node": "produce", "output": "token"}},
            ),
        ),
        edges=(
            WorkflowEdge(source="produce", on_result="succeeded", target="review"),
            WorkflowEdge(source="review", on_result="approved", target="consume"),
        ),
    )
    produced_tokens = ["first-token"]
    consumed_tokens: list[object] = []

    class _ProduceExecutor:
        def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            token = produced_tokens.pop(0) if produced_tokens else None
            outputs = {"succeeded": True}
            if token is not None:
                outputs["token"] = token
            return WorkflowInvocationPlan(
                execute=lambda: WorkflowExecutionOutcome(result="succeeded", outputs=outputs)
            )

    class _ReviewExecutor:
        def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            return WorkflowInvocationPlan(
                execute=lambda: WorkflowExecutionOutcome(result="approved", outputs={})
            )

    class _ConsumeExecutor:
        def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
            consumed_tokens.append(context.inputs.get("token"))
            return WorkflowInvocationPlan(
                execute=lambda: WorkflowExecutionOutcome(
                    result="succeeded", outputs={"token": context.inputs.get("token")}
                )
            )

    run_store = SqliteWorkflowRunStore(tmp_path / "named-input.db")
    execution_service = WorkflowExecutionService(
        run_store,
        {
            produce_capability.id: produce_capability,
            review_capability.id: review_capability,
            consume_capability.id: consume_capability,
        },
        {
            produce_capability.id: _ProduceExecutor(),
            review_capability.id: _ReviewExecutor(),
            consume_capability.id: _ConsumeExecutor(),
        },
    )
    workflow_run = execution_service.start_run(
        repository_id="repo-local",
        workflow_definition=definition,
        trigger_inputs={},
    )
    finished_run = execution_service.process_run(workflow_run.run_id, tmp_path)
    assert finished_run.state is WorkflowRunState.SUCCEEDED
    assert consumed_tokens == ["first-token"]
    consume_execution = next(
        execution
        for execution in run_store.list_executions(workflow_run.run_id)
        if execution.node_id == "consume"
    )
    assert consume_execution.inputs["token"] == "first-token"

    produced_tokens.append(None)
    missing_run = execution_service.start_run(
        repository_id="repo-local",
        workflow_definition=definition,
        trigger_inputs={},
    )
    failed_run = execution_service.process_run(missing_run.run_id, tmp_path)
    assert failed_run.state is WorkflowRunState.FAILED
    missing_nodes = {
        execution.node_id for execution in run_store.list_executions(missing_run.run_id)
    }
    assert "consume" not in missing_nodes
    assert consumed_tokens == ["first-token"]

    from backend.core.use_cases.workflow_bindings import resolve_workflow_bindings

    producer = next(
        step for step in run_store.list_executions(workflow_run.run_id) if step.node_id == "produce"
    )
    first = producer.model_copy(update={"outputs": {"token": None}})
    named = {"node": "produce", "output": "token"}
    bindings = {
        "top": named,
        "nested": {"values": [named]},
        "previous": {"source": "previous"},
        "trigger": {"source": "trigger"},
    }
    snapshot = resolve_workflow_bindings(
        bindings,
        trigger_inputs={"trigger": None},
        executions=[first],
        previous_outputs={"previous": None},
    )
    assert snapshot == {
        "top": None,
        "nested": {"values": [None]},
        "previous": None,
        "trigger": None,
    }
    for outputs in ({"token": "newer"}, {}):
        latest = producer.model_copy(update={"activation_index": 2, "outputs": outputs})
        assert (
            resolve_workflow_bindings(
                bindings,
                trigger_inputs={"trigger": "new"},
                executions=[first, latest],
                previous_outputs={"previous": "new"},
                saved_inputs=snapshot,
            )
            == snapshot
        )
    with pytest.raises(ValueError, match="未产生所需输出"):
        resolve_workflow_bindings({"fresh": named}, trigger_inputs={}, executions=[first, latest])


@pytest.mark.parametrize(
    "invalid", ["", "unbounded", "wrong-role", "no-opt-in", "no-target", "override", "no-review"]
)
def test_lifecycle_repair_graph_from_guide(invalid):
    """真实指南定义能生效，移除授权、边或上限必须拒绝。"""
    guide = (Path(__file__).parents[1] / "docs/guides/configurable-workflows.md").read_text(
        encoding="utf-8"
    )
    example = guide.split("{#agent-repair}", 1)[1].split("```json", 1)[1].split("```", 1)[0]
    definition = json.loads(example)
    _, review, writer = definition["nodes"]
    if invalid == "unbounded":
        del writer["max_activations"]
    if invalid == "wrong-role":
        review["parameters"]["role"] = "implementation"
    if invalid == "no-opt-in":
        del review["parameters"]["repair_decision"]
    if invalid == "no-target":
        del review["parameters"]["repair_decision"]["delegates"]
    if invalid == "override":
        writer["parameters"]["agent"] = "codex"
    if invalid == "no-review":
        definition["edges"].pop()
    graph = WorkflowDefinition.model_validate(definition)
    if not invalid:
        validate_workflow_definition(graph, workflow_capability_catalog())
        return
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(graph, workflow_capability_catalog())


def test_repair_menu_cannot_guess_origin_or_keep_revoked_target():
    """只看本轮已知身份，注册、旧菜单和历史身份都不能替代当前权限。"""
    from dataclasses import replace
    from backend.core.shared.models.agent_model_preset import AgentModelPreset, ModelSelection
    from backend.core.shared.models.agent_runner import AppConfig
    from backend.core.use_cases.repair_decision import (
        RepairPolicy,
        RepairActors,
        RepairDecision,
        RepairRejected,
    )

    config = AppConfig(agent_presets={"peer": AgentModelPreset("claude")})
    actors = RepairActors(ModelSelection("not-registered"), None)
    policy = RepairPolicy(
        actions=["pass", "retry", "repair_self", "delegate", "blocked"], delegates=["peer"]
    )
    menu = actors.menu(policy, config, 1)
    assert menu.actions == ("pass", "delegate", "blocked")
    choice = RepairDecision("delegate", "fix", "peer")
    assert menu.authorize(choice, config).agent == "claude"
    revoked = replace(config, agents={})
    with pytest.raises(RepairRejected):
        menu.authorize(choice, revoked)
    assert (
        actors.menu(policy, revoked, 1).actions
        == actors.menu(policy, config, 0).actions
        == ("pass", "blocked")
    )
