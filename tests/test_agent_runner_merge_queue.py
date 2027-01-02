"""Tests for the autopilot merge queue use case."""

from __future__ import annotations

import logging

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    AutopilotConfig,
    CommandResult,
    IssueSummary,
    LabelConfig,
    PullRequestContext,
    SafetyConfig,
)
from backend.core.use_cases import agent_runner_merge_queue as merge_queue_module
from backend.core.use_cases.agent_runner_merge_queue import (
    _tick_sign_off_checklist,
    process_merge_queue,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import (
    ACCEPTED_BANNER,
    AWAITING_HUMAN_BANNER,
    build_acceptance_prd,
)

# A PR checklist block as produced by build_validation_checklist_block().
_UNTICKED_BODY = (
    "<!-- kc:realistic-validation version=1 total=2 -->\n"
    "## Realistic Validation (human sign-off required)\n\n"
    "Then tick each item:\n\n"
    "- [ ] rv-1: first checklist behaviour\n"
    "- [ ] rv-2: second checklist behaviour\n\n"
    "<!-- kc:realistic-validation-end -->"
)
_TICKED_BODY = (
    "<!-- kc:realistic-validation version=1 total=2 -->\n"
    "## Realistic Validation (human sign-off required)\n\n"
    "Then tick each item:\n\n"
    "- [x] rv-1: first checklist behaviour\n"
    "- [x] rv-2: second checklist behaviour\n\n"
    "<!-- kc:realistic-validation-end -->"
)


def _make_config(
    *,
    autopilot_enabled: bool = True,
    auto_merge: bool = True,
    require_verifier_pass: bool = True,
    auto_sign_off: bool = True,
    merge_check_timeout_seconds: int = 0,
    merge_method: str = "squash",
    forbidden_path_patterns: tuple[str, ...] = (".env", ".env.*", "secrets/*"),
) -> AppConfig:
    """Build a minimal AppConfig for merge queue tests."""
    return AppConfig(
        labels=LabelConfig(),
        safety=SafetyConfig(auto_merge=auto_merge, forbidden_path_patterns=forbidden_path_patterns),
        autopilot=AutopilotConfig(
            enabled=autopilot_enabled,
            merge_method=merge_method,
            require_verifier_pass=require_verifier_pass,
            auto_sign_off=auto_sign_off,
            merge_check_timeout_seconds=merge_check_timeout_seconds,
        ),
    )


def _make_issue(*, number: int, labels: tuple[str, ...] = ()) -> IssueSummary:
    return IssueSummary(
        number=number,
        title=f"Issue #{number}",
        url=f"https://github.com/example/repo/issues/{number}",
        body="",
        labels=labels,
    )


def _make_pr_context(
    *, branch: str, head_sha: str = "abc1234", number: int = 50, is_draft: bool | None = False
) -> PullRequestContext:
    # Default the PR number from the trailing digit if present, else to 50.
    return PullRequestContext(
        pr_url=f"https://github.com/example/repo/pull/{number}",
        branch=branch,
        head_sha=head_sha,
        base_sha="base1234",
        mergeable=True,
        checks_state="SUCCESS",
        number=number,
        body="",
        is_draft=is_draft,
    )


@pytest.fixture
def worktree_path(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """Stub ``create_or_reuse_worktree`` to return a temp path with no real git work."""
    path = tmp_path / "worktree"
    path.mkdir()

    def fake_create_or_reuse(repo_path, issue, config, process_runner):  # noqa: ARG001
        return path

    monkeypatch.setattr(merge_queue_module, "create_or_reuse_worktree", fake_create_or_reuse)
    # The helper imports it under a different name; rebind for clarity.
    monkeypatch.setattr(
        "backend.core.use_cases.run_agent_once.create_or_reuse_worktree",
        fake_create_or_reuse,
    )
    return path


def test_stack_downstream_skipped_until_upstream_merged(tmp_path) -> None:
    """A stack downstream PR must not be merged mid-chain."""
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    config = _make_config(autopilot_enabled=True, auto_merge=True)
    issue = IssueSummary(
        number=7,
        title="downstream",
        url="https://github.com/example/repo/issues/7",
        body='<!-- kc:depends-on #42 mode="stack" -->',
        labels=("agent/automated-review-passed",),
    )
    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=config,
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )
    assert outcome.action == "skipped_stack_pending"


@pytest.mark.parametrize(
    ("agent_override", "expected_agent"), [("auto", "claude"), ("codex", "codex")]
)
def test_stack_downstream_converges_after_upstream_merged(
    tmp_path, worktree_path, monkeypatch, agent_override, expected_agent
) -> None:
    """Once the upstream branch merged, a stack downstream retargets base to main and merges."""
    branch = "issue-70"
    head_sha = "abc1234"
    github = FakeGitHubClient()
    runner = FakeProcessRunner(responses=_git_state_responses(branch, head_sha))
    # Upstream branch issue-42 already has a merged PR.
    github._merged_prs["issue-42"] = "https://github.com/example/repo/pull/42"
    issue = IssueSummary(
        number=70,
        title="downstream",
        url="https://github.com/example/repo/issues/70",
        body='<!-- kc:depends-on #42 mode="stack" -->',
        labels=("agent/automated-review-passed",),
    )
    github.set_pr_context(branch, _make_pr_context(branch=branch, number=70))
    github._issue_comments[70] = [f"PR Branch: `{branch}`"]

    original_rebase = merge_queue_module.execute_rebase

    def execute_rebase_with_registered_agent(**rebase_args):
        assert rebase_args["supervisor_agent"] == expected_agent
        return original_rebase(**rebase_args)

    monkeypatch.setattr(merge_queue_module, "execute_rebase", execute_rebase_with_registered_agent)

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent=agent_override,
    )

    assert outcome.action == "merged"
    base_calls = [c for c in github.calls if c.get("method") == "set_pull_request_base"]
    assert len(base_calls) == 1
    assert base_calls[0]["pr_number"] == 70
    assert base_calls[0]["base_branch"] == "main"
    assert ["git", "rebase", "origin/main"] in runner.calls


