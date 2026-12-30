"""Tests for agent_runner_dependencies module."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    DeliveryDependencyDeclaration,
    DependencyBlocker,
    DependencyDeclaration,
    DependencyReference,
    DependencyVerdict,
    IssueSummary,
    LabelConfig,
    UpstreamDelivery,
)
from backend.core.use_cases.agent_runner_dependencies import (
    _canonical_blockers_hash,
    _delivery_dependencies_section_texts,
    build_waiting_comment,
    clear_dependency_waiting,
    evaluate_dependencies,
    format_dependency_marker,
    format_dependency_wait_marker,
    mark_dependency_waiting,
    parse_delivery_dependencies,
    parse_dependency_marker,
    parse_latest_dependency_wait_marker,
)
from backend.core.use_cases.create_issue_from_prd import _resolve_dependencies

TWO_LEVEL_HARD_VIA_MAIN_PRD_TEXT = (
    "## 8. Delivery Dependencies\n"
    "\n"
    "### Delivery Dependencies\n"
    "\n"
    "- Depends on tasks/issues:\n"
    "  - tasks/archive/P1-FEAT-20261019-140531-m13-golden-eval-baseline.md\n"
    "- Gate type: hard\n"
    "- Sequence: via-main\n"
    "- Notes: 前置基线已归档，后续工作在主线基础上继续。\n"
)


# ---------------------------------------------------------------------------
# parse_delivery_dependencies
# ---------------------------------------------------------------------------


class TestParseDeliveryDependencies:
    def test_empty_prd_returns_none(self) -> None:
        result = parse_delivery_dependencies("# PRD: Foo\n\nSome text.")
        assert result == DeliveryDependencyDeclaration()

    def test_parses_all_fields(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues: #42, 43
- Gate type: hard
- Notes: wait for upstream
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.depends_on_issues == (42, 43)
        assert result.depends_on_prds == ()
        assert result.gate_type == "hard"
        assert result.notes == "wait for upstream"

    def test_parses_markdown_list_fields(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues:
  - #42
  - 43
  - tasks/pending/P2-FEAT-20260527-190923-prd-from-issue.md
- Gate type: hard
- Notes:
  - wait for upstream
  - publish order matters
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.depends_on_issues == (42, 43)
        assert result.depends_on_prds == (
            "tasks/pending/P2-FEAT-20260527-190923-prd-from-issue.md",
        )
        assert result.gate_type == "hard"
        assert result.notes == "wait for upstream publish order matters"

    def test_parses_mixed_local_and_repository_qualified_issue_references(self) -> None:
        """结构化 PRD 字段保留本仓编号及每条跨仓 URL 的放行条件。"""
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues: #17, https://github.com/acme/alpha/issues/17 condition=accepted
  - https://github.com/acme/beta/issues/18
- Gate type: hard
"""
        declaration = parse_delivery_dependencies(prd_text)

        assert declaration.depends_on_issues == (17,)
        assert declaration.depends_on_prds == ()
        assert declaration.references == (
            DependencyReference("github.com", "acme", "alpha", 17, "accepted"),
            DependencyReference("github.com", "acme", "beta", 18, "merged"),
        )
        assert declaration.has_unsupported_references is False

    def test_conflicting_conditions_for_same_prd_reference_are_rejected(self) -> None:
        """同一来源不能同时声明 merged 与 accepted。"""
        prd_text = """
## Delivery Dependencies
- Depends on tasks/issues: https://github.com/acme/alpha/issues/17 condition=merged, https://github.com/acme/alpha/issues/17 condition=accepted
"""
        with pytest.raises(ValueError, match="Conflicting release conditions"):
            parse_delivery_dependencies(prd_text)

    def test_malformed_prd_issue_url_is_marked_unsupported(self) -> None:
        """结构化依赖中的无效 GitHub Issue URL 不得变成 PRD 路径。"""
        prd_text = """
## Delivery Dependencies
- Depends on tasks/issues:
  - https://github.com/acme/alpha/issues/not-a-number
"""
        declaration = parse_delivery_dependencies(prd_text)
        assert declaration.has_unsupported_references is True
        assert declaration.depends_on_prds == ()

    def test_none_dependency_values_are_treated_as_empty(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues: none
- Gate type: none
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.depends_on_issues == ()
        assert result.depends_on_prds == ()
        assert result.gate_type == "none"

    def test_legacy_group_field_fails_loudly(self) -> None:
        prd_text = """
## Delivery Dependencies

- Group: my-group
- Depends on tasks/issues: #42
- Gate type: hard
"""
        with pytest.raises(ValueError, match="Task-group dependencies were removed"):
            parse_delivery_dependencies(prd_text)

    def test_legacy_depends_on_groups_field_fails_loudly(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on groups: group-a, group-b
- Gate type: hard
"""
        with pytest.raises(ValueError, match="Task-group dependencies were removed"):
            parse_delivery_dependencies(prd_text)

    def test_prd_filename_references_are_preserved(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues:
  - P2-FEAT-20260527-190923-prd-from-issue
- Gate type: hard
"""
        result = parse_delivery_dependencies(prd_text)

        assert result.depends_on_issues == ()
        assert result.depends_on_prds == ("P2-FEAT-20260527-190923-prd-from-issue",)

    def test_prd_reference_with_code_span_and_note_is_cleaned(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues:
  - `tasks/archive/P1-FEAT-20260611-205725-agent-runner-unified-ops-console.md`（已完成；提供管理终端 shell、仓库 registry、进程/审计模式）
  - `tasks/archive/P1-FEAT-20260614-200054-frontend-prd-backlog.md` (已完成; 提供 `/backlog` 页面)
- Gate type: none
"""
        result = parse_delivery_dependencies(prd_text)

        assert result.depends_on_issues == ()
        assert result.depends_on_prds == (
            "tasks/archive/P1-FEAT-20260611-205725-agent-runner-unified-ops-console.md",
            "tasks/archive/P1-FEAT-20260614-200054-frontend-prd-backlog.md",
        )

    def test_soft_gate(self) -> None:
        prd_text = """
## Delivery Dependencies

- Gate type: soft
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.gate_type == "soft"

    def test_none_gate(self) -> None:
        prd_text = """
## Delivery Dependencies

- Gate type: none
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.gate_type == "none"

    def test_section_ends_at_next_header(self) -> None:
        prd_text = """
## Delivery Dependencies

- Notes: first

## Some Other Section

- Notes: second
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.notes == "first"

    def test_fenced_yaml_block_in_nested_section_is_not_parsed_as_fields(self) -> None:
        """双层标题 + 围栏 YAML 示例的归档 PRD 形状必须回到 gate none，而不是硬失败。"""
        prd_text = (
            "## 8. Delivery Dependencies\n"
            "### Delivery Dependencies\n"
            "```yaml\n"
            "delivery_dependencies:\n"
            "  hard: []\n"
            "  soft:\n"
            "    - prd: P1-FEAT-20261020-011007-agent-availability-and-custom-registry\n"
            "      reason: 可并行\n"
            "  blocks: []\n"
            "```\n"
            "## 9. Acceptance Checklist\n"
        )

        assert parse_delivery_dependencies(prd_text) == DeliveryDependencyDeclaration()

    def test_fenced_example_cannot_trigger_legacy_field(self) -> None:
        """围栏里的旧格式示例不是声明，不能触发 task-group 报错。"""
        prd_text = (
            "## 8. Delivery Dependencies\n\n"
            "```markdown\n"
            "### Delivery Dependencies\n\n"
            "- Group: nightly-cleanup-loop\n"
            "- Depends on groups:\n"
            "  - iar-loop-subystem\n"
            "```\n\n"
            "无硬依赖，可独立开工。\n"
        )

        assert parse_delivery_dependencies(prd_text) == DeliveryDependencyDeclaration()

    def test_fenced_example_does_not_override_unfenced_declaration(self) -> None:
        """小节里真实声明优先：围栏示例中的另一个值既不加依赖也不改 gate。"""
        prd_text = (
            "## 8. Delivery Dependencies\n"
            "- Depends on tasks/issues: #41\n"
            "- Gate type: hard\n"
            "```markdown\n"
            "- Depends on tasks/issues: #99\n"
            "- Gate type: soft\n"
            "- Notes: 示例说明\n"
            "```\n"
        )

        result = parse_delivery_dependencies(prd_text)

        assert result.depends_on_issues == (41,)
        assert result.gate_type == "hard"
        assert result.notes == ""

    def test_fenced_heading_does_not_create_a_second_section(self) -> None:
        """围栏里的假标题不是第二个小节，不能触发多小节丢弃判定。"""
        prd_text = (
            "## Delivery Dependencies\n"
            "- Depends on tasks/issues: none\n"
            "- Gate type: none\n\n"
            "```markdown\n"
            "## Delivery Dependencies\n\n"
            "- Depends on tasks/issues: #42\n"
            "- Gate type: hard\n"
            "```\n"
        )
        declaration = parse_delivery_dependencies(prd_text)

        assert declaration.depends_on_issues == ()
        assert len(_delivery_dependencies_section_texts(prd_text)) == 1

    def test_parses_two_level_hard_via_main_delivery_dependencies(self) -> None:
        """双层标题下的 PRD 路径、hard gate 与主线排序声明可被解析。"""
        result = parse_delivery_dependencies(TWO_LEVEL_HARD_VIA_MAIN_PRD_TEXT)

        assert result.depends_on_issues == ()
        assert result.depends_on_prds == (
            "tasks/archive/P1-FEAT-20261019-140531-m13-golden-eval-baseline.md",
        )
        assert result.gate_type == "hard"
        assert result.sequence == "via-main"

    @pytest.mark.parametrize(
        ("prd_text", "expected"),
        [
            (
                "## Delivery Dependencies\n"
                "- Depends on tasks/issues: #42\n"
                "- Gate type: hard\n"
                "- Sequence: via-main\n",
                DeliveryDependencyDeclaration(
                    depends_on_issues=(42,), gate_type="hard", sequence="via-main"
                ),
            ),
            (
                "## 8. Delivery Dependencies\n"
                "### Delivery Dependencies\n"
                "- Depends on tasks/issues: #43\n"
                "- Gate type: hard\n"
                "- Sequence: stack\n",
                DeliveryDependencyDeclaration(
                    depends_on_issues=(43,), gate_type="hard", sequence="stack"
                ),
            ),
            (
                "## 8. Delivery Dependencies\n"
                "### Delivery Dependencies\n"
                "- Depends on tasks/issues: #44\n"
                "- Gate type: soft\n",
                DeliveryDependencyDeclaration(
                    depends_on_issues=(44,), gate_type="soft", sequence="stack"
                ),
            ),
            (
                "## 8. Delivery Dependencies\n"
                "### Delivery Dependencies\n"
                "- Depends on tasks/issues: none\n"
                "- Gate type: none\n",
                DeliveryDependencyDeclaration(),
            ),
            (
                "##### Delivery Dependencies\n"
                "###### Nested fields\n"
                "- Depends on tasks/issues: #45\n"
                "- Gate type: hard\n"
                "#### Next section\n"
                "- Depends on tasks/issues: #99\n",
                DeliveryDependencyDeclaration(
                    depends_on_issues=(45,), gate_type="hard", sequence="stack"
                ),
            ),
        ],
    )
    def test_parses_delivery_dependency_heading_shapes(
        self, prd_text: str, expected: DeliveryDependencyDeclaration
    ) -> None:
        """单层和双层标题下的门禁类型与 Sequence 均按声明解析。"""
        assert parse_delivery_dependencies(prd_text) == expected

    def test_matches_upstream_shared_delivery_dependency_samples_or_issue_fallback(
        self,
    ) -> None:
        """逐例验证上游共享样例；样例同步前使用稳定的本地回退样例。"""
        repository_root = Path(__file__).resolve().parents[1]
        shared_samples_directory = repository_root / "tests/guards/shared"
        shared_sample_paths = sorted(shared_samples_directory.glob("*delivery*dependenc*.json"))
        if shared_sample_paths:
            sample_cases: list[dict[str, object]] = []
            for shared_sample_path in shared_sample_paths:
                sample_payload = json.loads(shared_sample_path.read_text(encoding="utf-8"))
                if isinstance(sample_payload, dict):
                    sample_cases.extend(sample_payload["cases"])
                else:
                    sample_cases.extend(sample_payload)
        else:
            # TODO: 上游同步 Delivery Dependencies 共享样例后，删除本地回退样例。
            sample_cases = [
                {
                    "name": "two-level-hard-via-main",
                    "prd_fragment": TWO_LEVEL_HARD_VIA_MAIN_PRD_TEXT,
                    "expected": {
                        "depends_on_issues": [],
                        "depends_on_prds": [
                            "tasks/archive/P1-FEAT-20261019-140531-m13-golden-eval-baseline.md"
                        ],
                        "gate_type": "hard",
                        "sequence": "via-main",
                        "notes": "前置基线已归档，后续工作在主线基础上继续。",
                    },
                },
                {
                    "name": "two-level-hard-stack",
                    "prd_fragment": (
                        "## 8. Delivery Dependencies\n### Delivery Dependencies\n"
                        "- Depends on tasks/issues: #42\n- Gate type: hard\n"
                        "- Sequence: stack\n"
                    ),
                    "expected": {
                        "depends_on_issues": [42],
                        "depends_on_prds": [],
                        "gate_type": "hard",
                        "sequence": "stack",
                    },
                },
                {
                    "name": "two-level-soft",
                    "prd_fragment": (
                        "## 8. Delivery Dependencies\n### Delivery Dependencies\n"
                        "- Depends on tasks/issues: #43\n- Gate type: soft\n"
                    ),
                    "expected": {
                        "depends_on_issues": [43],
                        "depends_on_prds": [],
                        "gate_type": "soft",
                        "sequence": "stack",
                    },
                },
                {
                    "name": "two-level-none",
                    "prd_fragment": (
                        "## 8. Delivery Dependencies\n### Delivery Dependencies\n"
                        "- Depends on tasks/issues: none\n- Gate type: none\n"
                    ),
                    "expected": {
                        "depends_on_issues": [],
                        "depends_on_prds": [],
                        "gate_type": "none",
                        "sequence": "via-main",
                    },
                },
            ]

        for sample_case in sample_cases:
            expected_declaration = sample_case["expected"]
            assert isinstance(expected_declaration, dict), sample_case["name"]
            assert parse_delivery_dependencies(sample_case["prd_fragment"]) == (
                DeliveryDependencyDeclaration(
                    depends_on_issues=tuple(expected_declaration["depends_on_issues"]),
                    depends_on_prds=tuple(expected_declaration["depends_on_prds"]),
                    gate_type=expected_declaration["gate_type"],
                    sequence=expected_declaration["sequence"],
                    notes=expected_declaration.get("notes", ""),
                )
            ), sample_case["name"]


# ---------------------------------------------------------------------------
# parse_dependency_marker
# ---------------------------------------------------------------------------


class TestParseDependencyMarker:
    def test_no_marker_returns_none(self) -> None:
        assert parse_dependency_marker("No markers here") is None

    def test_retired_marker_name_returns_none(self) -> None:
        assert parse_dependency_marker("<!-- iar:depends-on #42 -->") is None

    def test_parses_issue_numbers(self) -> None:
        body = "<!-- kc:depends-on #42 #99 -->"
        result = parse_dependency_marker(body)
        assert result == DependencyDeclaration(issue_numbers=(42, 99))

    def test_legacy_group_token_only_returns_none(self) -> None:
        body = "<!-- kc:depends-on group:alpha group:beta -->"
        assert parse_dependency_marker(body) is None

    def test_mixed_marker_ignores_group_tokens(self) -> None:
        body = "<!-- kc:depends-on #7 group:gamma #12 -->"
        result = parse_dependency_marker(body)
        assert result == DependencyDeclaration(issue_numbers=(7, 12))

    def test_multiple_markers(self) -> None:
        body = "<!-- kc:depends-on #1 -->\n<!-- kc:depends-on #2 -->"
        result = parse_dependency_marker(body)
        assert result == DependencyDeclaration(issue_numbers=(1, 2))

    def test_cross_repository_reference_stays_blocked_without_remote_port(self) -> None:
        body = "<!-- kc:depends-on https://github.com/acme/alpha/issues/17 condition=merged -->"
        declaration = parse_dependency_marker(body)
        assert declaration is not None
        assert declaration.references == (
            DependencyReference("github.com", "acme", "alpha", 17, "merged"),
        )

        github_client = FakeGitHubClientForDeps(
            issues={
                17: IssueSummary(
                    number=17,
                    title="same-number local issue",
                    url="https://github.com/current/repo/issues/17",
                    body="",
                    state="closed",
                    labels=(),
                )
            }
        )
        verdict = evaluate_dependencies(declaration, github_client, LabelConfig())
        assert github_client.calls == []
        assert verdict.satisfied is False
        assert verdict.blockers == (
            DependencyBlocker(
                blocker_type="unsupported",
                target="cross-repository dependency",
                current_state="unsupported",
            ),
        )
        waiting_comment = build_waiting_comment(verdict, 24, LabelConfig())
        assert "https://github.com/acme/alpha/issues/17" not in waiting_comment
        assert "cross-repository dependency" in waiting_comment.lower()

    def test_accepted_reference_round_trips_with_repository_identity(self) -> None:
        reference = DependencyReference("github.com", "acme", "alpha", 17, "accepted")
        marker = format_dependency_marker(references=(reference,))
        assert marker == (
            "<!-- kc:depends-on https://github.com/acme/alpha/issues/17 condition=accepted -->"
            "\n<!-- kc:depends-on delivery-v1 #0 -->"
        )
        assert parse_dependency_marker(marker.splitlines()[1]).has_unsupported_references
        declaration = parse_dependency_marker(marker)
        assert declaration is not None
        assert declaration.references == (reference,)
        assert declaration.issue_numbers == ()

    def test_malformed_github_issue_url_is_retained_as_blocking(self) -> None:
        body = "<!-- kc:depends-on https://github.com/acme/alpha/issues/not-a-number -->"
        declaration = parse_dependency_marker(body)
        assert declaration is not None
        assert declaration.has_unsupported_references is True


# ---------------------------------------------------------------------------
# format_dependency_marker
# ---------------------------------------------------------------------------


class TestFormatDependencyMarker:
    def test_empty_returns_empty(self) -> None:
        assert format_dependency_marker() == ""

    def test_issues_only(self) -> None:
        assert format_dependency_marker(issue_numbers=(42,)) == "<!-- kc:depends-on #42 -->"


# ---------------------------------------------------------------------------
# comment deduplication helpers
# ---------------------------------------------------------------------------


class TestCommentDeduplication:
    def test_canonical_blockers_hash_stable(self) -> None:
        b1 = DependencyBlocker("issue", "42", "OPEN")
        b2 = DependencyBlocker("issue", "43", "OPEN")
        h1 = _canonical_blockers_hash((b1, b2))
        h2 = _canonical_blockers_hash((b1, b2))
        assert h1 == h2
        assert len(h1) == 16

    def test_parse_latest_dependency_wait_marker(self) -> None:
        comments = [
            "old\n<!-- kc:dependency-wait blockers=abc123 -->",
            "new\n<!-- kc:dependency-wait blockers=def456 -->",
        ]
        assert parse_latest_dependency_wait_marker(comments) == "def456"

    def test_parse_latest_none(self) -> None:
        assert parse_latest_dependency_wait_marker(["no marker"]) is None


# ---------------------------------------------------------------------------
# evaluate_dependencies
# ---------------------------------------------------------------------------


class FakeGitHubClientForDeps:
    """Minimal fake for dependency evaluation tests."""

    def __init__(
        self,
        issues: dict[int, IssueSummary] | None = None,
        pushed_branches: set[str] | None = None,
    ) -> None:
        self.issues = issues or {}
        self.pushed_branches = pushed_branches or set()
        self.calls: list[dict] = []

    def get_issue(self, issue_number: int) -> IssueSummary:
        self.calls.append({"method": "get_issue", "issue_number": issue_number})
        if issue_number not in self.issues:
            raise RuntimeError(f"Issue #{issue_number} not found")
        return self.issues[issue_number]

    def find_open_pr_by_head(self, branch: str) -> str | None:
        return "https://example.test/pr/1" if branch in self.pushed_branches else None

    def find_merged_pr_by_head(self, branch: str) -> str | None:
        return None


class TestEvaluateDependencies:
    def test_no_dependencies_satisfied(self) -> None:
        client = FakeGitHubClientForDeps()
        decl = DependencyDeclaration()
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is True
        assert verdict.blockers == ()

    def test_issue_dependency_closed(self) -> None:
        client = FakeGitHubClientForDeps(
            issues={
                42: IssueSummary(
                    number=42,
                    title="Done",
                    url="",
                    body="",
                    labels=(),
                    state="CLOSED",
                )
            }
        )
        decl = DependencyDeclaration(issue_numbers=(42,))
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is True

    def test_issue_dependency_open_blocked(self) -> None:
        client = FakeGitHubClientForDeps(
            issues={
                42: IssueSummary(
                    number=42,
                    title="Open",
                    url="",
                    body="",
                    labels=(),
                    state="OPEN",
                )
            }
        )
        decl = DependencyDeclaration(issue_numbers=(42,))
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is False
        assert verdict.blockers == (
            DependencyBlocker(blocker_type="issue", target="42", current_state="OPEN"),
        )

    def test_issue_dependency_unknown_state_blocked(self) -> None:
        client = FakeGitHubClientForDeps()
        decl = DependencyDeclaration(issue_numbers=(404,))
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is False
        assert verdict.blockers[0].current_state == "unknown"

    def test_failed_upstream_detected(self) -> None:
        client = FakeGitHubClientForDeps(
            issues={
                42: IssueSummary(
                    number=42,
                    title="Failed",
                    url="",
                    body="",
                    labels=("agent/failed",),
                    state="OPEN",
                )
            }
        )
        decl = DependencyDeclaration(issue_numbers=(42,))
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.has_failed_or_blocked_upstream is True

    def test_stack_satisfied_when_upstream_branch_pushed(self) -> None:
        client = FakeGitHubClientForDeps(pushed_branches={"issue-42"})
        decl = DependencyDeclaration(issue_numbers=(42,), sequence="stack")
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is True
        assert verdict.blockers == ()

    def test_stack_blocked_when_upstream_branch_not_pushed(self) -> None:
        client = FakeGitHubClientForDeps()
        decl = DependencyDeclaration(issue_numbers=(42,), sequence="stack")
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is False
        assert verdict.blockers == (
            DependencyBlocker(
                blocker_type="branch",
                target="issue-42",
                current_state="NOT_PUSHED",
            ),
        )

    def test_via_main_ignores_branch_readiness(self) -> None:
        # via-main waits for the Issue to close, not the branch to be pushed.
        client = FakeGitHubClientForDeps(
            pushed_branches={"issue-42"},
            issues={
                42: IssueSummary(number=42, title="Open", url="", body="", labels=(), state="OPEN")
            },
        )
        decl = DependencyDeclaration(issue_numbers=(42,), sequence="via-main")
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is False

    def test_stack_upstream_failure_surfaces_warning(self) -> None:
        # A failed/blocked upstream must not leave the downstream waiting silently.
        client = FakeGitHubClientForDeps(
            issues={
                42: IssueSummary(
                    number=42,
                    title="Upstream",
                    url="",
                    body="",
                    labels=(LabelConfig().failed,),
                    state="OPEN",
                )
            }
        )
        decl = DependencyDeclaration(issue_numbers=(42,), sequence="stack")
        verdict = evaluate_dependencies(decl, client, LabelConfig())
        assert verdict.satisfied is False
        assert verdict.has_failed_or_blocked_upstream is True


# ---------------------------------------------------------------------------
# mark_dependency_waiting / clear_dependency_waiting
# ---------------------------------------------------------------------------


class TestWaitingSideEffects:
    def test_dry_run_only_logs(self, caplog: pytest.LogCaptureFixture) -> None:
        from tests.conftest import FakeGitHubClient

        client = FakeGitHubClient()
        issue = IssueSummary(number=1, title="T", url="", body="", labels=())
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("issue", "42", "OPEN"),),
        )
        with caplog.at_level("INFO"):
            mark_dependency_waiting(
                issue=issue,
                verdict=verdict,
                github_client=client,
                labels_config=LabelConfig(),
                dry_run=True,
            )
        assert "DRY RUN" in caplog.text
        assert not any(c["method"] == "edit_issue_labels" for c in client.calls)

    def test_adds_waiting_label(self) -> None:
        from tests.conftest import FakeGitHubClient

        client = FakeGitHubClient()
        issue = IssueSummary(number=1, title="T", url="", body="", labels=())
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("issue", "42", "OPEN"),),
        )
        mark_dependency_waiting(
            issue=issue,
            verdict=verdict,
            github_client=client,
            labels_config=LabelConfig(),
            dry_run=False,
        )
        label_call = [c for c in client.calls if c["method"] == "edit_issue_labels"]
        assert len(label_call) == 1
        assert "agent/waiting" in label_call[0]["add"]

    def test_comment_deduplication(self) -> None:
        from tests.conftest import FakeGitHubClient

        client = FakeGitHubClient()
        client.comment_issue(1, "first\n<!-- kc:dependency-wait blockers=abc -->")
        issue = IssueSummary(number=1, title="T", url="", body="", labels=())
        # Same blockers as stored in comment above
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("issue", "42", "OPEN"),),
        )
        # Force hash to match by setting up same comment
        client._issue_comments[1] = [f"first\n{format_dependency_wait_marker(verdict.blockers)}"]
        mark_dependency_waiting(
            issue=issue,
            verdict=verdict,
            github_client=client,
            labels_config=LabelConfig(),
            dry_run=False,
        )
        # Only label edit, no new comment because blockers unchanged
        comment_calls = [c for c in client.calls if c["method"] == "comment_issue"]
        assert len(comment_calls) == 1  # the setup comment only

    def test_clear_waiting_removes_label(self) -> None:
        from tests.conftest import FakeGitHubClient

        client = FakeGitHubClient()
        issue = IssueSummary(
            number=1,
            title="T",
            url="",
            body="",
            labels=("agent/waiting",),
        )
        clear_dependency_waiting(
            issue=issue,
            github_client=client,
            labels_config=LabelConfig(),
            dry_run=False,
        )
        label_call = [c for c in client.calls if c["method"] == "edit_issue_labels"]
        assert len(label_call) == 1
        assert "agent/waiting" in label_call[0]["remove"]

    def test_clear_waiting_noop_when_no_label(self) -> None:
        from tests.conftest import FakeGitHubClient

        client = FakeGitHubClient()
        issue = IssueSummary(number=1, title="T", url="", body="", labels=())
        clear_dependency_waiting(
            issue=issue,
            github_client=client,
            labels_config=LabelConfig(),
            dry_run=False,
        )
        assert not any(c["method"] == "edit_issue_labels" for c in client.calls)


