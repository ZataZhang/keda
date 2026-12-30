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
    parse_dependency_marker,
)

_ALPHA = DependencyReference("github.com", "team", "alpha", 17)
_BETA = replace(_ALPHA, repository="beta", condition="accepted")
_DECLARATION = DependencyDeclaration(references=(_ALPHA, _BETA))
_MERGE = UpstreamDelivery(
    reference=_BETA, dependencies=(), target_branch="main", merged_into="main", merge_sha="a" * 40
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

        def get_issue(self, issue_number: int) -> None:
            """跨仓限流后不应继续消耗同一凭据的本仓额度。"""
            pytest.fail(f"unexpected local read: {issue_number}")

    mixed = replace(_DECLARATION, issue_numbers=(20,))
    verdict = evaluate_dependencies(mixed, _LimitedReader(), LabelConfig())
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
    local = replace(plain, body=format_dependency_marker(issue_numbers=(798,)))
    assert not can_claim_cross_repository_issue(plain, reader, config, local)
    assert not can_claim_cross_repository_issue(local, reader, config, plain)
    edited = replace(local, body=format_dependency_marker(issue_numbers=(800, 801)))
    assert not can_claim_cross_repository_issue(local, reader, config, edited)
    assert can_claim_cross_repository_issue(
        local, reader, config, replace(local, body="说明\n" + local.body)
    )
    assert reader.reads == 2


def test_blocked_claim_stops_before_posting_bid() -> None:
    from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
    from backend.core.use_cases.agent_runner_dependencies import format_dependency_marker
    from backend.core.use_cases.agent_runner_workflow import BlockedClaim, claim_blocked_issue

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

    assert claim_blocked_issue(_BlockedReader(_MERGE), 18, config, BlockedClaim("codex")) is None


def test_unknown_upstream_graph_cannot_release() -> None:
    reader = _AuthorizedReader(replace(_MERGE, accepted_sha=_MERGE.merge_sha, dependencies=None))
    assert not evaluate_dependencies(_DECLARATION, reader, LabelConfig()).satisfied


@pytest.mark.parametrize("reverse", [False, True])
def test_delivery_cycles_and_shared_ancestors(reverse: bool) -> None:
    gamma = replace(_ALPHA, repository="gamma")
    parents = (_BETA, gamma)
    edges = {_ALPHA: parents[::-1] if reverse else parents, gamma: (_BETA,), _BETA: ()}
    calls: list[DependencyReference] = []

    class Reader:
        def read_authorized_delivery(self, reference: DependencyReference) -> UpstreamDelivery:
            """按任务返回已授权的依赖快照。"""
            calls.append(reference)
            return replace(
                _MERGE,
                reference=reference,
                dependencies=edges[reference],
                accepted_sha=_MERGE.merge_sha,
            )

    declaration = DependencyDeclaration(references=(_ALPHA,))
    assert evaluate_dependencies(declaration, Reader(), LabelConfig()).satisfied
    assert len(calls) == 3
    for parent in (replace(_ALPHA, repository="ALPHA"), _BETA):
        edges[_BETA] = (parent,)
        assert not evaluate_dependencies(declaration, Reader(), LabelConfig()).satisfied


def test_cached_delivery_must_meet_stronger_condition() -> None:
    reader = _AuthorizedReader(
        replace(
            _MERGE,
            dependencies=(replace(_ALPHA, condition="accepted"),),
            accepted_sha=_MERGE.merge_sha,
        )
    )
    assert not evaluate_dependencies(_DECLARATION, reader, LabelConfig()).satisfied


def test_graph_read_budget_stops_unbounded_chain() -> None:
    calls: list[DependencyReference] = []

    class Reader:
        def read_authorized_delivery(self, reference: DependencyReference) -> UpstreamDelivery:
            """模拟无限延长的上游链。"""
            calls.append(reference)
            parent = replace(reference, issue_number=reference.issue_number + 1)
            return replace(_MERGE, reference=reference, dependencies=(parent,))

    assert not evaluate_dependencies(_DECLARATION, Reader(), LabelConfig()).satisfied
    assert len(calls) == 32


@pytest.mark.parametrize(
    "marker",
    [
        "<!-- kc:depends-on #1 <https://github.com/team/alpha/issues/17> -->",
        "<!-- kc:depends-on https://github.com/team/alpha/issues/17",
        "<!-- kc:depends-on https://github.com/team/alpha/issues/17\n<!-- kc:depends-on #1 -->",
    ],
)
def test_broken_cross_repository_marker_never_releases(marker: str) -> None:
    declaration = parse_dependency_marker(marker)
    assert declaration is not None and declaration.has_unsupported_references
    assert not evaluate_dependencies(declaration, _AuthorizedReader(None), LabelConfig()).satisfied


def test_dependency_marker_ends_before_unrelated_html() -> None:
    body = "<!-- kc:depends-on #1 -->\n<!-- see <https://github.com/team/alpha/issues/17> -->"
    assert parse_dependency_marker(body) == DependencyDeclaration(issue_numbers=(1,))