def test_stack_convergence_retarget_failure_skips(tmp_path, worktree_path) -> None:
    """A failed retarget blocks the merge instead of merging on the stale base."""
    branch = "issue-70"
    head_sha = "abc1234"
    github = FakeGitHubClient()
    github.set_set_pr_base_error(RuntimeError("gh pr edit failed"))
    runner = FakeProcessRunner(responses=_git_state_responses(branch, head_sha))
    github._merged_prs["issue-42"] = "https://github.com/example/repo/pull/42"
    issue = IssueSummary(
        number=70,
        title="downstream",
        url="https://github.com/example/repo/issues/70",
        body='<!-- kc:depends-on #42 mode="stack" -->',
        labels=("agent/automated-review-passed",),
    )
    github.set_pr_context(branch, _make_pr_context(branch=branch, number=70))
    github._issue_comments[70] = [f"PR Branch: `{branch}`"]

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    assert outcome.action == "skipped_converge_failed"
    assert not any(c.get("method") == "merge_pull_request" for c in github.calls)


def test_convergence_refreshes_head_before_forbidden_scan(tmp_path, worktree_path) -> None:
    """The forbidden-path scan must diff the post-rebase head, not the stale one.

    Regression: after convergence the branch is rebased/force-pushed. If the
    scan still uses the pre-rebase head, the diff range ``origin/main...<stale>``
    still contains the upstream commits and can falsely block on an upstream
    path (here ``.env.example``).
    """
    branch = "issue-70"
    stale_sha = "stale000"
    new_sha = "new00000"

    class _TwoPhaseGitHub(FakeGitHubClient):
        phase = 0

        def get_pull_request_context(self, branch_name: str):
            self.calls.append({"method": "get_pull_request_context", "branch": branch_name})
            if self.phase == 0:
                self.phase = 1
                return _make_pr_context(branch=branch_name, head_sha=stale_sha, number=70)
            return _make_pr_context(branch=branch_name, head_sha=new_sha, number=70)

    github = _TwoPhaseGitHub()
    github._merged_prs["issue-42"] = "https://github.com/example/repo/pull/42"
    responses = {
        ("git", "rev-parse", "HEAD"): CommandResult(
            ("git", "rev-parse", "HEAD"), 0, f"{stale_sha}\n", ""
        ),
        ("git", "branch", "--show-current"): CommandResult(
            ("git", "branch", "--show-current"), 0, f"{branch}\n", ""
        ),
        # Stale head's range still carries the upstream forbidden file...
        ("git", "diff", "--name-only", f"origin/main...{stale_sha}"): CommandResult(
            ("git", "diff", "--name-only"), 0, ".env.example\n", ""
        ),
        # ...the rebased head's range is clean.
        ("git", "diff", "--name-only", f"origin/main...{new_sha}"): CommandResult(
            ("git", "diff", "--name-only"), 0, "src/main.py\n", ""
        ),
    }
    runner = FakeProcessRunner(responses=responses)
    issue = IssueSummary(
        number=70,
        title="downstream",
        url="https://github.com/example/repo/issues/70",
        body='<!-- kc:depends-on #42 mode="stack" -->',
        labels=("agent/automated-review-passed",),
    )
    github._issue_comments[70] = [f"PR Branch: `{branch}`"]

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    assert outcome.action == "merged"
    # The rebased head's diff was used, and no blocked label was applied.
    assert ["git", "diff", "--name-only", f"origin/main...{new_sha}"] in runner.calls
    blocked_adds = [
        c
        for c in github.calls
        if c.get("method") == "edit_issue_labels" and "agent/blocked" in c.get("add", ())
    ]
    assert blocked_adds == []


def test_via_main_issue_never_retargets_base(tmp_path, worktree_path) -> None:
    """Negative control: a non-stack Issue never triggers stack convergence."""
    branch = "issue-71"
    head_sha = "abc1234"
    github = FakeGitHubClient()
    runner = FakeProcessRunner(responses=_git_state_responses(branch, head_sha))
    issue = IssueSummary(
        number=71,
        title="plain",
        url="https://github.com/example/repo/issues/71",
        body="",
        labels=("agent/automated-review-passed",),
    )
    github.set_pr_context(branch, _make_pr_context(branch=branch, number=71))
    github._issue_comments[71] = [f"PR Branch: `{branch}`"]

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    assert outcome.action == "merged"
    assert not any(c.get("method") == "set_pull_request_base" for c in github.calls)


def test_draft_pr_is_readied_after_local_gates_and_before_checks_and_merge(
    tmp_path, worktree_path, monkeypatch
) -> None:
    """已获准的 Draft PR 先转 Ready，再读取 checks 并合并。"""
    branch = "issue-74"
    github = FakeGitHubClient()
    github.set_pr_context(
        branch,
        _make_pr_context(branch=branch, number=74, is_draft=True),
    )
    github._issue_comments[74] = [f"PR Branch: `{branch}`"]
    runner = FakeProcessRunner(responses=_git_state_responses(branch, "abc1234"))
    original_wait = merge_queue_module._wait_for_checks_green

    def verify_ready_before_check_wait(pr_context, config, github_client, **kwargs):
        assert pr_context.is_draft is False
        assert any(call["method"] == "mark_pull_request_ready" for call in github.calls)
        return original_wait(pr_context, config, github_client, **kwargs)

    monkeypatch.setattr(
        merge_queue_module, "_wait_for_checks_green", verify_ready_before_check_wait
    )

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=_make_issue(number=74, labels=("agent/automated-review-passed",)),
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    assert outcome.action == "merged"
    github_methods = [call["method"] for call in github.calls]
    assert github_methods.index("mark_pull_request_ready") < github_methods.index(
        "merge_pull_request"
    )


