"""验证视觉门禁的输入覆盖、优先级和返工预算。"""

from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, ValidationConfig
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_final_verification import (
    FinalVerificationRequest,
    ensure_final_verifier_verdict,
)
from backend.core.use_cases.agent_runner_validation import (
    ValidationEvidenceError,
    ensure_frontend_visual_evidence,
    list_evidence_upload_files,
)
from backend.core.use_cases.visual_review import (
    ApprovedVisualReviewer,
    VisualAssessment,
    VisualBatch,
    VisualBlocker,
    VisualDecision,
    VisualReadReceipt,
    VisualStateKey,
    decide_visual_review,
    recheck_visual_review,
)
from backend.infrastructure.process_runner import SubprocessRunner

_KEY = VisualStateKey("desktop", "tree-a", "actual", "reference")
_EXPECTED = frozenset({_KEY})
_PASS = VisualAssessment(
    _KEY, VisualReadReceipt("actual", "reference"), "PASS", "PASS", round_number=1
)
_FINDING = VisualBlocker(
    dimension="fidelity",
    basis="design",
    location="桌面看板侧栏",
    expected="侧栏在左侧",
    observed="侧栏在列表下方",
    evidence="获批桌面原型的左右分栏",
    impact="首屏无法访问筛选器",
    repair="恢复双列布局",
    recheck="按原视口复验筛选器位置",
)
_BLOCKER = replace(_PASS, fidelity="BLOCKER", blockers=(_FINDING,))


@pytest.mark.parametrize(
    "assessment",
    [
        replace(_BLOCKER, blockers=()),
        replace(_BLOCKER, blockers=(replace(_FINDING, basis="preference"),)),
        replace(_BLOCKER, blockers=(_FINDING, replace(_FINDING, recheck=" "))),
        replace(_BLOCKER, quality="BLOCKER"),
        replace(_PASS, blockers=(_FINDING,)),
        replace(_BLOCKER, blockers=(None,)),
    ],
)
def test_unsubstantiated_blockers_do_not_request_repair(assessment: VisualAssessment) -> None:
    """缺失、矛盾或偏好类依据不能派发修复，也不能让强制审查通过。"""
    for mode in ("report", "required"):
        assert decide_visual_review(mode, _EXPECTED, (assessment,), 1) == VisualDecision(
            "INCONCLUSIVE", mode == "required", False
        )


def test_each_blocking_dimension_has_its_own_evidence() -> None:
    """两个分项都有依据时才允许联合返工。"""
    quality = replace(_FINDING, dimension="quality", basis="interaction")
    review = replace(_BLOCKER, quality="BLOCKER", blockers=(_FINDING, quality))
    assert decide_visual_review("required", _EXPECTED, (review,), 1).request_repair


def test_repair_budget_and_modes() -> None:
    assert decide_visual_review("required", _EXPECTED, (_BLOCKER,), 1) == VisualDecision(
        "BLOCKER", True, True
    )
    recheck = replace(_BLOCKER, round_number=2)
    assert decide_visual_review("required", _EXPECTED, (recheck,), 2) == VisualDecision(
        "BLOCKER", True, False
    )
    assert decide_visual_review("report", _EXPECTED, (_BLOCKER,), 1) == VisualDecision(
        "BLOCKER", False, False
    )
    assert decide_visual_review("off", _EXPECTED, (), 1) == VisualDecision(None, False, False)
    with pytest.raises(ValueError):
        decide_visual_review("required", _EXPECTED, (_PASS,), 3)


@pytest.mark.parametrize(
    "reviews",
    [
        (),
        (_PASS, _PASS),
        (replace(_PASS, key=replace(_KEY, revision="stale")),),
        (replace(_BLOCKER, receipt=VisualReadReceipt("actual", None)),),
        (replace(_PASS, fidelity=None),),
    ],
)
def test_missing_or_stale_input_cannot_pass_or_trigger_repair(
    reviews: tuple[VisualAssessment, ...],
) -> None:
    assert decide_visual_review("required", _EXPECTED, reviews, 1) == VisualDecision(
        "INCONCLUSIVE", True, False
    )


def test_security_precedes_repair_and_quality_is_independent() -> None:
    mobile = replace(_KEY, state="mobile", reference_digest=None)
    review = VisualAssessment(
        mobile, VisualReadReceipt("actual", None), None, "NON-BLOCKING", round_number=1
    )
    expected = _EXPECTED | {mobile}
    assert decide_visual_review("required", expected, (_PASS, review), 1) == VisualDecision(
        "NON-BLOCKING", False, False
    )
    sensitive = replace(review, quality="SECURITY")
    assert decide_visual_review("required", expected, (_BLOCKER, sensitive), 1) == VisualDecision(
        "SECURITY", True, False
    )


