"""汇总独立视觉审查结果，限制返工次数。"""

from dataclasses import dataclass
from typing import Literal

VisualMode = Literal["off", "report", "required"]
VisualVerdict = Literal[
    "PASS", "NON-BLOCKING", "BLOCKER", "INCONCLUSIVE", "REVIEW_INCIDENT", "SECURITY"
]


@dataclass(frozen=True)
class VisualStateKey:
    """由可信调用方固定的状态和输入，版本覆盖候选树、配置、模型及采集环境。"""

    state: str
    revision: str
    actual_digest: str
    reference_digest: str | None


@dataclass(frozen=True)
class VisualReadReceipt:
    """按图像用途分别记录适配器实际读到的摘要，未读取时留空。"""

    actual: str | None
    reference: str | None


@dataclass(frozen=True)
class VisualAssessment:
    """单状态分项结论，读取回执由图像适配器提供，不能从模型回复推断。"""

    key: VisualStateKey
    receipt: VisualReadReceipt
    fidelity: VisualVerdict | None
    quality: VisualVerdict
    round_number: int


@dataclass(frozen=True)
class VisualDecision:
    """仅表达视觉门禁的处置，不覆盖功能验证和安全策略。"""

    verdict: VisualVerdict | None
    blocks_delivery: bool
    request_repair: bool


def decide_visual_review(
    mode: VisualMode,
    expected: frozenset[VisualStateKey],
    assessments: tuple[VisualAssessment, ...],
    round_number: int,
) -> VisualDecision:
    """按必查状态和实际读取回执汇总结论，只有首轮明确偏差允许返工。

    Args:
        mode: 已冻结的审查模式。
        expected: 可信清单中的必查输入。
        assessments: 本轮独立审查结果。
        round_number: 初验为 1，复验为 2。

    Returns:
        本轮判定及对交付、返工的约束。

    Raises:
        ValueError: 模式或轮次超出协议。
    """
    if mode not in ("off", "report", "required") or round_number not in (1, 2):
        raise ValueError("视觉审查模式或轮次无效")
    if mode == "off":
        return VisualDecision(None, False, False)

    seen: set[VisualStateKey] = set()
    outcomes: set[VisualVerdict] = set()
    for assessment in assessments:
        key = assessment.key
        if assessment.round_number != round_number:
            outcomes.add("INCONCLUSIVE")
        if key in seen or not key.state.strip() or not key.revision.strip():
            outcomes.add("INCONCLUSIVE")
        seen.add(key)
        if (key.reference_digest is None) != (assessment.fidelity is None):
            outcomes.add("INCONCLUSIVE")
        if (
            not key.actual_digest.strip()
            or (key.reference_digest is not None and not key.reference_digest.strip())
            or assessment.receipt != VisualReadReceipt(key.actual_digest, key.reference_digest)
        ):
            outcomes.add("INCONCLUSIVE")
        if assessment.fidelity is not None:
            outcomes.add(assessment.fidelity)
        outcomes.add(assessment.quality)
    if (
        seen != expected
        or len({key.revision for key in seen}) != 1
        or len({key.state for key in seen}) != len(seen)
    ):
        outcomes.add("INCONCLUSIVE")

    priority: tuple[VisualVerdict, ...] = (
        "SECURITY",
        "REVIEW_INCIDENT",
        "INCONCLUSIVE",
        "BLOCKER",
        "NON-BLOCKING",
        "PASS",
    )
    if outcomes.difference(priority):
        outcomes.add("REVIEW_INCIDENT")
    verdict = next(level for level in priority if level in outcomes)
    return VisualDecision(
        verdict,
        mode == "required" and verdict not in ("PASS", "NON-BLOCKING"),
        mode == "required" and verdict == "BLOCKER" and round_number == 1,
    )