def test_draft_pr_ready_failure_keeps_review_state_and_never_merges(
    tmp_path, worktree_path
) -> None:
    """GitHub 未确认 Ready 时不合并或回退 Issue 生命周期。"""
    branch = "issue-75"

    class _ReadyFailureGitHub(FakeGitHubClient):
        def mark_pull_request_ready(self, pr_number: int) -> None:
            """模拟 GitHub 拒绝 PR 状态转换。"""
            self.calls.append({"method": "mark_pull_request_ready", "pr_number": pr_number})
            raise RuntimeError("GitHub unavailable")

    github = _ReadyFailureGitHub()
    github.set_pr_context(
        branch,
        _make_pr_context(branch=branch, number=75, is_draft=True),
    )
    github._issue_comments[75] = [f"PR Branch: `{branch}`"]
    runner = FakeProcessRunner(responses=_git_state_responses(branch, "abc1234"))

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=_make_issue(number=75, labels=("agent/automated-review-passed",)),
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    github_methods = [call["method"] for call in github.calls]
    assert outcome.action == "waiting_for_pr_ready"
    assert "merge_pull_request" not in github_methods
    assert "edit_issue_labels" not in github_methods
    assert sum(call["method"] == "comment_issue" for call in github.calls) == 1


def test_manual_takeover_hold_is_rechecked_immediately_before_merge(
    tmp_path, worktree_path, monkeypatch
) -> None:
    """队列处理期间落下的接管闸门必须在最终合并操作前拦截。"""
    branch = "issue-72"
    github = FakeGitHubClient()
    runner = FakeProcessRunner(responses=_git_state_responses(branch, "abc1234"))
    issue = IssueSummary(
        number=72,
        title="hold race",
        url="https://github.com/example/repo/issues/72",
        body="",
        labels=("agent/review",),
    )
    github.set_pr_context(branch, _make_pr_context(branch=branch, number=72))
    github._issue_comments[72] = [f"PR Branch: `{branch}`"]
    hold_checks = iter((False, True))
    monkeypatch.setattr(
        merge_queue_module,
        "autopilot_hold_blocks",
        lambda **_kwargs: next(hold_checks),
    )

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
        repo_id="repo-a",
    )

    assert outcome.action == "skipped_manual_takeover_hold"
    assert not any(call.get("method") == "merge_pull_request" for call in github.calls)


def test_draft_pr_stays_draft_when_takeover_hold_appears_before_ready(
    tmp_path, worktree_path, monkeypatch
) -> None:
    """人工接管在合并期间生效时，队列不能先把 Draft PR 暴露为 Ready。"""
    branch = "issue-76"
    github = FakeGitHubClient()
    github.set_pr_context(
        branch,
        _make_pr_context(branch=branch, number=76, is_draft=True),
    )
    github._issue_comments[76] = [f"PR Branch: `{branch}`"]
    runner = FakeProcessRunner(responses=_git_state_responses(branch, "abc1234"))
    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **_kwargs: [])
    monkeypatch.setattr(
        merge_queue_module,
        "run_verification",
        lambda *_args: [
            CommandResult(command=("just", "test"), return_code=0, stdout="ok", stderr="")
        ],
    )
    monkeypatch.setattr(
        merge_queue_module, "_diff_paths", lambda *args, **kwargs: (["src/main.py"], False)
    )
    takeover_hold_checks = iter((False, True))
    monkeypatch.setattr(
        merge_queue_module,
        "autopilot_hold_blocks",
        lambda **_kwargs: next(takeover_hold_checks),
    )

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=_make_issue(number=76, labels=("agent/automated-review-passed",)),
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
        repo_id="repo-a",
    )

    github_methods = [call["method"] for call in github.calls]
    assert outcome.action == "skipped_manual_takeover_hold"
    assert "mark_pull_request_ready" not in github_methods
    assert "merge_pull_request" not in github_methods


def test_kill_switch_off_returns_no_op(tmp_path, monkeypatch) -> None:
    """Both switches must be on; either off is a no-op."""
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    config = _make_config(autopilot_enabled=True, auto_merge=False)
    exit_code, outcomes = process_merge_queue(
        repo_path=tmp_path,
        config=config,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )
    assert exit_code == 0
    assert outcomes == []
    merge_calls = [c for c in github.calls if c.get("method") == "merge_pull_request"]
    assert merge_calls == []


def test_autopilot_off_returns_no_op(tmp_path) -> None:
    config = _make_config(autopilot_enabled=False, auto_merge=True)
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    exit_code, outcomes = process_merge_queue(
        repo_path=tmp_path,
        config=config,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )
    assert exit_code == 0
    assert outcomes == []


def test_fifo_ordering_processes_lowest_issue_first(tmp_path, worktree_path, monkeypatch) -> None:
    """FIFO is by Issue number; lower Issue numbers are processed first."""
    monkeypatch.setattr(
        merge_queue_module,
        "_wait_for_checks_green",
        lambda *a, **kw: (True, _make_pr_context(branch="issue-100")),
    )
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    cfg = _make_config(merge_check_timeout_seconds=0)
    processed_numbers = []

    def fake_process(  # noqa: ARG001
        repo_path, config, issue, github_client, process_runner, supervisor_agent, repo_id
    ):
        processed_numbers.append(issue.number)
        from backend.core.use_cases.agent_runner_merge_queue import MergeQueueOutcome

        return MergeQueueOutcome(issue_number=issue.number, action="merged")

    monkeypatch.setattr(merge_queue_module, "_process_one", fake_process)
    github.set_list_issues_by_label_result(
        [
            _make_issue(number=102),
            _make_issue(number=100),
            _make_issue(number=101),
        ]
    )
    process_merge_queue(
        repo_path=tmp_path,
        config=cfg,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )
    assert processed_numbers == [100, 101, 102]