def test_previous_round_cannot_authorize_recheck() -> None:
    recheck = replace(_PASS, round_number=2)
    assert decide_visual_review("required", _EXPECTED, (recheck,), 2) == VisualDecision(
        "PASS", False, False
    )
    assert decide_visual_review("required", _EXPECTED, (_PASS,), 2) == VisualDecision(
        "INCONCLUSIVE", True, False
    )


def test_unreferenced_layout_cannot_trigger_fidelity_repair() -> None:
    unreferenced = replace(_KEY, reference_digest=None)
    review = replace(_BLOCKER, key=unreferenced, receipt=VisualReadReceipt("actual", None))
    assert decide_visual_review("required", frozenset({unreferenced}), (review,), 1) == (
        VisualDecision("INCONCLUSIVE", True, False)
    )


def test_conflicting_captures_for_one_state_cannot_pass() -> None:
    changed = replace(_KEY, actual_digest="other")
    conflicting = replace(_PASS, key=changed, receipt=VisualReadReceipt("other", "reference"))
    decision = decide_visual_review("required", _EXPECTED | {changed}, (_PASS, conflicting), 1)
    assert decision == VisualDecision("INCONCLUSIVE", True, False)


@pytest.mark.parametrize("desktop", [_PASS, _BLOCKER])
def test_mixed_candidate_revisions_cannot_pass_or_trigger_repair(
    desktop: VisualAssessment,
) -> None:
    mobile = replace(_KEY, state="mobile", revision="tree-b")
    assessments = (desktop, replace(_PASS, key=mobile))
    decision = decide_visual_review("required", _EXPECTED | {mobile}, assessments, 1)
    assert decision == VisualDecision("INCONCLUSIVE", True, False)


@pytest.mark.parametrize("invalid_kind", ["empty", "symlink", "directory", "hardlink"])
def test_visual_artifacts_must_belong_to_the_worktree(tmp_path: Path, invalid_kind: str) -> None:
    """真实前端差异不能靠空图或链接通过，也不能将这些文件加入上传列表。"""
    worktree = tmp_path / "repo"
    worktree.mkdir()
    runner = SubprocessRunner()
    runner.run(["git", "init", "-q"], cwd=worktree)
    (worktree / "frontend-public").mkdir()
    (worktree / "frontend-public/page.tsx").write_text("export default 1", encoding="utf-8")
    issue = IssueSummary(
        number=42,
        title="UI",
        url="https://github.com/demo/app/issues/42",
        body="## Realistic Validation\n- [ ] screenshot",
        labels=(),
    )
    config = AppConfig(validation=ValidationConfig(evidence_dir="evidence"))
    outside = tmp_path / "outside"
    outside.mkdir()
    original = outside / "capture.png"
    original.write_bytes(b"outside")
    evidence = worktree / "evidence"
    capture = evidence / original.name
    try:
        if invalid_kind == "directory":
            evidence.symlink_to(outside, target_is_directory=True)
        else:
            evidence.mkdir()
            if invalid_kind == "empty":
                capture.touch()
            elif invalid_kind == "hardlink":
                capture.hardlink_to(original)
            else:
                capture.symlink_to(original)
    except PermissionError:
        pytest.skip("当前平台不允许创建测试链接")
    with pytest.raises(ValidationEvidenceError, match="no visual evidence"):
        ensure_frontend_visual_evidence(issue, worktree, config, runner)
    assert list_evidence_upload_files(worktree, config, issue) == []


@pytest.mark.parametrize("assessment", [_PASS, _BLOCKER])
def test_one_read_cannot_cover_identical_reference_and_actual(assessment: VisualAssessment) -> None:
    identical = replace(_KEY, reference_digest="actual")
    incomplete = replace(assessment, key=identical, receipt=VisualReadReceipt("actual", None))
    assert decide_visual_review("required", frozenset({identical}), (incomplete,), 1) == (
        VisualDecision("INCONCLUSIVE", True, False)
    )


