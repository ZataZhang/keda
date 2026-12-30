"""跨仓授权快照的回归测试。"""

from types import SimpleNamespace

import pytest

from backend.core.use_cases.upstream_delivery import (
    cli_references,
    verified_delivery_graph,
    protect_publication,
    validate_sources,
    recheck_publication,
)
from backend.core.shared.models.agent_runner import LabelConfig

_PUBLIC = "https://github.com/org/source/issues/17"
_SHA = "1" * 40


class _Source:
    def __init__(self):
        self.source = dict(
            consumer="app",
            repo_id="source",
            node_id="A",
            slug="org/source",
            base="main",
            reviewers=["human"],
        )
        self.pr = dict(
            merged=True,
            baseRefName="main",
            baseRepository={"id": "A"},
            mergeCommit={"oid": _SHA},
            mergedAt="2026-01-01T00:00:00Z",
        )
        self.comment = dict(
            author={"id": "human"},
            lastEditedAt=None,
            createdAt="2026-01-02T00:00:00Z",
            body="/kc-accept " + _SHA,
        )
        self.issue = dict(
            number=17,
            closed=True,
            body="",
            closedAt=self.pr["mergedAt"],
            stateReason="COMPLETED",
            closedByPullRequestsReferences=dict(pageInfo={"hasNextPage": False}, nodes=[self.pr]),
            comments={"nodes": [self.comment]},
        )
        self.node = dict(
            id="A",
            nameWithOwner="org/source",
            visibility="PUBLIC",
            viewerPermission="READ",
            issue=self.issue,
        )

    def delivery_sources(self):
        """返回可信绑定。"""
        return [self.source]

    def delivery_snapshot(self, node_id, number):
        """检查查询身份。"""
        assert (node_id, number) == ("A", 17)
        return self.node


@pytest.mark.parametrize(
    "fault",
    [
        "reopen",
        "not_planned",
        "alias",
        "node",
        "private",
        "branch",
        "ambiguous",
        "cursor",
        "cyclic",
        "permission",
    ],
)
def test_merge_fails_closed(fault):
    client = _Source()
    refs = cli_references((_PUBLIC,))
    assert verified_delivery_graph(refs, client)
    if fault == "reopen":
        client.issue["closed"] = False
    if fault == "not_planned":
        client.issue["stateReason"] = "NOT_PLANNED"
    if fault == "alias":
        client.source["alias"] = "b" * 32
    if fault == "node":
        client.node["id"] = "X"
    if fault == "private":
        client.node["visibility"] = "PRIVATE"
    if fault == "branch":
        client.pr["baseRefName"] = "next"
    if fault == "ambiguous":
        client.issue["closedByPullRequestsReferences"]["nodes"].append(client.pr)
    if fault == "cursor":
        client.issue["closedByPullRequestsReferences"]["pageInfo"]["hasNextPage"] = True
    if fault == "cyclic":
        client.issue["body"] = "<!-- kc:depends-on #17 -->"
    if fault == "permission":
        client.node["viewerPermission"] = None
    assert not verified_delivery_graph(refs, client)


@pytest.mark.parametrize(
    "replacement",
    [
        {"author": {"id": "bot"}},
        {"lastEditedAt": "edited"},
        {"createdAt": "2025"},
        {"body": "/kc-accept " + "b" * 40},
        {"body": "/kc-revoke " + _SHA},
    ],
)
def test_acceptance_bound_to_trusted_user_and_merge(replacement):
    client = _Source()
    refs = cli_references((_PUBLIC + " condition=accepted",))
    assert verified_delivery_graph(refs, client)
    client.comment.update(replacement)
    assert not verified_delivery_graph(refs, client)
    assert verified_delivery_graph(cli_references((_PUBLIC,)), client)


def test_private_sources_require_opaque_binding_and_no_disclosure(tmp_path):
    client = _Source()
    client.node["visibility"] = "PRIVATE"
    client.source.update(alias="b" * 32, issue=17, private_terms=["blind-title"])
    with pytest.raises(ValueError, match="not authorized"):
        validate_sources(client, cli_references((_PUBLIC,)))
    refs = cli_references(("restricted:" + "b" * 32,))
    assert verified_delivery_graph(refs, client)
    attachment = tmp_path / "notes.md"
    attachment.write_text("blind-title", encoding="utf-8")
    with pytest.raises(ValueError, match="Restricted"):
        protect_publication(client, ("sample",), (attachment,))
    client.source.clear()
    assert not verified_delivery_graph(refs, client)


def test_final_publication_rechecks_after_claim():
    client = _Source()
    issue = SimpleNamespace(
        number=41,
        state="OPEN",
        title="Downstream",
        body=f"<!-- kc:depends-on {_PUBLIC} condition=accepted -->",
    )
    client.get_issue = lambda n: issue
    recheck_publication(issue, client, LabelConfig())
    client.comment.update(body="/kc-revoke " + _SHA)
    with pytest.raises(RuntimeError, match="paused"):
        recheck_publication(issue, client, LabelConfig())