# ---------------------------------------------------------------------------
# build_waiting_comment
# ---------------------------------------------------------------------------


class TestBuildWaitingComment:
    def test_includes_blockers(self) -> None:
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(
                DependencyBlocker("issue", "42", "OPEN"),
                DependencyBlocker("issue", "43", "OPEN"),
            ),
        )
        comment = build_waiting_comment(verdict, 1, LabelConfig())
        assert "Issue #42" in comment
        assert "Issue #43" in comment
        assert "kc:dependency-wait" in comment

    def test_upstream_failure_warning(self) -> None:
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("issue", "42", "OPEN"),),
            has_failed_or_blocked_upstream=True,
        )
        comment = build_waiting_comment(verdict, 1, LabelConfig())
        assert "Upstream failure detected" in comment

    def test_upstream_failure_includes_resolution_guidance(self) -> None:
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("issue", "42", "OPEN"),),
            has_failed_or_blocked_upstream=True,
        )
        comment = build_waiting_comment(verdict, 1, LabelConfig())
        assert "How to resolve" in comment
        assert "Upstream failure" in comment
        assert "agent/failed" in comment
        # Open-issue blocker also produces guidance.
        assert "Open upstream" in comment

    def test_unknown_state_includes_resolution_guidance(self) -> None:
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("issue", "42", "unknown"),),
        )
        comment = build_waiting_comment(verdict, 1, LabelConfig())
        assert "How to resolve" in comment
        assert "Unknown state" in comment

    def test_no_resolution_section_when_no_blockers(self) -> None:
        verdict = DependencyVerdict(satisfied=True, blockers=())
        comment = build_waiting_comment(verdict, 1, LabelConfig())
        assert "How to resolve" not in comment

    def test_branch_blocker_includes_stack_guidance(self) -> None:
        verdict = DependencyVerdict(
            satisfied=False,
            blockers=(DependencyBlocker("branch", "issue-42", "NOT_PUSHED"),),
        )
        comment = build_waiting_comment(verdict, 1, LabelConfig())
        assert "Upstream branch `issue-42`" in comment
        assert "How to resolve" in comment
        assert "Upstream branch not ready" in comment