def test_visual_receipts_must_match_each_role() -> None:
    swapped = replace(_PASS, receipt=VisualReadReceipt("reference", "actual"))
    assert decide_visual_review("required", _EXPECTED, (swapped,), 1) == VisualDecision(
        "INCONCLUSIVE", True, False
    )
    identical = replace(_KEY, reference_digest="actual")
    complete = replace(_PASS, key=identical, receipt=VisualReadReceipt("actual", "actual"))
    assert decide_visual_review("required", frozenset({identical}), (complete,), 1) == (
        VisualDecision("PASS", False, False)
    )


@pytest.mark.parametrize(
    ("scenario", "calls", "verdict"),
    [
        ("off", 0, None),
        ("unapproved", 0, "SECURITY"),
        ("changed", 0, "INCONCLUSIVE"),
        ("stale_grant", 0, "SECURITY"),
        ("wrong_mode", 0, "SECURITY"),
        ("wrong_round", 0, "SECURITY"),
        ("mutable", 0, "INCONCLUSIVE"),
        ("missing", 0, "INCONCLUSIVE"),
        ("omitted", 0, "INCONCLUSIVE"),
        ("substituted", 0, "INCONCLUSIVE"),
        ("extra", 0, "INCONCLUSIVE"),
        ("unread", 1, "INCONCLUSIVE"),
        ("timeout", 1, "REVIEW_INCIDENT"),
        ("security", 1, "SECURITY"),
        ("incident", 1, "REVIEW_INCIDENT"),
        ("two_valid", 2, "PASS"),
        ("valid", 1, "PASS"),
    ],
)
@pytest.mark.parametrize("mode", ["report", "required"])
def test_visual_batch_preflight(scenario: str, calls: int, verdict: str | None, mode: str) -> None:
    """整批先核对可信摘要和授权，适配器必须独立提供回执。"""
    from hashlib import sha256
    from unittest.mock import Mock

    from backend.core.use_cases.visual_review import VisualInput, run_visual_review

    actual = b"captured"
    reference = b"approved"
    key = replace(
        _KEY,
        actual_digest=sha256(actual).hexdigest(),
        reference_digest=sha256(reference).hexdigest(),
    )
    receipt = VisualReadReceipt(key.actual_digest, key.reference_digest)
    if scenario == "unread":
        receipt = VisualReadReceipt(None, None)
    reviewer = Mock(return_value=replace(_PASS, key=key, receipt=receipt))
    if scenario == "timeout":
        reviewer.side_effect = TimeoutError
    captures = (VisualInput(key, actual, reference),)
    if scenario in {"security", "incident", "two_valid"}:
        dialog = replace(key, state="dialog")
        captures += (VisualInput(dialog, actual, reference),)
        first = reviewer.return_value
        reviewer.side_effect = {
            "security": [replace(first, fidelity="SECURITY"), TimeoutError],
            "incident": [replace(first, quality="REVIEW_INCIDENT"), first],
            "two_valid": [first, replace(first, key=dialog)],
        }[scenario]
    if scenario in {"changed", "missing"}:
        captures += (
            VisualInput(
                replace(key, state="dialog"),
                b"modified" if scenario == "changed" else actual,
                None if scenario == "missing" else reference,
            ),
        )
    expected = frozenset(capture.key for capture in captures)
    if scenario == "omitted":
        expected |= {replace(key, state="dialog")}
    elif scenario == "substituted":
        expected = frozenset({replace(key, state="dialog")})
    elif scenario == "extra":
        captures += (replace(captures[0], key=replace(key, state="extra")),)
    elif scenario == "mutable":
        captures = (replace(captures[0], actual=bytearray(actual)),)
    grant = ApprovedVisualReviewer(mode, expected, 1, reviewer)
    if scenario == "stale_grant":
        grant = replace(grant, expected=frozenset({replace(key, revision="old")}))
    elif scenario == "wrong_mode":
        grant = replace(grant, mode="report" if mode == "required" else "required")
    elif scenario == "wrong_round":
        grant = replace(grant, round_number=2)
    decision = run_visual_review(
        "off" if scenario == "off" else mode,
        VisualBatch(expected, captures),
        1,
        None if scenario == "unapproved" else grant,
    )
    assert reviewer.call_count == calls
    assert decision.verdict == verdict
    assert decision.blocks_delivery == (mode == "required" and verdict not in {None, "PASS"})
    assert not decision.request_repair


