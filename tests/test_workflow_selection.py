"""工作流来源优先级与标签授权的核心契约。"""

from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowNode, WorkflowNodeKind
from backend.core.use_cases.workflow_selection import resolve_issue_workflow


class _Definitions:
    def validate(self, _repository_root: Path, workflow_id: str) -> WorkflowDefinition:
        return WorkflowDefinition(
            id=workflow_id,
            revision="rev-1",
            trigger="issue",
            nodes=(
                WorkflowNode(
                    id="claim",
                    name="认领",
                    kind=WorkflowNodeKind.TOOL,
                    capability="runner.claim",
                    inputs={"issue_number": {"source": "trigger", "path": "issue_number"}},
                ),
            ),
        )


class _GitHub:
    def __init__(self, actor_permission: tuple[str, str] | None = ("maintainer", "write")) -> None:
        self.actor_permission = actor_permission
        self.calls: list[tuple[int, str]] = []

    def get_issue_label_actor_permission(
        self, issue_number: int, label_name: str
    ) -> tuple[str, str] | None:
        self.calls.append((issue_number, label_name))
        return self.actor_permission


def _issue(*labels: str, body: str = "") -> IssueSummary:
    return IssueSummary(
        number=17,
        title="测试",
        url="https://github.com/example/repo/issues/17",
        body=body,
        labels=labels,
    )


def test_repository_default_is_used_when_no_issue_override_exists(tmp_path: Path) -> None:
    github = _GitHub()
    selection = resolve_issue_workflow(
        repository_root=tmp_path,
        config=AppConfig(default_workflow_id="standard"),
        issue=_issue(body='<!-- kc:workflow id="fast-fix" -->'),
        github_client=github,  # type: ignore[arg-type]
        definition_service=_Definitions(),  # type: ignore[arg-type]
    )

    assert selection is not None
    assert (selection.definition.id, selection.source) == ("standard", "repository_default")
    assert github.calls == []


def test_authorized_issue_label_overrides_repository_default(tmp_path: Path) -> None:
    github = _GitHub(("maintainer", "maintain"))
    selection = resolve_issue_workflow(
        repository_root=tmp_path,
        config=AppConfig(default_workflow_id="standard"),
        issue=_issue("kc:workflow/fast-fix"),
        github_client=github,  # type: ignore[arg-type]
        definition_service=_Definitions(),  # type: ignore[arg-type]
    )

    assert selection is not None
    assert (selection.definition.id, selection.source) == ("fast-fix", "issue_label")
    assert github.calls == [(17, "kc:workflow/fast-fix")]


@pytest.mark.parametrize(
    ("labels", "actor_permission", "message"),
    [
        (("kc:workflow/fast-fix", "kc:workflow/secure"), ("maintainer", "write"), "多个"),
        (("kc:workflow/fast-fix",), None, "无法核实"),
        (("kc:workflow/fast-fix",), ("external", "read"), "写权限"),
    ],
)
def test_unsafe_or_conflicting_issue_override_fails_closed(
    tmp_path: Path,
    labels: tuple[str, ...],
    actor_permission: tuple[str, str] | None,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        resolve_issue_workflow(
            repository_root=tmp_path,
            config=AppConfig(default_workflow_id="standard"),
            issue=_issue(*labels),
            github_client=_GitHub(actor_permission),  # type: ignore[arg-type]
            definition_service=_Definitions(),  # type: ignore[arg-type]
        )


def test_unconfigured_delivery_is_read_only_and_does_not_resolve_a_shadow(tmp_path: Path) -> None:
    """默认模板不写工作区，仓库同名文件也不能覆盖随包定义。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service

    service = create_workflow_definition_service()
    for shadow in (False, True):
        if shadow:
            path = tmp_path / ".kedacode/workflows/delivery.json"
            path.parent.mkdir(parents=True)
            path.write_text("invalid", encoding="utf-8")
        selected = resolve_issue_workflow(
            repository_root=tmp_path,
            config=AppConfig(),
            issue=_issue(),
            github_client=_GitHub(),  # type: ignore[arg-type]
            definition_service=service,
        )
        assert selected.source == "builtin_default"
        assert selected.definition.id == "delivery"
        assert selected.definition.nodes[0].capability == "delivery.claim"
        assert selected.definition.revision != "builtin-v1"
        if not shadow:
            assert not list(tmp_path.iterdir())


def test_prd_target_and_manual_selection_use_distinct_sources(tmp_path: Path) -> None:
    """显式流程与 PRD 入口不继承队列覆盖。"""
    from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service

    for prd_target, expected in [(True, "builtin_default"), (False, "manual")]:
        github = _GitHub(None)
        selection = resolve_issue_workflow(
            repository_root=tmp_path,
            config=AppConfig(default_workflow_id="missing"),
            issue=_issue("kc:workflow/other"),
            github_client=github,  # type: ignore[arg-type]
            definition_service=create_workflow_definition_service(),
            manual_id=None if prd_target else "delivery",
            prd_target=prd_target,
        )
        assert selection.source == expected
        assert selection.definition.id == "delivery"
        assert not github.calls