# ---------------------------------------------------------------------------
# _resolve_dependencies (create_issue_from_prd helper)
# ---------------------------------------------------------------------------


class TestResolveDependencies:
    def test_no_dependencies(self) -> None:
        gate, issues, sequence = _resolve_dependencies("# PRD\n")
        assert gate == "none"
        assert issues == ()
        assert sequence == "via-main"

    def test_prd_only(self) -> None:
        prd = """
## Delivery Dependencies

- Depends on tasks/issues: #42
- Gate type: hard
"""
        gate, issues, sequence = _resolve_dependencies(prd)
        assert gate == "hard"
        assert issues == (42,)
        assert sequence == "stack"

    def test_cli_overrides(self) -> None:
        prd = "# PRD\n"
        gate, issues, sequence = _resolve_dependencies(prd, depends_on=(99,))
        assert gate == "none"
        assert issues == (99,)
        assert sequence == "stack"

    def test_merge_and_dedup(self) -> None:
        prd = """
## Delivery Dependencies

- Depends on tasks/issues: #1
- Gate type: hard
"""
        gate, issues, sequence = _resolve_dependencies(prd, depends_on=(1, 2))
        assert issues == (1, 2)
        assert sequence == "via-main"

    def test_explicit_marker_compat_ignores_group_token(self) -> None:
        prd = "<!-- kc:depends-on #5 group:g3 -->\n# PRD\n"
        gate, issues, sequence = _resolve_dependencies(prd)
        assert issues == (5,)

    def test_stack_sequence_resolved(self) -> None:
        prd = """
## Delivery Dependencies

- Depends on tasks/issues: #42
- Gate type: hard
- Sequence: stack
"""
        gate, issues, sequence = _resolve_dependencies(prd)
        assert gate == "hard"
        assert issues == (42,)
        assert sequence == "stack"

    def test_invalid_sequence_rejected(self) -> None:
        prd = """
## Delivery Dependencies

- Depends on tasks/issues: #42
- Gate type: hard
- Sequence: sideways
"""
        with pytest.raises(ValueError):
            _resolve_dependencies(prd)

    @pytest.mark.parametrize(
        ("prd", "cli_upstreams"),
        [
            (
                """
## Delivery Dependencies

- Depends on tasks/issues: #42, #43
- Gate type: hard
- Sequence: stack
""",
                (),
            ),
            (
                "## Delivery Dependencies\n- Depends on tasks/issues: #42\n"
                "- Gate type: hard\n- Sequence: stack\n",
                (43,),
            ),
            ('<!-- kc:depends-on #42 mode="stack" -->\n# PRD\n', (43,)),
        ],
    )
    def test_stack_multiple_upstreams_rejected(self, prd, cli_upstreams) -> None:
        with pytest.raises(ValueError, match="exactly one upstream"):
            _resolve_dependencies(prd, depends_on=cli_upstreams)

    def test_default_sequence_after_resolving_prd_reference(self, tmp_path: Path) -> None:
        upstream_prd = tmp_path / "upstream.md"
        upstream_prd.write_text(
            "# Upstream\n\n- GitHub Issue: https://github.com/example/repo/issues/42\n",
            encoding="utf-8",
        )
        prd = (
            "## Delivery Dependencies\n- Depends on tasks/issues: #42, upstream.md\n"
            "- Gate type: hard\n"
        )
        assert _resolve_dependencies(prd, repo_path=tmp_path, depends_on=(42,)) == (
            "hard",
            (42,),
            "stack",
        )

    def test_stack_single_upstream_allowed(self) -> None:
        prd = """
## Delivery Dependencies

- Depends on tasks/issues: #42
- Gate type: hard
- Sequence: stack
"""
        gate, issues, sequence = _resolve_dependencies(prd)
        assert sequence == "stack"
        assert issues == (42,)

    def test_single_upstream_defaults_to_stack(self) -> None:
        _, issues, sequence = _resolve_dependencies(
            "## Delivery Dependencies\n- Depends on tasks/issues: #42\n- Gate type: hard\n"
        )
        assert issues == (42,)
        assert sequence == "stack"

    def test_multiple_upstreams_default_to_via_main(self) -> None:
        _, issues, sequence = _resolve_dependencies(
            "## Delivery Dependencies\n- Depends on tasks/issues: #42, #43\n- Gate type: hard\n"
        )
        assert issues == (42, 43)
        assert sequence == "via-main"

    def test_explicit_stack_marker_preserved_without_sequence_field(self) -> None:
        prd = '<!-- kc:depends-on #5 mode="stack" -->\n# PRD\n'
        gate, issues, sequence = _resolve_dependencies(prd)
        assert issues == (5,)
        assert sequence == "stack"


