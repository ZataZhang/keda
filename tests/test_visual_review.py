"""验证视觉门禁的输入覆盖、优先级和返工预算。"""

from dataclasses import replace

import pytest

from backend.core.use_cases.visual_review import (
    VisualAssessment,
    VisualDecision,
    VisualStateKey,
    decide_visual_review,
)

_KEY = VisualStateKey("desktop", "tree-a", "actual", "reference")
_EXPECTED = frozenset({_KEY})
_PASS = VisualAssessment(_KEY, frozenset({"actual", "reference"}), "PASS", "PASS", round_number=1)
_BLOCKER = replace(_PASS, fidelity="BLOCKER")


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
        (replace(_BLOCKER, read_digests=frozenset({"actual"})),),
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
    review = VisualAssessment(mobile, frozenset({"actual"}), None, "NON-BLOCKING", round_number=1)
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
    review = replace(_BLOCKER, key=unreferenced, read_digests=frozenset({"actual"}))
    assert decide_visual_review("required", frozenset({unreferenced}), (review,), 1) == (
        VisualDecision("INCONCLUSIVE", True, False)
    )


def test_conflicting_captures_for_one_state_cannot_pass() -> None:
    changed = replace(_KEY, actual_digest="other")
    conflicting = replace(_PASS, key=changed, read_digests=frozenset({"other", "reference"}))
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