@pytest.mark.parametrize("label_target", ["pr", "issue"])
def test_merge_queue_reads_verifier_label_from_the_publication_target(
    tmp_path, worktree_path, monkeypatch, label_target: str
) -> None:
    """Issue 与 PR 编号不同时，消费发布函数实际写入的 PR 通过标签。"""
    from backend.core.use_cases.agent_runner_verdict_pr_effects import apply_verifier_verdict_to_pr
    from backend.core.use_cases.run_verifier_agent import ValidationVerdict

    github = FakeGitHubClient()
    config = _make_config(require_verifier_pass=True, auto_sign_off=False)
    issue = IssueSummary(
        number=40,
        title="RAG",
        url="https://github.com/example/repo/issues/40",
        body="## Realistic Validation\n\n- [ ] rv-1: smoke\n",
        labels=(config.labels.review,),
    )
    branch = "issue-40"
    github._issue_labels[issue.number] = issue.labels
    github._issue_get_bodies[issue.number] = issue.body
    github._issue_comments[issue.number] = [f"PR Branch: `{branch}`"]
    github.set_pr_context(branch, _make_pr_context(branch=branch, number=99))
    assert merge_queue_module.validation_required(issue.body, config)
    if label_target == "pr":
        apply_verifier_verdict_to_pr(
            "https://github.com/example/repo/pull/99",
            ValidationVerdict(risk="green"),
            issue.number,
            verifier_passed_label=config.labels.verifier_passed,
            github_client=github,
        )
    else:
        github.edit_issue_labels(issue.number, add=(config.labels.verifier_passed,))
        issue = github.get_issue(issue.number)
    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **kwargs: [])
    monkeypatch.setattr(merge_queue_module, "_diff_paths", lambda *args: (["src/main.py"], False))
    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=config,
        issue=issue,
        github_client=github,
        process_runner=FakeProcessRunner(),
        supervisor_agent="auto",
    )
    assert outcome.action == ("merged" if label_target == "pr" else "skipped_verifier_missing")


def test_verifier_missing_label_skips_issue(tmp_path, worktree_path, monkeypatch) -> None:
    """When validation is required and the verifier-passed label is missing, skip."""
    monkeypatch.setattr(
        merge_queue_module,
        "_wait_for_checks_green",
        lambda *a, **kw: (True, _make_pr_context(branch="issue-50")),
    )
    github = FakeGitHubClient()
    runner = FakeProcessRunner()

    github.set_list_issues_by_label_result(
        [_make_issue(number=50, labels=("agent/automated-review-passed",))]
    )

    issue_body = (
        "## Realistic Validation\n\n- [ ] rv-1: thing\n"  # forces validation_required=True.
    )
    monkeypatch.setattr(merge_queue_module, "validation_required", lambda *a, **kw: True)

    # PR context for the mock branch.
    pr = _make_pr_context(branch="issue-50", number=50)
    github.set_pr_context("issue-50", pr)

    # Set issue body to ensure validation_required returns True.
    real_issue = IssueSummary(
        number=50,
        title="Issue #50",
        url="https://github.com/example/repo/issues/50",
        body=issue_body,
        labels=("agent/automated-review-passed",),  # NB: no validation/verifier-passed label
    )
    branch_comment = "Build complete on PR Branch: `issue-50`."
    github._issue_comments[50] = [branch_comment]
    github._issue_comment_entries[50] = [(1, branch_comment)]

    real_config = _make_config(require_verifier_pass=True)

    # Drive the real processing pipeline; it must short-circuit before merge.
    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=real_config,
        issue=real_issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )
    assert outcome.action == "skipped_verifier_missing"
    # Confirm no merge attempt was made.
    merge_calls = [c for c in github.calls if c.get("method") == "merge_pull_request"]
    assert merge_calls == []
    # The fast-path branch in _process_one exits before doing any body mutation,
    # so auto sign-off should not run.
    body_calls = [c for c in github.calls if c.get("method") == "update_pull_request_body"]
    assert body_calls == []