# ---------------------------------------------------------------------------
# Fail-fast validation
# ---------------------------------------------------------------------------


class TestFailFastValidation:
    def test_invalid_gate_type_raises(self) -> None:
        prd_text = """
## Delivery Dependencies

- Gate type: maybe
"""
        with pytest.raises(ValueError, match="Invalid 'Gate type'"):
            parse_delivery_dependencies(prd_text)

    def test_plain_text_task_reference_is_preserved_for_materialization(self) -> None:
        prd_text = """
## Delivery Dependencies

- Depends on tasks/issues: foo
- Gate type: hard
"""
        result = parse_delivery_dependencies(prd_text)

        assert result.depends_on_issues == ()
        assert result.depends_on_prds == ("foo",)

    def test_case_insensitive_gate_type_normalised(self) -> None:
        prd_text = """
## Delivery Dependencies

- Gate type: HARD
"""
        result = parse_delivery_dependencies(prd_text)
        assert result.gate_type == "hard"

    def test_unknown_field_raises(self) -> None:
        prd_text = """
## Delivery Dependencies

- Grou: my-group
"""
        with pytest.raises(ValueError, match="Unknown field"):
            parse_delivery_dependencies(prd_text)


def test_valid_dependency_does_not_hide_malformed_tokens() -> None:
    upstream = "https://github.com/acme/alpha/issues/17"
    for suffix in (
        "https://github.com/acme/beta/issues/bad",
        "condition=accepted2",
        "condition=",
        "condition=released: v2.1.0",
        "condition=deployed:stage:v2.1.0",
        "condition=check:schema-ready:2",
    ):
        declaration = parse_dependency_marker(f"<!-- kc:depends-on {upstream} {suffix} -->")
        assert declaration is not None
        assert declaration.has_unsupported_references


