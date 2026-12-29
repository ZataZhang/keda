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


def test_claim_rechecks_live_authorization_and_queue_state() -> None:
    from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
    from backend.core.use_cases.agent_runner_dependencies import format_dependency_marker
    from backend.core.use_cases.agent_runner_workflow import can_claim_cross_repository_issue

    class _QueueReader(_AuthorizedReader):
        def get_issue(self, issue_number: int) -> IssueSummary:
            """返回领取时的最新工单。"""
            assert issue_number == 18
            return current

    config = AppConfig()
    queued = IssueSummary(
        number=18,
        title="downstream",
        url="",
        labels=(config.labels.ready,),
        body=format_dependency_marker(references=(_BETA,)),
    )
    current = queued
    reader = _QueueReader(replace(_MERGE, accepted_sha=_MERGE.merge_sha))
    assert can_claim_cross_repository_issue(queued, reader, config)
    reader.beta = _MERGE
    assert not can_claim_cross_repository_issue(queued, reader, config)
    reader.beta = replace(_MERGE, accepted_sha=_MERGE.merge_sha)
    for current in (
        replace(queued, labels=()),
        replace(queued, labels=(config.labels.ready, "human/taken-over")),
        replace(queued, labels=(config.labels.running, config.labels.ready)),
        replace(queued, state="CLOSED"),
        replace(queued, body=""),
    ):
        assert not can_claim_cross_repository_issue(queued, reader, config)


def test_claim_detects_new_dependency_without_querying_upstream() -> None:
    from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
    from backend.core.use_cases.agent_runner_workflow import can_claim_cross_repository_issue

    plain = IssueSummary(number=19, title="plain", url="", labels=(), body="")
    from backend.core.use_cases.agent_runner_dependencies import format_dependency_marker

    class _LocalReader:
        reads = 0

        def get_issue(self, issue_number: int) -> IssueSummary:
            """只允许回读本仓任务。"""
            assert issue_number == plain.number
            self.reads += 1
            return current

    reader = _LocalReader()
    current = plain
    config = AppConfig()
    assert can_claim_cross_repository_issue(plain, reader, config)
    current = replace(plain, body=format_dependency_marker(references=(_BETA,)))
    assert not can_claim_cross_repository_issue(plain, reader, config)
    assert not can_claim_cross_repository_issue(plain, reader, config, current)
    assert reader.reads == 2


def test_blocked_claim_stops_before_posting_bid() -> None:
    from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
    from backend.core.use_cases.agent_runner_dependencies import format_dependency_marker
    from backend.core.use_cases.agent_runner_workflow import claim_blocked_issue

    config = AppConfig()

    class _BlockedReader(_AuthorizedReader):
        def get_issue(self, issue_number: int) -> IssueSummary:
            """解除阻塞时验收已经失效。"""
            return IssueSummary(
                number=issue_number,
                title="blocked",
                url="",
                labels=(config.labels.blocked,),
                body=format_dependency_marker(references=(_BETA,)),
            )

    assert claim_blocked_issue(_BlockedReader(_MERGE), 18, config, "codex") is None