@pytest.mark.parametrize(
    ("prd_directory", "review_mark", "expected_action"),
    [
        ("pending", " ", "skipped_human_review"),
        ("pending", "x", "skipped_prd_pending"),
        # PRD 在交付时就归档（Machine Contract v5）：hold 必须按 PRD 实际位置判断。
        ("archive", " ", "skipped_human_review"),
        # 老 PRD 把人审项写成 ``[~]``：按保守口径一样等人。
        ("archive", "~", "skipped_human_review"),
        # 已归档、人审已答：hold 放行，交给后续 rebase 与门禁。
        ("archive", "x", None),
    ],
)
def test_prd_hold_prevents_auto_merge_until_the_human_answers(
    tmp_path, worktree_path, prd_directory: str, review_mark: str, expected_action: str | None
) -> None:
    """人审未答（pending 或 archive）与未归档的 PRD 都不能自动合并；归档且已答才继续。"""
    github = FakeGitHubClient()
    runner = FakeProcessRunner(responses=_git_state_responses("issue-70", "abc1234"))
    issue = IssueSummary(
        number=70,
        title="Human review",
        url="https://github.com/example/repo/issues/70",
        body="PRD path: `tasks/pending/review.md`",
        labels=("agent/automated-review-passed",),
    )
    prd_path = worktree_path / "tasks" / prd_directory / "review.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(
        f"## Acceptance Checklist\n### Human-Confirmed\n- [{review_mark}] Review screenshots\n",
        encoding="utf-8",
    )
    github.set_pr_context("issue-70", _make_pr_context(branch="issue-70", number=70))
    github._issue_comments[70] = ["PR Branch: `issue-70`"]

    outcome = merge_queue_module._process_one(
        repo_path=tmp_path,
        config=_make_config(require_verifier_pass=False, auto_sign_off=False),
        issue=issue,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    if expected_action is None:
        assert ["git", "rebase", "origin/main"] in runner.calls
        assert outcome.action == "merged"
        return
    assert outcome.action == expected_action
    assert not any(call.get("method") == "merge_pull_request" for call in github.calls)
    assert runner.calls == []


@pytest.mark.parametrize(
    ("checks_state", "revoke_authorization", "expected_action"),
    [
        ("SUCCESS", False, "merged"),
        ("FAILURE", False, "waiting_for_checks"),
        ("SUCCESS", True, "skipped_auto_merge_revoked"),
    ],
)
def test_scoped_prd_auto_merge_consumes_authorization_without_prd_backfill(
    tmp_path,
    worktree_path,
    monkeypatch: pytest.MonkeyPatch,
    checks_state: str,
    revoke_authorization: bool,
    expected_action: str,
) -> None:
    """显式授权可跳过 verifier 和 Human-Confirmed hold，但保留 RV/PR checks 且不回写 PRD。"""
    issue_number = 88
    branch = f"issue-{issue_number}"
    head_sha = "scoped-auto-merge-head"
    prd_body = "PRD path: `tasks/pending/auto-merge.md`"
    prd_text = build_acceptance_prd(AWAITING_HUMAN_BANNER, human_marks=(" ",))
    archive_path = worktree_path / "tasks" / "archive" / "auto-merge.md"
    archive_path.parent.mkdir(parents=True)
    archive_path.write_text(prd_text, encoding="utf-8")

    github = FakeGitHubClient()
    scoped_issue = _make_issue(
        number=issue_number, labels=("agent/automated-review-passed", "prd-auto-merge")
    )
    unselected_issue = _make_issue(number=89, labels=("agent/automated-review-passed",))
    github.set_list_issues_by_label_result([scoped_issue, unselected_issue])
    github.set_issue_body(issue_number, prd_body)
    github.set_issue_labels(issue_number, ("agent/automated-review-passed", "prd-auto-merge"))
    github.set_pr_context(
        branch,
        PullRequestContext(
            pr_url=f"https://github.com/example/repo/pull/{issue_number}",
            branch=branch,
            head_sha=head_sha,
            base_sha="base1234",
            mergeable=True,
            checks_state=checks_state,
            number=issue_number,
            body=_UNTICKED_BODY,
            is_draft=False,
        ),
    )
    branch_comment = f"Build complete on PR Branch: `{branch}`."
    github._issue_comments[issue_number] = [branch_comment]
    github._issue_comment_entries[issue_number] = [(1, branch_comment)]

    verification_calls: list[int] = []
    rebase_calls: list[int] = []

    def record_verification(*args, **kwargs):  # noqa: ANN002, ANN003
        verification_calls.append(issue_number)
        return [CommandResult(command=("just", "test"), return_code=0, stdout="ok", stderr="")]

    monkeypatch.setattr(merge_queue_module, "run_verification", record_verification)

    def record_rebase(**kwargs):  # noqa: ANN003
        rebase_calls.append(kwargs["issue"].number)
        return []

    monkeypatch.setattr(merge_queue_module, "execute_rebase", record_rebase)
    monkeypatch.setattr(
        merge_queue_module, "_diff_paths", lambda *args, **kwargs: (["src/main.py"], False)
    )
    if revoke_authorization:

        def revoke_before_merge(*args, **kwargs):  # noqa: ANN002, ANN003
            github.set_issue_labels(issue_number, ("agent/automated-review-passed",))
            return True, _make_pr_context(branch=branch, number=issue_number)

        monkeypatch.setattr(merge_queue_module, "_wait_for_checks_green", revoke_before_merge)

    config = _make_config(
        auto_merge=False,
        require_verifier_pass=True,
        auto_sign_off=False,
        merge_check_timeout_seconds=0,
    )
    process_runner = FakeProcessRunner(responses=_git_state_responses(branch, head_sha))
    exit_code, outcomes = process_merge_queue(
        repo_path=tmp_path,
        config=config,
        github_client=github,
        process_runner=process_runner,
        supervisor_agent="auto",
    )

    assert exit_code == 0
    assert [outcome.issue_number for outcome in outcomes] == [issue_number]
    assert outcomes[0].action == expected_action
    assert verification_calls == [issue_number]
    assert rebase_calls == [issue_number]
    prd_after_queue = archive_path.read_text(encoding="utf-8")
    assert prd_after_queue == prd_text
    assert AWAITING_HUMAN_BANNER in prd_after_queue
    assert "- [ ] decision 1: answered by a human" in prd_after_queue
    merge_calls = [call for call in github.calls if call["method"] == "merge_pull_request"]
    assert (len(merge_calls) == 1) is (expected_action == "merged")
    assert not any(
        call["method"] == "edit_issue_labels"
        and "validation/verifier-passed" in call.get("add", [])
        for call in github.calls
    )


def _git_state_responses(branch: str, head_sha: str) -> dict[tuple[str, ...], CommandResult]:
    """Fake git 的最小状态：HEAD、当前分支与 PR diff，让真实 rebase 与禁改扫描能跑通。"""
    command_outputs = {
        ("git", "rev-parse", "HEAD"): f"{head_sha}\n",
        ("git", "branch", "--show-current"): f"{branch}\n",
        ("git", "diff", "--name-only", f"origin/main...{head_sha}"): "src/main.py\n",
    }
    return {
        command: CommandResult(command=command, return_code=0, stdout=stdout_text, stderr="")
        for command, stdout_text in command_outputs.items()
    }


def test_archived_prd_awaiting_human_holds_until_the_human_answers(tmp_path, worktree_path) -> None:
    """rv-5：已归档但人审未答的 PRD 让自动合并停在"等人验收"，人回答后下一轮才继续。

    PRD 在交付时就归档，hold 若只看 pending 路径，verifier 通过、签核完成的 PR
    会被直接合并——等于由自动化代替人行使验收权。两轮都走 ``process_merge_queue``，
    PRD 是 worktree 里的真实文件，解析走本机安装的 prd skill。
    """
    branch = "issue-88"
    head_sha = "deadbeef"
    issue = IssueSummary(
        number=88,
        title="Archived PRD awaiting human review",
        url="https://github.com/example/repo/issues/88",
        body="PRD path: `tasks/pending/review.md`",
        labels=("agent/automated-review-passed", "validation/verifier-passed"),
    )
    github = FakeGitHubClient()
    github.set_list_issues_by_label_result([issue])
    github._issue_labels[88] = issue.labels
    github.set_pr_context(
        branch,
        PullRequestContext(
            pr_url="https://github.com/example/repo/pull/88",
            branch=branch,
            head_sha=head_sha,
            base_sha="base1234",
            mergeable=True,
            checks_state="SUCCESS",
            number=88,
            body=_TICKED_BODY,
            is_draft=False,
        ),
    )
    branch_comment = f"Build complete on PR Branch: `{branch}`."
    github._issue_comments[88] = [branch_comment]
    github._issue_comment_entries[88] = [(1, branch_comment)]
    archive_path = worktree_path / "tasks" / "archive" / "review.md"
    archive_path.parent.mkdir(parents=True)
    archive_path.write_text(
        build_acceptance_prd(AWAITING_HUMAN_BANNER, human_marks=(" ",)), encoding="utf-8"
    )
    config = _make_config(require_verifier_pass=True)

    def run_merge_queue_pass(pass_label: str):
        """跑一轮真实入口，返回本轮 outcome 与 fake 客户端的调用记录。"""
        process_runner = FakeProcessRunner(responses=_git_state_responses(branch, head_sha))
        github_calls_before = len(github.calls)
        exit_code, outcomes = process_merge_queue(
            repo_path=tmp_path,
            config=config,
            github_client=github,
            process_runner=process_runner,
            supervisor_agent="auto",
        )
        github_methods = [call["method"] for call in github.calls[github_calls_before:]]
        print(f"== {pass_label} ==")
        print(f"exit_code={exit_code} outcomes={[outcome.action for outcome in outcomes]}")
        print(f"github calls: {github_methods}")
        print(f"process calls: {[' '.join(command) for command in process_runner.calls]}")
        return [outcome.action for outcome in outcomes], github_methods, process_runner.calls

    print("PRD before round 1:", archive_path.read_text(encoding="utf-8"), sep="\n")
    first_actions, first_github_methods, first_process_calls = run_merge_queue_pass("round 1")
    assert first_actions == ["skipped_human_review"]
    assert "merge_pull_request" not in first_github_methods
    assert first_process_calls == []  # 零 rebase、零验证命令

    # 人在 PR 分支上回答：勾上人审项、横幅改为已验收；下一轮从磁盘重新读到。
    archive_path.write_text(
        build_acceptance_prd(ACCEPTED_BANNER, human_marks=("x",)), encoding="utf-8"
    )
    print("PRD before round 2:", archive_path.read_text(encoding="utf-8"), sep="\n")
    second_actions, second_github_methods, second_process_calls = run_merge_queue_pass("round 2")
    assert second_actions != ["skipped_human_review"]
    assert ["git", "rebase", "origin/main"] in second_process_calls
    assert second_actions == ["merged"]
    assert second_github_methods.count("merge_pull_request") == 1


@pytest.mark.parametrize("lost_reply", [False, True])
def test_verifier_passed_then_full_path_merges(
    tmp_path, worktree_path, monkeypatch, lost_reply
) -> None:
    """Full happy path: verifier green → tick sign-off → rebase ok → verify green
    → forbidden path clean → checks green → squash merge + audit comment."""
    cfg = _make_config(require_verifier_pass=True)
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    branch = "issue-99"
    pr = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/99",
        branch=branch,
        head_sha="deadbeef",
        base_sha="base1234",
        mergeable=True,
        checks_state="SUCCESS",
        number=99,
        body=_UNTICKED_BODY,
        is_draft=False,
    )
    github.set_pr_context(branch, pr)
    issue = _make_issue(
        number=99, labels=("agent/automated-review-passed", "validation/verifier-passed")
    )
    github._issue_labels[99] = issue.labels
    github.set_list_issues_by_label_result([issue])

    # Pre-load comments with a "PR Branch: `issue-99`" marker so pr_branch is found.
    branch_marker_comment = "Build complete on PR Branch: `issue-99`."
    github._issue_comments[99] = [branch_marker_comment]
    github._issue_comment_entries[99] = [(1, branch_marker_comment)]

    def fake_run_verification(*args, **kwargs):  # noqa: ARG001,ANN002,ANN003
        from backend.core.shared.models.agent_runner import CommandResult

        return [
            CommandResult(command=("git", "diff", "--check"), return_code=0, stdout="", stderr="")
        ]

    monkeypatch.setattr(merge_queue_module, "run_verification", fake_run_verification)
    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **kwargs: [])
    monkeypatch.setattr(
        merge_queue_module, "_diff_paths", lambda *args, **kwargs: (["src/main.py"], False)
    )

    from dataclasses import replace
    from backend.core.use_cases import merge_receipt

    monkeypatch.setattr(merge_receipt, "state_home", lambda: tmp_path)
    send = github.merge_pull_request

    def timeout(*args, **kwargs):
        send(*args, **kwargs)
        raise TimeoutError("lost response")

    if lost_reply:
        monkeypatch.setattr(github, "merge_pull_request", timeout)

    def run_queue():
        return process_merge_queue(
            repo_path=tmp_path,
            config=cfg,
            github_client=github,
            process_runner=runner,
            supervisor_agent="auto",
        )

    exit_code, outcomes = run_queue()
    if lost_reply:
        assert outcomes[0].action == "needs_reconciliation"
        assert run_queue()[1][0].action == "needs_reconciliation"
        github._merged_prs[branch] = pr.pr_url
        merged = replace(pr, merge_commit_sha="3" * 40, merged_base=cfg.git.base_branch)
        github.set_pr_context(branch, replace(merged, head_sha="e" * 40))
        assert run_queue()[1][0].action == "needs_reconciliation"
        github.set_pr_context(branch, merged)
        exit_code, outcomes = run_queue()
    assert exit_code == 0
    assert len(outcomes) == 1
    assert outcomes[0].action == "merged"

    merge_calls = [c for c in github.calls if c.get("method") == "merge_pull_request"]
    assert len(merge_calls) == 1
    assert merge_calls[0]["method_kwarg"] == "squash"
    assert merge_calls[0]["pr_number"] == 99
    assert merge_calls[0]["expected_head"] == pr.head_sha

    body_updates = [c for c in github.calls if c.get("method") == "update_pull_request_body"]
    assert len(body_updates) == 1
    assert "- [x] rv-1" in body_updates[0]["body"]
    assert "- [x] rv-2" in body_updates[0]["body"]