@pytest.mark.parametrize(
    "suffix", ["oops", "/extra", " condition=", " condition=merged condition=accepted"]
)
def test_invalid_cross_repo_dependency_never_defaults_to_merged(suffix: str) -> None:
    """错误编号与含糊条件不得降级为只要求合入。"""
    declaration = parse_delivery_dependencies(
        "## Delivery Dependencies\n"
        f"- Depends on tasks/issues: #17, https://github.com/acme/alpha/issues/17{suffix}\n"
    )
    assert declaration.has_unsupported_references
    assert not declaration.references


def test_backtick_issue_url_keeps_external_condition() -> None:
    """混合列表中的行内代码链接保留其验收条件。"""
    declaration = parse_delivery_dependencies(
        "## Delivery Dependencies\n"
        "- Depends on tasks/issues: #17, `https://github.com/acme/alpha/issues/17` condition=accepted\n"
    )
    assert declaration.references == (
        DependencyReference("github.com", "acme", "alpha", 17, "accepted"),
    )


@pytest.mark.parametrize(
    "marker_body",
    [
        "https://github.com/../alpha/issues/17",
        "https://github.com/acme/./issues/17",
        "https://github.com/acme/alpha/issues/1２",
        "https://example.org/acme/alpha/issues/17",
        "acme/alpha#17",
        "`acme/alpha#17`",
        "https://github.com/acme/alpha/issues/17#42",
        "https://github.com/acme/alpha/issues/17 condition=merged condition=accepted",
        "https://github.com/acme/alpha/issues/17 #42 condition=accepted",
        "condition=accepted",
    ],
)
def test_invalid_marker_cannot_release_queue(marker_body: str) -> None:
    """不支持的地址或无法归属的条件不能消失，也不能把链接片段当成本仓编号。"""
    declaration = parse_dependency_marker(f"<!-- kc:depends-on {marker_body} -->")
    assert declaration is not None
    assert declaration.has_unsupported_references
    assert declaration.issue_numbers == ((42,) if " #42" in marker_body else ())
    assert not evaluate_dependencies(
        declaration, FakeGitHubClientForDeps(), LabelConfig()
    ).satisfied


