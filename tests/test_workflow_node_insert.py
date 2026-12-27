"""工作流节点一次插入、来源校验与 CLI 入口。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowNode,
    WorkflowNodeKind,
)
from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service
from backend.core.use_cases.workflow_definitions import (
    CreateWorkflowRequest,
    WorkflowDefinitionError,
    WorkflowRevisionConflict,
    validate_workflow_definition,
)
from backend.core.use_cases.workflow_node_insert import (
    InsertShortcutRequest,
    InsertWorkflowNodeRequest,
    build_shortcut_node,
    insert_workflow_node,
    parse_command_argv,
    rewrite_definition_for_insert,
    select_insert_edge,
    validate_continue_result,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from tests.test_workflow_cli_recovery import _WorkflowCli


def test_parse_command_keeps_quoted_spaces_and_rejects_bad_quotes() -> None:
    """命令快捷方式保留空格参数，并拒绝无效引号。"""
    assert parse_command_argv('python check.py "two words"') == [
        "python",
        "check.py",
        "two words",
    ]
    with pytest.raises(WorkflowDefinitionError, match="引号无效"):
        parse_command_argv('python check.py "two words')


def test_insert_security_review_keeps_implement_builder(tmp_path: Path) -> None:
    """在实现与检查之间插入评审后，检查仍引用原实现者。"""
    service = create_workflow_definition_service()
    service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    shortcut = build_shortcut_node(
        InsertShortcutRequest(
            node_id="security-review",
            node_name=None,
            command_text=None,
            prompt_text="检查改动是否引入安全风险",
            agent_name="audit",
            node_type=None,
            spec_node=None,
            continue_on=None,
        )
    )
    insert_result = insert_workflow_node(
        service,
        InsertWorkflowNodeRequest(
            tmp_path,
            "secure",
            shortcut.node,
            shortcut.continue_on,
            "implement",
            None,
            None,
            None,
        ),
    )
    saved_definition = insert_result.definition
    check_node = next(node for node in saved_definition.nodes if node.id == "check")
    assert check_node.inputs["builder"] == {
        "node": "implement",
        "output": "effective_agent",
    }
    edge_pairs = {(edge.source, edge.on_result, edge.target) for edge in saved_definition.edges}
    assert ("implement", "success", "security-review") in edge_pairs
    assert ("security-review", "approved", "check") in edge_pairs
    incoming_node_ids = {edge.target for edge in saved_definition.edges}
    entry_node_ids = {node.id for node in saved_definition.nodes} - incoming_node_ids
    assert entry_node_ids == {"claim"}
    validate_workflow_definition(saved_definition, workflow_capability_catalog())


def test_insert_rejects_ambiguous_check_edges(tmp_path: Path) -> None:
    """check 有多条出边时，省略 --on 必须列出候选且不写文件。"""
    service = create_workflow_definition_service()
    created = service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    definition_path = tmp_path / ".kedacode" / "workflows" / "secure.json"
    original_bytes = definition_path.read_bytes()
    shortcut = build_shortcut_node(
        InsertShortcutRequest(
            node_id="lint",
            node_name=None,
            command_text="git --version",
            prompt_text=None,
            agent_name=None,
            node_type=None,
            spec_node=None,
            continue_on=None,
        )
    )
    with pytest.raises(WorkflowDefinitionError, match="候选"):
        insert_workflow_node(
            service,
            InsertWorkflowNodeRequest(
                tmp_path,
                "secure",
                shortcut.node,
                shortcut.continue_on,
                "check",
                None,
                None,
                created.revision,
            ),
        )
    assert definition_path.read_bytes() == original_bytes


def test_apply_rejects_bypass_of_required_builder_source(tmp_path: Path) -> None:
    """新增可绕过 implement 直达 check 的入口后，整图更新必须拒绝。"""
    service = create_workflow_definition_service()
    service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    shortcut = build_shortcut_node(
        InsertShortcutRequest(
            node_id="security-review",
            node_name=None,
            command_text=None,
            prompt_text="检查改动是否引入安全风险",
            agent_name=None,
            node_type=None,
            spec_node=None,
            continue_on=None,
        )
    )
    saved = insert_workflow_node(
        service,
        InsertWorkflowNodeRequest(
            tmp_path,
            "secure",
            shortcut.node,
            shortcut.continue_on,
            "implement",
            None,
            None,
            None,
        ),
    ).definition
    bypass_payload = saved.model_dump(mode="json")
    bypass_payload["nodes"].append(
        {
            "id": "bypass",
            "name": "绕过",
            "kind": "tool",
            "capability": "tool.command",
            "parameters": {"argv": ["git", "--version"]},
        }
    )
    bypass_payload["edges"].append(
        {"source": "bypass", "on_result": "succeeded", "target": "check"}
    )
    bypass_definition = WorkflowDefinition.model_validate(bypass_payload)
    with pytest.raises(WorkflowDefinitionError, match="绕过"):
        validate_workflow_definition(bypass_definition, workflow_capability_catalog())


def test_insert_rejects_previous_edge(tmp_path: Path) -> None:
    """依赖直接上一步的 repair_pr 连线不能被快捷插入替换。"""
    service = create_workflow_definition_service()
    service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    spec_node = WorkflowNode(
        id="lint",
        name="环境检查",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={"argv": ["git", "--version"]},
        max_activations=4,
    )
    with pytest.raises(WorkflowDefinitionError, match="直接上一步"):
        insert_workflow_node(
            service,
            InsertWorkflowNodeRequest(
                tmp_path,
                "secure",
                spec_node,
                "succeeded",
                "supervisor",
                None,
                "repair_ci",
                None,
            ),
        )


def test_cli_insert_command_and_human_review(tmp_path: Path) -> None:
    """真实 CLI 可插入本地命令和人工确认，且保存时不执行命令。"""
    workflow_cli = _WorkflowCli(tmp_path)
    created = workflow_cli.call("create", "secure", "--from", "delivery")
    assert created.returncode == 0, created.stderr
    inserted = workflow_cli.call(
        "node",
        "insert",
        "secure",
        "--after",
        "claim",
        "--id",
        "env-check",
        "--command",
        "git --version",
    )
    assert inserted.returncode == 0, inserted.stderr
    payload = json.loads(inserted.stdout)
    assert payload["replaced_edge"]["source"] == "claim"
    assert payload["inserted_edges"][1]["on_result"] == "succeeded"
    shown = workflow_cli.call("show", "secure")
    node_ids = {node["id"] for node in json.loads(shown.stdout)["definition"]["nodes"]}
    assert "env-check" in node_ids

    local_definition = {
        "id": "local",
        "revision": "pending",
        "trigger": "manual",
        "nodes": [
            {
                "id": "produce",
                "name": "produce",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {"argv": [sys.executable, "-c", "print('produced')"]},
            },
            {
                "id": "deliver",
                "name": "deliver",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {"argv": [sys.executable, "-c", "print('delivered')"]},
            },
        ],
        "edges": [{"source": "produce", "on_result": "succeeded", "target": "deliver"}],
    }
    definition_path = workflow_cli.repository / "local.json"
    definition_path.write_text(json.dumps(local_definition), encoding="utf-8")
    applied = workflow_cli.call("apply", "--create", "--file", str(definition_path))
    assert applied.returncode == 0, applied.stderr
    approved = workflow_cli.call(
        "node",
        "insert",
        "local",
        "--before",
        "deliver",
        "--id",
        "approve",
        "--type",
        "human-review",
    )
    assert approved.returncode == 0, approved.stderr
    started = workflow_cli.call("run", "local")
    assert started.returncode == 5, started.stderr
    run_id = json.loads(started.stdout)["run"]["run_id"]
    waiting = workflow_cli.call("run-show", run_id)
    executions = {item["node_id"]: item for item in json.loads(waiting.stdout)["executions"]}
    assert executions["approve"]["state"] == "waiting"
    assert "deliver" not in executions


def test_select_insert_edge_requires_anchor() -> None:
    """缺少 --after 与 --before 时拒绝选边。"""
    definition = WorkflowDefinition(
        id="local",
        revision="pending",
        trigger="manual",
        nodes=(
            WorkflowNode(
                id="produce",
                name="produce",
                kind=WorkflowNodeKind.TOOL,
                capability="tool.command",
                parameters={"argv": ["true"]},
            ),
        ),
    )
    with pytest.raises(WorkflowDefinitionError, match="--after"):
        select_insert_edge(definition, after_node=None, before_node=None, on_result=None)


def test_rewrite_keeps_unselected_failed_branch(tmp_path: Path) -> None:
    """只替换 passed 分支时，failed 仍指向修复节点。"""
    service = create_workflow_definition_service()
    created = service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    lint_node = WorkflowNode(
        id="lint",
        name="环境检查",
        kind=WorkflowNodeKind.TOOL,
        capability="tool.command",
        parameters={"argv": ["git", "--version"]},
        max_activations=4,
    )
    replaced = select_insert_edge(created, after_node="check", before_node=None, on_result="passed")
    candidate, _inserted = rewrite_definition_for_insert(
        created,
        replaced_edge=replaced,
        inserted_node=lint_node,
        continue_on="succeeded",
    )
    failed_targets = [
        edge.target
        for edge in candidate.edges
        if edge.source == "check" and edge.on_result == "failed"
    ]
    assert failed_targets == ["fix"]


def test_insert_on_cycle_requires_max_activations(tmp_path: Path) -> None:
    """返修回路上的新节点缺少激活上限时拒绝保存。"""
    service = create_workflow_definition_service()
    created = service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    definition_path = tmp_path / ".kedacode" / "workflows" / "secure.json"
    original_bytes = definition_path.read_bytes()
    shortcut = build_shortcut_node(
        InsertShortcutRequest(
            node_id="lint",
            node_name=None,
            command_text="git --version",
            prompt_text=None,
            agent_name=None,
            node_type=None,
            spec_node=None,
            continue_on=None,
        )
    )
    with pytest.raises(WorkflowDefinitionError, match="max_activations"):
        insert_workflow_node(
            service,
            InsertWorkflowNodeRequest(
                tmp_path,
                "secure",
                shortcut.node,
                shortcut.continue_on,
                "check",
                None,
                "passed",
                created.revision,
            ),
        )
    assert definition_path.read_bytes() == original_bytes


def test_continue_on_rejects_command_data_field() -> None:
    """命令的退出码等数据字段不能当作通过结果。"""
    command_capability = workflow_capability_catalog()["tool.command"]
    with pytest.raises(WorkflowDefinitionError, match="不是可继续的通过结果"):
        validate_continue_result(command_capability, "exit_code")


def test_stale_revision_does_not_overwrite(tmp_path: Path) -> None:
    """过期 revision 即使连线仍唯一也不能覆盖已保存图。"""
    service = create_workflow_definition_service()
    created = service.create(CreateWorkflowRequest(tmp_path, "secure", "delivery"))
    first = build_shortcut_node(
        InsertShortcutRequest(
            node_id="first",
            node_name=None,
            command_text="git --version",
            prompt_text=None,
            agent_name=None,
            node_type=None,
            spec_node=None,
            continue_on=None,
        )
    )
    insert_workflow_node(
        service,
        InsertWorkflowNodeRequest(
            tmp_path,
            "secure",
            first.node,
            first.continue_on,
            "claim",
            None,
            None,
            created.revision,
        ),
    )
    second = build_shortcut_node(
        InsertShortcutRequest(
            node_id="second",
            node_name=None,
            command_text="git --version",
            prompt_text=None,
            agent_name=None,
            node_type=None,
            spec_node=None,
            continue_on=None,
        )
    )
    with pytest.raises(WorkflowRevisionConflict):
        insert_workflow_node(
            service,
            InsertWorkflowNodeRequest(
                tmp_path,
                "secure",
                second.node,
                second.continue_on,
                "implement",
                None,
                None,
                created.revision,
            ),
        )
    saved, _source = service.get(tmp_path, "secure")
    node_ids = {node.id for node in saved.nodes}
    assert "first" in node_ids
    assert "second" not in node_ids
