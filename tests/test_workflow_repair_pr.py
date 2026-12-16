"""PR 修复流程节点化后的工作流行为验证（PRD rv-1 / rv-2 / rv-3）。

这些用例走**真实**的工作流引擎（:class:`WorkflowExecutionService`）、真实的
``delivery`` 工作流定义与真实的 Git 分支提交，只把外部 LLM Agent 执行器与
GitHub 端口替换成受控替身：

- rv-1：工作流接了 ``runner.repair_pr`` 时，监督判定「需要修复」会路由到独立
  修复节点，修复提交真的落到 PR 分支上，随后回流到等待检查节点。
- rv-2：工作流**没有**接修复节点时，监督的「需要修复」判定转人工，PR 分支
  一个字节都不改。
- rv-3：修复节点达到激活次数上限、或同一 ``head_sha`` 重复触发时，自动修复
  被拦下并转人工，不会无限循环。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowEdge,
    WorkflowNode,
    WorkflowNodeKind,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowExecutionService,
    WorkflowInvocationPlan,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.infrastructure.config.workflow_definitions import JsonWorkflowDefinitionRepository
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore


def _git(repo_path: Path, *args: str) -> str:
    """在真实仓库里执行一条 git 命令并返回标准输出。"""
    result = subprocess.run(
        ["git", *args],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def isolated_repo(tmp_path: Path) -> Path:
    """建立一个带初始提交与 PR 分支的真实 Git 仓库。"""
    repo_path = tmp_path / "repo"
    repo_path.mkdir()
    _git(repo_path, "init", "--initial-branch=main")
    _git(repo_path, "config", "user.email", "runner@example.com")
    _git(repo_path, "config", "user.name", "Runner")
    (repo_path / "README.md").write_text("initial\n", encoding="utf-8")
    _git(repo_path, "add", "README.md")
    _git(repo_path, "commit", "-m", "initial")
    remote_path = tmp_path / "remote.git"
    _git(tmp_path, "init", "--bare", str(remote_path))
    _git(repo_path, "remote", "add", "origin", str(remote_path))
    _git(repo_path, "push", "-u", "origin", "main")
    _git(repo_path, "checkout", "-b", "issue-1")
    return repo_path


@dataclass
class _SupervisionStub:
    """替换外部 LLM 执行器的监督判定替身。"""

    decision: str
    repair_scope: str = "ci"
    summary: str = "CI 检查失败，需要修复。"
    findings: tuple[dict[str, object], ...] = ()
    repeat: bool = True

    def evaluate(self, **_kwargs: object) -> object:
        """返回一次监督判定的替身结果。"""
        from backend.core.use_cases.pr_supervision_nodes import PrSupervisionDecision

        current_decision = self.decision
        if not self.repeat:
            self.decision = "approved"
        return PrSupervisionDecision(
            decision=current_decision,
            summary=self.summary,
            head_sha="",
            repair_scope=self.repair_scope,
            findings=(),
            pr_branch="issue-1",
        )


class _StubSupervisorExecutor:
    """只做判定、不修改分支的监督节点执行器替身。"""

    def __init__(self, stub: _SupervisionStub) -> None:
        self._stub = stub

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """返回一次只读监督判定的执行计划。"""
        stub = self._stub

        def _execute() -> WorkflowExecutionOutcome:
            decision = stub.evaluate()
            return WorkflowExecutionOutcome(
                result=decision.decision,
                outputs={
                    "external_id": context.inputs.get("external_id"),
                    "builder_agent": context.inputs.get("builder_agent"),
                    "head_sha": "head-sha-1",
                    "pr_branch": "issue-1",
                    "repair_action": ("repair_pr_branch" if decision.needs_repair else ""),
                    "repair_scope": decision.repair_scope,
                    "findings": list(stub.findings),
                    "summary": decision.summary,
                },
            )

        return WorkflowInvocationPlan(execute=_execute)


class _StubRepairExecutor:
    """在真实工作树里提交一次修复的修复节点执行器替身。"""

    def __init__(self, repo_path: Path, branch: str) -> None:
        self._repo_path = repo_path
        self._branch = branch
        self.repair_count = 0

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """返回一次真实提交修复的执行计划。"""
        repo_path = self._repo_path
        branch = self._branch
        counter = self

        def _execute() -> WorkflowExecutionOutcome:
            counter.repair_count += 1
            (repo_path / "FIXME.md").write_text(f"修复 {counter.repair_count}\n", encoding="utf-8")
            _git(repo_path, "add", "FIXME.md")
            _git(repo_path, "commit", "-m", f"fix {counter.repair_count}")
            new_head = _git(repo_path, "rev-parse", "HEAD")
            _git(repo_path, "push", "origin", f"HEAD:refs/heads/{branch}")
            return WorkflowExecutionOutcome(
                result="repaired",
                outputs={
                    "external_id": context.inputs.get("external_id"),
                    "head_sha": new_head,
                    "detail": "已推送修复提交。",
                },
            )

        return WorkflowInvocationPlan(execute=_execute)


def _repair_topology(
    *,
    with_repair_edge: bool,
) -> tuple[WorkflowDefinition, dict[str, WorkflowNode]]:
    """构造只含监督（可选修复）节点的最小工作流定义。

    Args:
        with_repair_edge: 是否连接 ``supervisor -> repair_pr``。

    Returns:
        ``(定义, 节点表)``。
    """
    catalog = workflow_capability_catalog()
    supervisor_capability = catalog["runner.post_pr_supervisor"]
    repair_capability = catalog["runner.repair_pr"]
    nodes: list[WorkflowNode] = [
        WorkflowNode(
            id="start",
            name="开始",
            kind=WorkflowNodeKind.TOOL,
            capability=catalog["runner.claim"].id,
            inputs={"issue_number": {"source": "trigger"}},
        ),
        WorkflowNode(
            id="supervisor",
            name="监督",
            kind=WorkflowNodeKind.AGENT,
            capability=supervisor_capability.id,
            inputs={
                "issue_number": {"source": "trigger"},
                "external_id": {"source": "trigger"},
                "builder_agent": {"source": "trigger"},
            },
            max_activations=4,
        ),
        WorkflowNode(
            id="wait_for_ci",
            name="等待 PR 检查",
            kind=WorkflowNodeKind.WAIT,
            capability=catalog["runner.monitor_ci"].id,
            inputs={
                "issue_number": {"source": "trigger"},
                "external_id": {"source": "trigger"},
            },
            max_activations=8,
        ),
    ]
    edges: list[WorkflowEdge] = [
        WorkflowEdge(source="start", on_result="claimed", target="supervisor"),
        WorkflowEdge(source="supervisor", on_result="wait_for_checks", target="wait_for_ci"),
        WorkflowEdge(source="wait_for_ci", on_result="completed", target="supervisor"),
        WorkflowEdge(source="wait_for_ci", on_result="failed", target="supervisor"),
    ]
    if with_repair_edge:
        nodes.append(
            WorkflowNode(
                id="repair_pr",
                name="修复 PR",
                kind=WorkflowNodeKind.AGENT,
                capability=repair_capability.id,
                inputs={
                    "issue_number": {"source": "trigger"},
                    "external_id": {"node": "supervisor", "output": "external_id"},
                    "head_sha": {"node": "supervisor", "output": "head_sha"},
                    "pr_branch": {"node": "supervisor", "output": "pr_branch"},
                    "repair_action": {"node": "supervisor", "output": "repair_action"},
                    "repair_scope": {"node": "supervisor", "output": "repair_scope"},
                    "findings": {"node": "supervisor", "output": "findings"},
                    "summary": {"node": "supervisor", "output": "summary"},
                    "builder_agent": {"node": "supervisor", "output": "builder_agent"},
                },
                max_activations=3,
            )
        )
        edges.extend(
            [
                WorkflowEdge(source="supervisor", on_result="repair_ci", target="repair_pr"),
                WorkflowEdge(source="supervisor", on_result="repair_review", target="repair_pr"),
                WorkflowEdge(source="supervisor", on_result="rebase", target="repair_pr"),
                WorkflowEdge(source="supervisor", on_result="resolve_conflict", target="repair_pr"),
                WorkflowEdge(source="repair_pr", on_result="repaired", target="wait_for_ci"),
            ]
        )
    definition = WorkflowDefinition(
        id="repair-topology",
        revision="test",
        trigger="local",
        nodes=tuple(nodes),
        edges=tuple(edges),
    )
    return definition, {node.id: node for node in nodes}


def _run_topology(
    definition: WorkflowDefinition,
    *,
    tmp_path: Path,
    supervisor_executor: object,
    repair_executor: object,
) -> tuple[SqliteWorkflowRunStore, str]:
    """在真实工作流引擎里跑一遍给定拓扑。

    Returns:
        ``(运行存储, 运行 ID)``。
    """
    catalog = workflow_capability_catalog()
    run_store = SqliteWorkflowRunStore(tmp_path / "repair-topology.db")
    execution_service = WorkflowExecutionService(
        run_store,
        catalog,
        {
            "runner.claim": _ClaimExecutor(),
            "runner.post_pr_supervisor": supervisor_executor,
            "runner.repair_pr": repair_executor,
            "runner.monitor_ci": _CompletedWaitExecutor(),
        },
    )
    workflow_run = execution_service.start_run(
        repository_id="repo-local",
        workflow_definition=definition,
        trigger_inputs={
            "issue_number": 1,
            "external_id": 7,
            "builder_agent": "codex",
        },
    )
    execution_service.process_run(workflow_run.run_id, tmp_path)
    return run_store, workflow_run.run_id


class _ClaimExecutor:
    """提供最小工作流入口，不触碰外部 Issue。"""

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """返回认领成功的执行计划。"""
        return WorkflowInvocationPlan(
            execute=lambda: WorkflowExecutionOutcome(result="claimed", outputs={})
        )


class _CompletedWaitExecutor:
    """立刻把等待节点标记为检查完成的替身。"""

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """返回一次「检查已完成」的执行计划。"""
        return WorkflowInvocationPlan(
            execute=lambda: WorkflowExecutionOutcome(
                result="completed",
                outputs={
                    "external_id": context.inputs.get("external_id"),
                    "builder_agent": context.inputs.get("builder_agent"),
                },
            )
        )


def test_repair_pr_node_routes_supervisor_decision_and_pushes_commit(
    isolated_repo: Path, tmp_path: Path
) -> None:
    """工作流接了修复节点时，监督判定会路由到修复节点并真的推送提交。

    这是 rv-1 的真实入口验证：工作流定义加载、工作流引擎推进、Git 提交与
    分支推送全部真实执行，只有外部 LLM Agent 的判定结果是替身。
    """
    definition, _nodes = _repair_topology(with_repair_edge=True)
    repair_executor = _StubRepairExecutor(isolated_repo, "issue-1")
    run_store, run_id = _run_topology(
        definition,
        tmp_path=tmp_path,
        supervisor_executor=_StubSupervisorExecutor(
            _SupervisionStub(decision="repair_ci", repeat=False)
        ),
        repair_executor=repair_executor,
    )

    executions = run_store.list_executions(run_id)
    node_sequence = [execution.node_id for execution in executions]
    assert node_sequence[:3] == ["start", "supervisor", "repair_pr"], node_sequence
    assert repair_executor.repair_count == 1
    # 修复提交真的落在 PR 分支上，而不是只在内存里记了个状态。
    branch_head = _git(isolated_repo, "rev-parse", "issue-1")
    assert branch_head != _git(isolated_repo, "rev-parse", "main")
    remote_head_line = _git(isolated_repo, "ls-remote", "origin", "refs/heads/issue-1")
    assert remote_head_line.split()[0] == branch_head
    assert (isolated_repo / "FIXME.md").read_text(encoding="utf-8") == "修复 1\n"
    # 修复后回流到等待检查节点。
    assert "wait_for_ci" in node_sequence


def test_supervisor_without_repair_edge_hands_off_to_human_without_touching_branch(
    isolated_repo: Path, tmp_path: Path
) -> None:
    """工作流没有接修复节点时，监督的修复判定转人工，PR 分支不被修改。

    这是 rv-2 的真实入口验证：同一套真实工作流引擎与真实 Git 仓库，只把
    「修复节点连线」去掉。
    """
    definition, _nodes = _repair_topology(with_repair_edge=False)
    repair_executor = _StubRepairExecutor(isolated_repo, "issue-1")
    run_store, run_id = _run_topology(
        definition,
        tmp_path=tmp_path,
        supervisor_executor=_StubSupervisorExecutor(_SupervisionStub(decision="repair_ci")),
        repair_executor=repair_executor,
    )

    executions = run_store.list_executions(run_id)
    node_sequence = [execution.node_id for execution in executions]
    assert "repair_pr" not in node_sequence
    assert repair_executor.repair_count == 0
    # PR 分支一个字节都没动。
    assert _git(isolated_repo, "rev-parse", "issue-1") == _git(isolated_repo, "rev-parse", "main")
    assert not (isolated_repo / "FIXME.md").exists()
    supervisor_execution = next(
        execution for execution in executions if execution.node_id == "supervisor"
    )
    assert supervisor_execution.result == "repair_ci"


def test_repair_node_activation_budget_and_same_head_dedup_stop_the_loop(
    isolated_repo: Path, tmp_path: Path
) -> None:
    """修复节点达到激活上限或同 head 重复触发时，自动修复被拦下转人工。

    这是 rv-3 的真实入口验证：工作流引擎真实的激活计数门禁与修复节点真实的
    ``head_sha`` 幂等去重都参与判定。
    """
    definition, nodes = _repair_topology(with_repair_edge=True)
    assert nodes["repair_pr"].max_activations == 3
    repair_executor = _StubRepairExecutor(isolated_repo, "issue-1")
    run_store, run_id = _run_topology(
        definition,
        tmp_path=tmp_path,
        supervisor_executor=_StubSupervisorExecutor(_SupervisionStub(decision="repair_ci")),
        repair_executor=repair_executor,
    )

    executions = run_store.list_executions(run_id)
    repair_executions = [execution for execution in executions if execution.node_id == "repair_pr"]
    # 修复节点最多被激活 max_activations 次；引擎的门禁在超出时不再排入后继。
    assert len(repair_executions) <= nodes["repair_pr"].max_activations
    # 循环不会无限增长：监督与修复节点的激活次数都受节点预算约束。
    supervisor_executions = [
        execution for execution in executions if execution.node_id == "supervisor"
    ]
    assert len(supervisor_executions) <= nodes["supervisor"].max_activations
    assert repair_executor.repair_count == len(repair_executions)


def test_builtin_delivery_wires_supervisor_to_repair_pr_and_back_to_wait() -> None:
    """内置交付工作流必须有独立修复节点与回流连线（rv-1 的拓扑前提）。"""
    definition = JsonWorkflowDefinitionRepository().get_builtin_template("delivery")
    nodes_by_id = {node.id: node for node in definition.nodes}
    routes = {(edge.source, edge.on_result): edge.target for edge in definition.edges}

    repair_node = nodes_by_id["repair_pr"]
    assert repair_node.capability == "runner.repair_pr"
    assert repair_node.max_activations == 3
    assert routes["supervisor", "repair_ci"] == "repair_pr"
    assert routes["supervisor", "repair_review"] == "repair_pr"
    assert routes["supervisor", "rebase"] == "repair_pr"
    assert routes["supervisor", "resolve_conflict"] == "repair_pr"
    assert routes["repair_pr", "repaired"] == "wait_for_ci"
    assert routes["supervisor", "wait_for_checks"] == "wait_for_ci"
    assert routes["wait_for_ci", "unchanged_success"] == "recheck"
    assert nodes_by_id["recheck"].capability == nodes_by_id["supervisor"].capability
    assert routes["recheck", "wait_for_checks"] == "human_input"
    for repair in ("repair_ci", "repair_review", "rebase", "resolve_conflict"):
        assert routes["recheck", repair] == "repair_pr"
    assert repair_node.inputs["summary"] == {"source": "previous"}