@pytest.mark.parametrize(
    "invalid_ref",
    [
        "https://github.com/../alpha/issues/17",
        "https://github.com/acme/./issues/17",
        "https://github.com/acme/alpha/issues/1２",
        "https://example.org/acme/alpha/issues/17",
        "acme/alpha#17",
        "`acme/alpha#17`",
        "https://github.com/acme/alpha/pull/17",
        "condition=accepted",
        "#18 condition=accepted",
        "#18 https://github.com/acme/beta/issues/19",
        "#17 #18",
        "https://github.com/acme/alpha/issues/17 #18",
        "https://github.com/acme/alpha/issues/17 condition=accepted #18",
        "https://github.com/acme/alpha/issues/17 condition=merged acme/beta#19",
        "https://github.com/acme/alpha/issues/17 https://github.com/acme/beta/issues/19",
        "https://github.com/acme/alpha/issues/17 condition =accepted",
        "https://github.com/acme/alpha/issues/17 condition:accepted",
        "https://github.com/acme/alpha/issues/17 `condition = accepted`",
        "https://github.com/acme/alpha/issues/17 condition accepted",
        "https://github.com/acme/alpha/issues/17 `CONDITION`",
        "https://github.com/acme/alpha/issues/17 condition=merged condition accepted",
    ],
)
def test_mixed_prd_cannot_drop_invalid_dependency(invalid_ref: str) -> None:
    """混写时禁止有效本仓引用掩盖非法来源或未绑定的条件。"""
    declaration = parse_delivery_dependencies(
        f"## Delivery Dependencies\n- Depends on tasks/issues: #42, {invalid_ref}\n"
    )
    assert declaration.has_unsupported_references
    assert 42 in declaration.depends_on_issues


