"""跨仓依赖放行规则的隔离验证。"""

from dataclasses import replace

import pytest

from backend.core.shared.models.agent_runner import (
    DependencyDeclaration,
    DependencyReference,
    LabelConfig,
    UpstreamDelivery,
)
from backend.core.use_cases.agent_runner_dependencies import (
    build_waiting_comment,
    evaluate_dependencies,
)

_ALPHA = DependencyReference("github.com", "team", "alpha", 17)
_BETA = replace(_ALPHA, repository="beta", condition="accepted")
_DECLARATION = DependencyDeclaration(references=(_ALPHA, _BETA))
_MERGE = UpstreamDelivery(
    reference=_BETA, target_branch="main", merged_into="main", merge_sha="a" * 40
)


class _AuthorizedReader:
    def __init__(self, beta: UpstreamDelivery | None) -> None:
        self.beta = beta

    def read_authorized_delivery(self, reference: DependencyReference) -> UpstreamDelivery | None:
        """模拟已授权的实时读取，两个仓库的同号任务分别返回。"""
        if reference == _ALPHA:
            return replace(_MERGE, reference=_ALPHA)
        return self.beta


@pytest.mark.parametrize(
    "delivery",
    [
        None,
        _MERGE,
        replace(_MERGE, accepted_sha="b" * 40),
        replace(_MERGE, merge_sha="", accepted_sha=""),
        replace(_MERGE, merge_sha="abc", accepted_sha="abc"),
        replace(_MERGE, merged_into="other", accepted_sha=_MERGE.merge_sha),
        replace(_MERGE, reference=_ALPHA, accepted_sha=_MERGE.merge_sha),
    ],
)
def test_missing_or_mismatched_evidence_waits(delivery: UpstreamDelivery | None) -> None:
    verdict = evaluate_dependencies(_DECLARATION, _AuthorizedReader(delivery), LabelConfig())
    assert not verdict.satisfied
    assert len(verdict.blockers) == 1
    comment = build_waiting_comment(verdict, 18, LabelConfig())
    assert "beta" not in comment and "team" not in comment and "Cross-repository" in comment


def test_release_rechecks_acceptance_and_rejects_stack() -> None:
    reader = _AuthorizedReader(replace(_MERGE, accepted_sha=_MERGE.merge_sha))
    assert evaluate_dependencies(_DECLARATION, reader, LabelConfig()).satisfied
    stack = replace(_DECLARATION, sequence="stack")
    assert not evaluate_dependencies(stack, reader, LabelConfig()).satisfied
    reader.beta = _MERGE
    assert not evaluate_dependencies(_DECLARATION, reader, LabelConfig()).satisfied


def test_remote_failure_neither_leaks_nor_releases() -> None:
    calls: list[DependencyReference] = []

    class _LimitedReader:
        def read_authorized_delivery(self, reference: DependencyReference) -> UpstreamDelivery:
            """模拟额度不足。"""
            calls.append(reference)
            raise RuntimeError("private beta")

    verdict = evaluate_dependencies(_DECLARATION, _LimitedReader(), LabelConfig())
    assert not verdict.satisfied
    assert calls == [_ALPHA]
    assert "private" not in build_waiting_comment(verdict, 18, LabelConfig())
