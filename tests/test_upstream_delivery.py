"""跨仓授权快照的回归测试。"""

from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import LabelConfig
from backend.core.use_cases.upstream_delivery import (
    cli_references,
    protect_publication,
    recheck_publication,
    validate_sources,
    verified_delivery_graph,
)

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


class _ReleasedSource(_Source):
    def pin_delivery_tag(self, node_id, tag, commit_sha):
        return True

    def __init__(self):
        super().__init__()
        self.node["versionRef"] = {"target": {"__typename": "Commit", "oid": _SHA}}
        self.node["release"] = {
            "tagName": "v2.1.0",
            "isDraft": False,
            "isPrerelease": False,
            "tag": {"target": {"oid": _SHA}},
        }

    def delivery_snapshot(self, node_id, number, tag="", *, tag_only=False):
        assert (node_id, number, tag) == ("A", 17, "v2.1.0")
        return self.node


@pytest.mark.parametrize("field", ["isDraft", "isPrerelease"])
def test_released_tag_missing_publication_state_fails_closed(field):
    client = _ReleasedSource()
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    del client.node["release"][field]

    assert not verified_delivery_graph(refs, client)


@pytest.mark.parametrize("release_sha", ["z" * 40, "1" * 39, "1" * 41])
def test_released_tag_requires_well_formed_git_object_id(release_sha):
    client = _ReleasedSource()
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    client.node["versionRef"]["target"]["oid"] = release_sha
    client.node["release"]["tag"]["target"]["oid"] = release_sha

    assert not verified_delivery_graph(refs, client)


@pytest.mark.parametrize("fault", ["draft", "prerelease", "moved"])
def test_released_tag_requires_final_published_merge_commit(fault):
    client = _ReleasedSource()
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    assert verified_delivery_graph(refs, client)
    release = client.node["release"]
    if fault == "draft":
        release["isDraft"] = True
    elif fault == "prerelease":
        release["isPrerelease"] = True
    else:
        release["tag"]["target"]["oid"] = "2" * 40
    assert not verified_delivery_graph(refs, client)


@pytest.mark.parametrize("kind", ["Tag", "Tree", "Blob", None])
def test_release_requires_resolved_commit(kind):
    client = _ReleasedSource()
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    client.node["versionRef"]["target"]["__typename"] = kind
    assert not verified_delivery_graph(refs, client)


def test_release_pin_survives_client_replacement(tmp_path, monkeypatch):
    from backend.infrastructure import github_delivery

    monkeypatch.setattr(
        github_delivery, "resolve_registry_config_toml_path", lambda: tmp_path / "config.toml"
    )
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    for commit_sha, expected in [(_SHA, True), ("2" * 40, False), (_SHA, True)]:
        client = _ReleasedSource()
        client.pin_delivery_tag = github_delivery.GitHubDeliveryReader().pin_delivery_tag
        client.pr["mergeCommit"]["oid"] = commit_sha
        client.node["release"]["tag"]["target"]["oid"] = commit_sha
        client.node["versionRef"]["target"]["oid"] = commit_sha
        assert verified_delivery_graph(refs, client) is expected

    reader = github_delivery.GitHubDeliveryReader()
    assert reader.pin_delivery_tag("B", "v2.1.0", "2" * 40)
    assert reader.pin_delivery_tag("A", "v2.1.1", "2" * 40)


def test_release_requires_independent_tag_reference():
    client = _ReleasedSource()
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    del client.node["versionRef"]
    assert not verified_delivery_graph(refs, client)


def test_released_tag_recursively_resolves_annotated_tag_objects():
    client = _ReleasedSource()
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0)",))
    client.node["release"]["tag"]["target"]["oid"] = "2" * 40
    client.node["versionRef"]["target"] = {
        "__typename": "Tag",
        "oid": "2" * 40,
        "target": {
            "__typename": "Tag",
            "oid": "3" * 40,
            "target": {"__typename": "Commit", "oid": _SHA},
        },
    }

    assert verified_delivery_graph(refs, client)
    client.node["versionRef"]["target"]["target"]["target"]["oid"] = "4" * 40
    assert not verified_delivery_graph(refs, client)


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


def test_new_gate_added_during_run_blocks_publication():
    client = _Source()
    original = SimpleNamespace(number=41, body="No dependencies")
    client.get_issue = lambda n: SimpleNamespace(body=f"<!-- kc:depends-on {_PUBLIC} -->")
    with pytest.raises(RuntimeError, match="paused"):
        recheck_publication(original, client, LabelConfig())


@pytest.mark.parametrize("token", [_PUBLIC, "restricted:" + "b" * 32])
def test_nested_reference_removed_without_touching_notes(token):
    from backend.core.shared.models.agent_runner import DeliveryDependencyDeclaration
    from backend.core.use_cases.agent_runner_dependencies import parse_delivery_dependencies
    from backend.core.use_cases.delivery_dependency_edit import replace_delivery_fields

    prd = f"## Delivery Dependencies\n- Depends on tasks/issues:\n  - {token} condition=accepted\n- Notes: keep me\n"
    assert parse_delivery_dependencies(prd).references == cli_references(
        (token + " condition=accepted",)
    )
    updated = replace_delivery_fields(prd, DeliveryDependencyDeclaration(), allow_removal=True)
    assert not parse_delivery_dependencies(updated).references
    assert token not in updated and "Notes: keep me" in updated