def test_prd_inline_acceptance_condition_is_preserved() -> None:
    """单独标为行内代码的验收条件不得退化为默认合入条件。"""
    declaration = parse_delivery_dependencies(
        "## Delivery Dependencies\n"
        "- Depends on tasks/issues: https://github.com/acme/alpha/issues/17 `condition=accepted`\n"
    )
    assert declaration.references[0].condition == "accepted"


@pytest.mark.parametrize(
    "condition",
    [
        "condition =accepted",
        "condition = accepted",
        "CONDITION",
        "`condition=accepted`",
        "condition:accepted",
    ],
)
def test_marker_rejects_detached_release_condition(condition: str) -> None:
    """回读时不能把分离的验收条件降级为默认合入条件。"""
    upstream = "https://github.com/acme/alpha/issues/17"
    declaration = parse_dependency_marker(f"<!-- kc:depends-on {upstream} {condition} -->")
    assert declaration is not None
    assert declaration.has_unsupported_references


@pytest.mark.parametrize("prefix", ["#", "https://github.com/acme/alpha/issues/"])
def test_unconvertible_dependency_number_blocks_instead_of_aborting(prefix: str) -> None:
    """超出整数转换限制的依赖不能打断其他任务的调度。"""
    dependency = prefix + "9" * 5000
    marker = parse_dependency_marker(f"<!-- kc:depends-on #42 {dependency} -->")
    assert marker is not None and marker.has_unsupported_references
    prd = parse_delivery_dependencies(
        f"## Delivery Dependencies\n- Depends on tasks/issues: #42, {dependency}\n"
    )
    assert prd.has_unsupported_references