def test_idempotent_no_duplicate_sign_off_comment(tmp_path, worktree_path, monkeypatch) -> None:
    """If a previous run already produced an ``kc:auto-sign-off`` comment,
    the merge queue must NOT post another one — that is the crash-re-entry guarantee."""
    cfg = _make_config(require_verifier_pass=False)
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    branch = "issue-77"
    pr = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/77",
        branch=branch,
        head_sha="sha1",
        base_sha="base1",
        mergeable=True,
        checks_state="SUCCESS",
        number=77,
        body=_UNTICKED_BODY,
        is_draft=False,
    )
    github.set_pr_context(branch, pr)
    issue = _make_issue(number=77, labels=("agent/automated-review-passed",))
    github._issue_labels[77] = issue.labels
    branch_comment = "Build complete on PR Branch: `issue-77`."
    github._issue_comments[77] = [branch_comment, "<!-- kc:auto-sign-off previous -->"]
    github._issue_comment_entries[77] = [
        (1, branch_comment),
        (2, "<!-- kc:auto-sign-off previous -->"),
    ]
    github.set_list_issues_by_label_result([issue])

    monkeypatch.setattr(merge_queue_module, "run_verification", lambda *a, **kw: [])
    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **kw: [])
    monkeypatch.setattr(
        merge_queue_module, "_diff_paths", lambda *args, **kwargs: (["src/main.py"], False)
    )

    process_merge_queue(
        repo_path=tmp_path,
        config=cfg,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    # Body still gets ticked (idempotent at the body level), but no comment is added.
    body_updates = [c for c in github.calls if c["method"] == "update_pull_request_body"]
    assert len(body_updates) == 1
    added_comments = github._issue_comments.get(77, [])
    auto_signoff_comment_count = sum(
        1 for body in added_comments if "## Autopilot auto sign-off" in body
    )
    # Two baseline comments + zero auto-sign-off comments.
    assert auto_signoff_comment_count == 0


def test_forbidden_path_blocks_and_comments(tmp_path, worktree_path, monkeypatch) -> None:
    """Forbidden path hit must transition to ``agent/blocked`` and not merge."""
    cfg = _make_config(merge_check_timeout_seconds=0)
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    branch = "issue-12"
    pr = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/12",
        branch=branch,
        head_sha="x",
        base_sha="y",
        mergeable=True,
        checks_state="SUCCESS",
        number=12,
        body="",
        is_draft=False,
    )
    github.set_pr_context(branch, pr)
    issue = _make_issue(number=12, labels=("agent/automated-review-passed",))
    github._issue_labels[12] = issue.labels
    github._issue_comments[12] = ["Build complete on PR Branch: `issue-12`."]
    github._issue_comment_entries[12] = [(1, "Build complete on PR Branch: `issue-12`.")]
    github.set_list_issues_by_label_result([issue])

    monkeypatch.setattr(merge_queue_module, "run_verification", lambda *a, **kw: [])
    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **kw: [])
    monkeypatch.setattr(merge_queue_module, "_diff_paths", lambda *a, **kw: ([".env"], False))

    process_merge_queue(
        repo_path=tmp_path,
        config=cfg,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    merge_calls = [c for c in github.calls if c["method"] == "merge_pull_request"]
    assert merge_calls == []
    label_calls = [c for c in github.calls if c["method"] == "edit_issue_labels"]
    blocked_adds = [c for c in label_calls if "agent/blocked" in c.get("add", [])]
    assert any(c["issue_number"] == 12 for c in blocked_adds)
    comments = github._issue_comments.get(12, [])
    assert any("Forbidden Path" in body for body in comments)


def test_verification_red_does_not_merge(tmp_path, worktree_path, monkeypatch) -> None:
    """A failing verification command must short-circuit before the merge call."""
    cfg = _make_config(merge_check_timeout_seconds=0)
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    branch = "issue-33"
    pr = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/33",
        branch=branch,
        head_sha="a",
        base_sha="b",
        mergeable=True,
        checks_state="SUCCESS",
        number=33,
        body="",
        is_draft=False,
    )
    github.set_pr_context(branch, pr)
    issue = _make_issue(number=33, labels=("agent/automated-review-passed",))
    github._issue_labels[33] = issue.labels
    github._issue_comments[33] = ["Build complete on PR Branch: `issue-33`."]
    github.set_list_issues_by_label_result([issue])

    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **kw: [])

    from backend.core.shared.models.agent_runner import CommandResult

    def fake_run_verification_red(*args, **kwargs):  # noqa: ARG001
        return [
            CommandResult(
                command=("bash", "-lc", "git diff --check"), return_code=1, stdout="", stderr="boom"
            )
        ]

    monkeypatch.setattr(merge_queue_module, "run_verification", fake_run_verification_red)
    monkeypatch.setattr(merge_queue_module, "_diff_paths", lambda *a, **kw: ["src/main.py"])

    process_merge_queue(
        repo_path=tmp_path,
        config=cfg,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    merge_calls = [c for c in github.calls if c["method"] == "merge_pull_request"]
    assert merge_calls == []
    comments = github._issue_comments.get(33, [])
    assert any("Verification Failed" in body for body in comments)


def test_tick_sign_off_checklist_helper() -> None:
    """Unit test for the deterministic checklist-ticking helper."""
    assert _tick_sign_off_checklist(_UNTICKED_BODY) is not None
    ticked = _tick_sign_off_checklist(_UNTICKED_BODY)
    assert ticked is not None
    assert "- [x] rv-1" in ticked
    assert "- [x] rv-2" in ticked
    # Idempotent: ticking an already-ticked body returns None (no change).
    assert _tick_sign_off_checklist(_TICKED_BODY) is None
    # No checklist → returns None.
    assert _tick_sign_off_checklist("") is None


def test_auto_sign_off_warns_when_block_marker_is_unreadable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """读不懂的签收区块不能被静默跳过：自动勾选必须留下可诊断的警告。"""
    legacy_body = (
        "<!-- iar:realistic-validation version=1 total=2 -->\n"
        "- [ ] rv-1: first checklist behaviour\n"
        "- [ ] rv-2: second checklist behaviour\n"
        "<!-- iar:realistic-validation-end -->"
    )
    github = FakeGitHubClient()
    request = merge_queue_module._AutoSignOffRequest(
        issue=IssueSummary(
            number=42,
            title="Demo",
            url="https://github.com/example/repo/issues/42",
            body="",
            labels=(),
        ),
        pr_number=7,
        pr_branch="issue-42",
        pr_body=legacy_body,
        comments=[],
        github_client=github,
        scoped_prd_auto_merge=False,
    )

    with caplog.at_level(logging.WARNING):
        assert merge_queue_module._apply_auto_sign_off(request) is False

    assert [c for c in github.calls if c["method"] == "update_pull_request_body"] == []
    assert "cannot read" in caplog.text


def test_diff_unavailable_fails_closed(tmp_path, worktree_path, monkeypatch) -> None:
    """When ``_diff_paths`` reports ``diff_unavailable``, the merge queue must
    NOT proceed to the merge call. This is the security guarantee that
    forbidden-path scanning cannot silently pass when the canonical
    ``base...head`` diff cannot be computed (e.g. un-fetched base ref)."""
    cfg = _make_config(merge_check_timeout_seconds=0)
    github = FakeGitHubClient()
    runner = FakeProcessRunner()
    branch = "issue-44"
    pr = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/44",
        branch=branch,
        head_sha="head-sha",
        base_sha="base-sha",
        mergeable=True,
        checks_state="SUCCESS",
        number=44,
        body="",
        is_draft=False,
    )
    github.set_pr_context(branch, pr)
    issue = _make_issue(number=44, labels=("agent/automated-review-passed",))
    github._issue_labels[44] = issue.labels
    github._issue_comments[44] = ["Build complete on PR Branch: `issue-44`."]
    github._issue_comment_entries[44] = [(1, "Build complete on PR Branch: `issue-44`.")]
    github.set_list_issues_by_label_result([issue])

    monkeypatch.setattr(merge_queue_module, "run_verification", lambda *a, **kw: [])
    monkeypatch.setattr(merge_queue_module, "execute_rebase", lambda **kw: [])
    # Empty path list AND diff_unavailable=True — must block, not silently pass.
    monkeypatch.setattr(merge_queue_module, "_diff_paths", lambda *a, **kw: ([], True))

    exit_code, outcomes = process_merge_queue(
        repo_path=tmp_path,
        config=cfg,
        github_client=github,
        process_runner=runner,
        supervisor_agent="auto",
    )

    assert exit_code == 0  # fail-closed is not a queue crash
    assert len(outcomes) == 1
    assert outcomes[0].action == "blocked_diff_unavailable"

    merge_calls = [c for c in github.calls if c["method"] == "merge_pull_request"]
    assert merge_calls == []
    label_calls = [c for c in github.calls if c["method"] == "edit_issue_labels"]
    blocked_adds = [c for c in label_calls if "agent/blocked" in c.get("add", [])]
    assert any(c["issue_number"] == 44 for c in blocked_adds)
    comments = github._issue_comments.get(44, [])
    assert any("Diff Unavailable" in body for body in comments)