@pytest.mark.parametrize("failure", ["exception", "empty", "bad_quality", "bad_key"])
@pytest.mark.parametrize(("mode", "blocks"), [("required", True), ("report", False)])
def test_unexpected_reviewer_error_is_reported_as_incident(
    failure: str, mode: str, blocks: bool
) -> None:
    """适配器异常、返回空结果或字段类型错误时，仅必选审查阻止交付，两种模式都不应触发代码返工。"""
    from hashlib import sha256
    from unittest.mock import Mock

    from backend.core.use_cases.visual_review import VisualInput, run_visual_review

    actual = b"captured"
    reference = b"approved"
    key = replace(
        _KEY,
        actual_digest=sha256(actual).hexdigest(),
        reference_digest=sha256(reference).hexdigest(),
    )
    reviewer = Mock(return_value=None)
    if failure == "bad_quality":
        reviewer.return_value = replace(_PASS, key=key, quality=["PASS"])
    elif failure == "bad_key":
        reviewer.return_value = replace(_PASS, key=None)
    elif failure == "exception":
        reviewer.side_effect = RuntimeError("adapter protocol failed")
    decision = run_visual_review(
        mode,
        VisualBatch(frozenset({key}), (VisualInput(key, actual, reference),)),
        1,
        ApprovedVisualReviewer(mode, frozenset({key}), 1, reviewer),
    )

    assert reviewer.call_count == 1
    assert decision == VisualDecision("REVIEW_INCIDENT", blocks, False)


@pytest.mark.parametrize(
    ("change", "verdict"),
    [
        ("unchanged", "PASS"),
        ("revision", "INCONCLUSIVE"),
        ("actual", "INCONCLUSIVE"),
        ("reference", "INCONCLUSIVE"),
        ("omitted", "INCONCLUSIVE"),
        ("duplicate", "INCONCLUSIVE"),
        ("missing", "INCONCLUSIVE"),
        ("round", "INCONCLUSIVE"),
        ("blocker", "BLOCKER"),
        ("security", "SECURITY"),
        ("invalid_round", "REVIEW_INCIDENT"),
        ("invalid_security", "SECURITY"),
    ],
)
@pytest.mark.parametrize("mode", ["required", "report"])
def test_release_rechecks_current_images(change: str, verdict: str, mode: str) -> None:
    """发布时对照当前字节和版本，旧通过结论不能覆盖变化，也不能再次触发返工。"""
    from hashlib import sha256

    from backend.core.use_cases.visual_review import VisualInput

    key = replace(
        _KEY,
        actual_digest=sha256(b"actual").hexdigest(),
        reference_digest=sha256(b"reference").hexdigest(),
    )
    capture = VisualInput(key, b"actual", b"reference")
    current = {
        "revision": (replace(capture, key=replace(key, revision="next")),),
        "actual": (replace(capture, actual=b"changed"),),
        "reference": (replace(capture, reference=b"changed"),),
        "duplicate": (capture, capture),
        "missing": (),
        "security": (),
    }.get(change, (capture,))
    assessment = replace(
        _PASS,
        key=key,
        receipt=VisualReadReceipt(key.actual_digest, key.reference_digest),
        blockers=(replace(_FINDING, dimension="quality"),) if change == "blocker" else (),
        quality={"security": "SECURITY", "blocker": "BLOCKER"}.get(change, "PASS"),
    )
    if change == "invalid_round":
        assessment = replace(assessment, round_number=True)
    elif change == "invalid_security":
        assessment = replace(assessment, quality="SECURITY", key=None)
    expected = frozenset({key})
    if change == "omitted":
        expected |= {replace(key, state="dialog")}
    decision = recheck_visual_review(
        mode, VisualBatch(expected, current), (assessment,), 2 if change == "round" else 1
    )
    assert decision == VisualDecision(verdict, mode == "required" and verdict != "PASS", False)


def _committed_candidate(tmp_path: Path, folder: str) -> SubprocessRunner:
    """建立已提交且工作区干净的候选分支。"""
    runner = SubprocessRunner()
    runner.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path)
    commit = ["git", "-c", "user.email=test@example.org", "-c", "user.name=Test", "commit"]
    runner.run([*commit, "--allow-empty", "-m", "base"], cwd=tmp_path)
    runner.run(["git", "checkout", "-qb", "candidate"], cwd=tmp_path)
    (tmp_path / folder).mkdir()
    (tmp_path / folder / "page.tsx").write_text("export default 1", encoding="utf-8")
    runner.run(["git", "add", folder], cwd=tmp_path)
    runner.run([*commit, "-m", "change"], cwd=tmp_path)
    return runner