def test_released_tag_round_trips_and_requires_matching_published_commit() -> None:
    """发布边从 PRD 经 marker 保留精确 tag，并核实 tag 最终提交。"""
    upstream = "https://github.com/acme/alpha/issues/17"
    prd = parse_delivery_dependencies(
        f"## Delivery Dependencies\n- Depends on tasks/issues: {upstream} released(tag=v2.1.0)\n"
    )
    assert not prd.has_unsupported_references
    assert prd.references[0].readiness.tag == "v2.1.0"
    marker = format_dependency_marker(references=prd.references)
    parsed = parse_dependency_marker(marker)
    assert parsed is not None and not parsed.has_unsupported_references
    assert parsed.references == prd.references

    uppercase_prd = parse_delivery_dependencies(
        f"## Delivery Dependencies\n- Depends on tasks/issues: {upstream} released(tag=V2.1.0)\n"
    )
    assert uppercase_prd.references[0].readiness.tag == "V2.1.0"
    uppercase_marker = parse_dependency_marker(
        format_dependency_marker(references=uppercase_prd.references)
    )
    assert uppercase_marker is not None
    assert uppercase_marker.references == uppercase_prd.references

    reference = prd.references[0]
    delivery = UpstreamDelivery(
        reference=reference,
        target_branch="main",
        merged_into="main",
        merge_sha="a" * 40,
        dependencies=(),
        released_tag="v2.1.0",
        released_sha="b" * 40,
    )
    assert not delivery.satisfies(reference)
    assert replace(delivery, released_sha="a" * 40).satisfies(reference)

    for release_tag, release_sha in ((None, None), ("v2.1.0", None), ("v2.1.0", "b" * 40)):
        incomplete = replace(delivery, released_tag=release_tag, released_sha=release_sha)
        assert not incomplete.satisfies(reference)


@pytest.mark.parametrize(
    "probe",
    [
        "released(tag=)",
        "deployed(environment=stage,version=)",
        "`custom(name=schema-ready,expected=2)`",
        "unknown(name=check)",
    ],
)
def test_probe_cannot_silently_weaken_dependency(probe: str) -> None:
    """未支持的附加检查不得在声明和调度时降级为仅检查合入。"""
    edge = f"https://github.com/acme/alpha/issues/17 condition=merged {probe}"
    prd = parse_delivery_dependencies(
        f"## Delivery Dependencies\n- Depends on tasks/issues: {edge}\n"
    )
    marker = parse_dependency_marker(f"<!-- kc:depends-on {edge} -->")
    assert prd.has_unsupported_references
    assert marker is not None and marker.has_unsupported_references


def test_merged_with_release_survives_mixed_marker():
    """合入不能替代指定的发布版本。"""
    edge = "https://github.com/acme/alpha/issues/17 condition=merged released(tag=v2.1.0)"
    prd = parse_delivery_dependencies(
        f"## Delivery Dependencies\n- Depends on tasks/issues: {edge}\n"
    )
    assert not prd.has_unsupported_references and prd.references
    parsed = parse_dependency_marker(
        format_dependency_marker(issue_numbers=(2,), references=prd.references)
    )
    assert parsed and parsed.references == prd.references and parsed.issue_numbers == (2,)
    assert not parsed.has_unsupported_references
    upstream = UpstreamDelivery(
        reference=prd.references[0],
        target_branch="main",
        merged_into="main",
        merge_sha="a" * 40,
        dependencies=(),
        released_tag="wrong",
        released_sha="a" * 40,
    )
    from types import SimpleNamespace

    client = SimpleNamespace(read_authorized_delivery=lambda ref: upstream)
    assert not evaluate_dependencies(
        replace(parsed, issue_numbers=()), client, LabelConfig()
    ).satisfied