def test_double_edit_never_grants_ready_to_unqueued_prompt(tmp_path):
    from backend.core.shared.models.agent_runner import DependencyDeclaration
    from backend.core.use_cases.issue_dependency_update import (
        IssueDependencyUpdate,
        update_issue_dependencies,
    )
    from backend.infrastructure.process_runner import SubprocessRunner
    from tests.test_issue_dependency_update import _context
    from tests.test_issue_prd_publication import _StatefulGitHubClient

    source = _Source()
    source.issue["closed"] = False
    client = _StatefulGitHubClient()
    client._issue_labels[199] = ()
    client._issue_get_bodies[199] = "No PRD"
    client.delivery_sources = source.delivery_sources
    client.delivery_snapshot = source.delivery_snapshot
    request = IssueDependencyUpdate(
        _context(tmp_path), 199, DependencyDeclaration(references=cli_references((_PUBLIC,)))
    )
    for _ in range(2):
        update_issue_dependencies(request, client, SubprocessRunner())
        assert set(client.get_issue(199).labels) == {"agent/waiting"}
    source.issue["closed"] = True
    update_issue_dependencies(request, client, SubprocessRunner())
    assert "agent/ready" not in client.get_issue(199).labels


def test_tag_source_and_local_build_mapping():
    """纯标签无需 Release，异构建只接受精确的本机映射。"""
    client = _ReleasedSource()
    del client.node["release"]
    refs = cli_references((_PUBLIC + " released(tag=v2.1.0,source=tag)",))
    assert verified_delivery_graph(refs, client)
    assert not verified_delivery_graph(cli_references((_PUBLIC + " released(tag=v2.1.0)",)), client)
    client.node["versionRef"]["target"]["oid"] = "b" * 40
    assert not verified_delivery_graph(refs, client)
    client.source["builds"] = {"v2.1.0": {"merge": _SHA, "commit": "b" * 40}}
    assert verified_delivery_graph(refs, client)
    client.pr["mergeCommit"]["oid"] = "c" * 40
    assert not verified_delivery_graph(refs, client)


def _deployment():
    import time
    from backend.core.shared.models.readiness import ProbeObservation

    client = _ReleasedSource()
    client.source.update(
        environments={
            "stage": {
                "url": "https://stage.example/v",
                "address": "192.0.2.1",
                "service": "api",
                "field": "instances",
            }
        },
        checks={
            "schema": {
                "url": "https://stage.example/schema",
                "address": "192.0.2.1",
                "field": "schema",
            }
        },
    )
    replica = {
        "environment": "stage",
        "service": "api",
        "version": "v2.1.0",
        "repository_id": "A",
        "commit": _SHA,
    }
    responses = {"instances": [replica, replica.copy()], "schema": 2}
    calls = []

    def read(request):
        field = request.policy["field"]
        calls.append(field)
        return ProbeObservation(time.time(), time.time() + 60, responses[field])

    client.read_delivery_probe = read
    return client, responses, calls


_COMBINED = " condition=accepted released(tag=v2.1.0) deployed(environment=stage,version=v2.1.0) custom(name=schema,expected=2)"


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("environment", "prod"),
        ("service", "web"),
        ("repository_id", "B"),
        ("commit", "e" * 40),
        ("version", "v1.9.0"),
    ],
)
def test_every_replica_must_match_before_custom_check(field, wrong):
    client, responses, calls = _deployment()
    refs = cli_references((_PUBLIC + _COMBINED,))
    responses["instances"][1][field] = wrong
    assert not verified_delivery_graph(refs, client)
    assert calls == ["instances"]
    responses["instances"].pop()
    assert verified_delivery_graph(refs, client)
    responses["instances"].clear()
    assert not verified_delivery_graph(refs, client)


def test_named_check_is_authorized_before_access_and_rechecked_at_publish():
    client, responses, calls = _deployment()
    from backend.core.use_cases.agent_runner_dependencies import format_dependency_marker

    refs = cli_references((_PUBLIC + _COMBINED,))
    unregistered = cli_references((_PUBLIC + _COMBINED.replace("schema", "unknown"),))
    with pytest.raises(ValueError, match="not authorized"):
        validate_sources(client, unregistered)
    assert not verified_delivery_graph(unregistered, client)
    assert not calls
    issue = SimpleNamespace(
        number=41, title="Downstream", state="OPEN", body=format_dependency_marker(references=refs)
    )
    client.get_issue = lambda number: issue
    recheck_publication(issue, client, LabelConfig())
    responses["schema"] = True
    with pytest.raises(RuntimeError, match="paused"):
        recheck_publication(issue, client, LabelConfig())
    assert calls == ["instances", "schema"] * 2
    client.comment["body"] = "/kc-revoke " + _SHA
    assert not verified_delivery_graph(refs, client)
    assert len(calls) == 4