@pytest.mark.parametrize("stage", [None, *PublishStage])
@pytest.mark.parametrize(
    ("scope", "blocked"),
    [
        (("off", "frontend-public"), False),
        (("report", "frontend-public"), False),
        (("required", "frontend-public"), True),
        (("required", "backend"), False),
    ],
)
def test_committed_visual_scope_without_trusted_receipts(
    tmp_path: Path, stage: PublishStage | None, scope: tuple[str, str], blocked: bool
) -> None:
    """初验、同提交缓存和快速发布均不得绕过当前强制视觉审查。"""
    from contextlib import nullcontext

    from backend.core.use_cases.run_agent_once import get_head_sha
    from backend.core.use_cases.run_verifier_agent import (
        VerifierUnavailableError,
        run_verifier_gate,
    )

    mode, folder = scope
    runner = _committed_candidate(tmp_path, folder)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=False, visual_review_mode=mode))
    issue = IssueSummary(number=7, title="UI", url="", body="PASS", labels=())
    outcome = (
        pytest.raises(VerifierUnavailableError, match="INCONCLUSIVE") if blocked else nullcontext()
    )
    if stage is None:
        with outcome:
            assert run_verifier_gate(issue, tmp_path, config, runner, "claude") is None
        return

    request = FinalVerificationRequest(
        issue=issue,
        worktree_path=tmp_path,
        config=config,
        process_runner=runner,
        selected_agent="claude",
        verified_sha=get_head_sha(tmp_path, runner) if stage is PublishStage.NORMAL else None,
        verifier_verdict=None,
        publish_stage=stage,
    )
    with outcome:
        assert ensure_final_verifier_verdict(request) is None


@pytest.mark.parametrize(
    ("change", "verdict", "reads"),
    [
        ("fixed", "PASS", 2),
        ("still_blocked", "BLOCKER", 2),
        ("stale", "INCONCLUSIVE", 1),
        ("baseline", "INCONCLUSIVE", 1),
        ("missing", "INCONCLUSIVE", 1),
        ("old_approval", "SECURITY", 1),
        ("no_budget", "BLOCKER", 1),
        ("error", "REVIEW_INCIDENT", 1),
    ],
)
def test_controlled_visual_repair(change: str, verdict: str, reads: int) -> None:
    """初验发现只能派发一次，复验不得缩小范围或复用旧版本与授权。"""
    from hashlib import sha256

    from backend.core.use_cases.visual_review import (
        VisualInput,
        VisualReviewAttempt,
        VisualRound,
        review_with_visual_repair,
    )

    calls: list[int] = []
    repairs: list[VisualRound] = []

    def attempt(revision: str, phase: int) -> VisualReviewAttempt:
        """模拟可信端分别采集与授权。"""
        actual = revision.encode()
        key = replace(
            _KEY,
            revision=revision,
            actual_digest=sha256(actual).hexdigest(),
            reference_digest=sha256(b"design").hexdigest(),
        )
        batch = VisualBatch(frozenset({key}), (VisualInput(key, actual, b"design"),))

        def review(capture: VisualInput, current: int) -> VisualAssessment:
            """按轮次提供带读取依据的独立结果。"""
            calls.append(current)
            return replace(
                _BLOCKER if current == 1 or change == "still_blocked" else _PASS,
                key=capture.key,
                receipt=VisualReadReceipt(key.actual_digest, key.reference_digest),
                round_number=current,
            )

        return VisualReviewAttempt(
            batch, ApprovedVisualReviewer("required", batch.expected, phase, review)
        )

    initial = attempt("old:base", 1)

    def repair(first: VisualRound) -> VisualReviewAttempt:
        """模拟已有受控修复通道。"""
        repairs.append(first)
        if change == "error":
            raise RuntimeError("repair unavailable")
        if change == "stale":
            return initial
        retry = attempt("new:other" if change == "baseline" else "new:base", 2)
        if change == "old_approval":
            return replace(retry, reviewer=initial.reviewer)
        if change == "missing":
            return replace(retry, batch=replace(retry.batch, captures=()))
        return retry

    history = review_with_visual_repair(
        "required", initial, None if change == "no_budget" else repair
    )
    assert history[0].assessments[0].blockers == (_FINDING,)
    assert history[-1].decision == VisualDecision(verdict, verdict != "PASS", False)
    assert repairs == ([] if change == "no_budget" else [history[0]])
    assert calls == [1, 2][:reads]