def test_merge_queue_gate_blocks_on_a_store_backed_takeover_hold(
    tmp_path, worktree_path, monkeypatch
) -> None:
    """闸门判定走**真实 SQLite 控制行**，而不是 monkeypatch 掉的 helper。

    monkeypatch ``autopilot_hold_blocks`` 只能证明"队列在正确的位置调用了闸门"；
    落闸本身（接管请求 CAS 置 ``autopilot_hold`` → 队列在 ``require_verifier_pass``
    关闭时仍然拒绝合并）必须由存储背书，FR-5 才有回归保护。
    """
    from backend.core.shared.interfaces.issue_run_control import (
        PHASE_VERIFIER,
        STATE_RUNNING,
        IssueRunControlRecord,
    )
    from backend.core.use_cases import agent_runner_issue_control as issue_control
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    branch = "issue-73"
    store = SqliteConsoleStore(tmp_path / "console.db")
    store.register_issue_run(
        IssueRunControlRecord(
            repo_id="repo-a",
            issue_number=73,
            run_id="run-1",
            head_sha="abc1234",
            phase=PHASE_VERIFIER,
            state=STATE_RUNNING,
            autopilot_hold=False,
            started_at="2026-10-12T00:00:00+00:00",
            pr_number=73,
        )
    )
    monkeypatch.setattr(issue_control, "resolve_issue_run_control", lambda: store)

    def _attempt() -> tuple[str, bool]:
        github = FakeGitHubClient()
        runner = FakeProcessRunner(responses=_git_state_responses(branch, "abc1234"))
        issue = IssueSummary(
            number=73,
            title="store backed hold",
            url="https://github.com/example/repo/issues/73",
            body="",
            labels=("agent/review",),
        )
        github.set_pr_context(branch, _make_pr_context(branch=branch, number=73))
        github._issue_comments[73] = [f"PR Branch: `{branch}`"]
        outcome = merge_queue_module._process_one(
            repo_path=tmp_path,
            config=_make_config(require_verifier_pass=False, auto_sign_off=False),
            issue=issue,
            github_client=github,
            process_runner=runner,
            supervisor_agent="auto",
            repo_id="repo-a",
        )
        merged = any(call.get("method") == "merge_pull_request" for call in github.calls)
        return outcome.action, merged

    # 对照：没有控制行落闸时，队列照常合并（闸门不是永远为真的挡箭牌）。
    assert _attempt() == ("merged", True)

    # 接管请求 CAS 落闸后，同一份配置（require_verifier_pass=false）必须停止合并。
    store.request_issue_takeover(
        repo_id="repo-a",
        issue_number=73,
        run_id="run-1",
        head_sha="abc1234",
        request_id="req-1",
        requested_at="2026-10-12T00:00:01+00:00",
    )
    assert store.has_autopilot_hold(repo_id="repo-a", issue_number=73) is True
    assert _attempt() == ("skipped_manual_takeover_hold", False)