def test_opaque_alias_and_mixed_prd_cannot_drop_probes():
    from backend.core.use_cases.agent_runner_dependencies import (
        format_dependency_marker,
        parse_dependency_marker,
        parse_delivery_dependencies,
    )
    from backend.core.use_cases.delivery_dependency_edit import replace_delivery_fields

    alias = "restricted:" + "b" * 32
    refs = cli_references((alias + _COMBINED, _PUBLIC))
    marker = format_dependency_marker(issue_numbers=(27,), references=refs)
    parsed = parse_dependency_marker(marker)
    assert parsed.references == refs and not parsed.has_unsupported_references
    assert "delivery-v1 #0" in marker and "condition=readiness-v1" in marker
    assert parse_dependency_marker(marker.replace(_COMBINED, "")).has_unsupported_references
    raw = (
        "## Delivery Dependencies\n- Depends on tasks/issues: #27, "
        + alias
        + _COMBINED
        + ", "
        + _PUBLIC
        + "\n- Gate type: hard\n- Sequence: via-main\n"
    )
    declared = parse_delivery_dependencies(raw)
    assert declared.references == refs and declared.depends_on_issues == (27,)
    assert parse_delivery_dependencies(replace_delivery_fields(raw, declared)) == declared


@pytest.mark.parametrize(
    "invalid",
    [
        "released(tag=v1) deployed(environment=stage,version=v2)",
        "custom(name=raw,expected=https://example.org)",
        "custom(name=raw,expected=2) custom(name=raw,expected=3)",
        "deployed(environment=stage,version=v1) shell(cmd=ignore)",
        "released(tag=v1) condition=merged",
    ],
)
def test_conflicting_or_unknown_conditions_block(invalid):
    with pytest.raises(ValueError):
        cli_references((_PUBLIC + " " + invalid,))


def test_public_wait_projection_hides_unselected_fields():
    from backend.core.use_cases.upstream_delivery import _snapshot
    from backend.core.use_cases.delivery_readiness import DeliveryRead

    client, responses, _ = _deployment()
    responses["instances"][0]["version"] = "v1.0"
    refs = cli_references((_PUBLIC + _COMBINED,))
    reason = _snapshot(refs[0], client, client.delivery_sources(), DeliveryRead()).waiting_reason
    assert "期望 v2.1.0" in reason and "混合版本" in reason and "下次检查" in reason
    responses["instances"][0]["version"] = "private-value"
    assert (
        "private-value"
        not in _snapshot(refs[0], client, client.delivery_sources(), DeliveryRead()).waiting_reason
    )


@pytest.mark.parametrize("local", [False, True])
def test_slow_later_dependency_expiring_first_observation(monkeypatch, local):
    """另一个跨仓或本仓查询完成时，首条远端记录可能已经过期。"""
    from backend.core.shared.models.agent_runner import DependencyDeclaration
    from backend.core.shared.models.readiness import ProbeObservation
    from backend.core.use_cases import delivery_readiness
    from backend.core.use_cases.agent_runner_dependencies import evaluate_dependencies

    now = [100.0]
    monkeypatch.setattr(delivery_readiness, "time", SimpleNamespace(time=lambda: now[0]))
    client, _, _ = _deployment()

    def snapshot(node, number):
        return {**client.node, "issue": {**client.issue, "number": number}}

    def probe(request):
        start = now[0]
        now[0] += 0.75
        return ProbeObservation(start, start + 1, 2)

    def issue(number):
        now[0] += 0.75
        return SimpleNamespace(state="CLOSED", labels=())

    client.delivery_snapshot = snapshot
    client.read_delivery_probe = probe
    client.get_issue = issue
    edge = _PUBLIC + " custom(name=schema,expected=2)"
    refs = (
        cli_references((edge,)) if local else cli_references((edge, edge.replace("/17 ", "/18 ")))
    )
    declaration = DependencyDeclaration(references=refs, issue_numbers=(19,) if local else ())
    assert not evaluate_dependencies(declaration, client, LabelConfig()).satisfied
    assert now[0] == 101.5
    assert verified_delivery_graph(refs[:1], client)


def test_graphql_tag_only_follows_truncated_tag_chain_by_oid():
    """查询纯标签时不要求 Release，深层标签按照已知对象继续解引用。"""
    from backend.infrastructure.github_delivery import GitHubDeliveryReader

    reader = GitHubDeliveryReader()
    chain = ["a" * 40, "b" * 40]

    def query(query_text, variables):
        if "ref" in variables:
            assert not variables["published"] and variables["tagged"]
            return {"id": "A", "versionRef": {"target": {"__typename": "Tag", "oid": chain[0]}}}
        oid = chain.pop(0)
        assert variables == {"id": "A", "oid": oid}
        target = (
            {"__typename": "Tag", "oid": chain[0]}
            if chain
            else {"__typename": "Commit", "oid": _SHA}
        )
        return {"id": "A", "object": {"oid": oid, "target": target}}

    reader._delivery_query = query
    snapshot = reader.delivery_snapshot("A", 17, "v2.1.0", tag_only=True)
    assert snapshot["versionRef"]["target"]["target"]["target"]["oid"] == _SHA
    assert not chain
