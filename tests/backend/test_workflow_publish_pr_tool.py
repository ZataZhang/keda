"""工作流 Draft PR 能力的工具契约。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import GeneratedPrContent
from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowNode,
    WorkflowNodeKind,
)
from backend.core.use_cases.workflow_execution import WorkflowExecutionOutcome
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.engines.agent_runner import workflow_capability_executors as executors
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.engines.agent_runner.workflow_capability_executors import WorkflowCapabilityAdapter


def test_publish_pr_passes_upstream_content_and_disables_generator(
    tmp_path: Path, monkeypatch
) -> None:
    """发布工具只转交上游正文，并显式禁用内容生成器。"""
    issue = SimpleNamespace(number=474, title="Draft PR feature")
    runtime = SimpleNamespace(
        repository_root=tmp_path,
        repository_id="example/repo",
        config=SimpleNamespace(),
        issue=issue,
        github_client=object(),
        process_runner=object(),
    )
    adapter = WorkflowCapabilityAdapter("runner.publish_pr", runtime)
    monkeypatch.setattr(adapter, "_worktree", lambda: tmp_path)
    monkeypatch.setattr(executors, "push_changes", lambda *_args, **_kwargs: "issue-474")
    captured: dict[str, object] = {}

    def create_draft_pr(*_args, **kwargs):
        captured.update(kwargs)
        return "issue-474", "https://github.com/example/repo/pull/1"

    monkeypatch.setattr(executors, "create_draft_pr", create_draft_pr)
    context = SimpleNamespace(
        inputs={
            "pr_content": {
                "title": "Human-readable title",
                "body": "Closes #474\n\nReadable summary.",
            }
        },
        run=SimpleNamespace(frozen_definition=SimpleNamespace(nodes=())),
        execution_history=(),
    )

    outcome = adapter._publish_pull_request(context)

    assert outcome == WorkflowExecutionOutcome(
        result="created",
        outputs={
            "pr_url": "https://github.com/example/repo/pull/1",
            "builder_agent": None,
            "pr_number": 1,
        },
    )
    assert captured["content_generator"] is None
    assert captured["prepared_content"] == GeneratedPrContent(
        title="Human-readable title",
        body="Closes #474\n\nReadable summary.",
        source="workflow",
    )


def test_workflow_catalog_has_one_draft_pr_publication_capability() -> None:
    """Draft PR 只能由 publish_pr 发布，内容输出不再声明 draft_pr。"""
    catalog = workflow_capability_catalog()
    assert "pr_content" in catalog["runner.publish_pr"].inputs
    content_output_targets = catalog["runner.content_output"].parameters["target"]["enum"]
    assert "draft_pr" not in content_output_targets

    unsupported_definition = WorkflowDefinition(
        id="unsupported-draft-pr-output",
        revision="1",
        trigger="issue",
        nodes=(
            WorkflowNode(
                id="write-pr",
                name="Write Draft PR",
                kind=WorkflowNodeKind.TOOL,
                capability="runner.content_output",
                inputs={"issue_number": {"source": "trigger"}, "content": "body"},
                parameters={"target": "draft_pr"},
            ),
        ),
    )
    with pytest.raises(WorkflowDefinitionError):
        validate_workflow_definition(unsupported_definition, catalog)
