"""汇总独立视觉审查结果，限制返工次数。"""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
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


@dataclass(frozen=True)
class VisualInput:
    """可信清单中的必查项及本地完成敏感信息检查的图像快照。"""

    key: VisualStateKey
    actual: bytes | None
    reference: bytes | None


def run_visual_review(
    mode: VisualMode,
    captures: tuple[VisualInput, ...],
    round_number: int,
    approved_reviewer: Callable[[VisualInput, int], VisualAssessment] | None,
) -> VisualDecision:
    """整批核对图像后才允许调用独立审查适配器。

    Args:
        mode: 可信项目配置冻结的模式。
        captures: 从完整必查清单逐项构造，缺图时保留该项并传入空值。
        round_number: 初验为 1，复验为 2。
        approved_reviewer: 可信环境按授权目的地绑定的适配器，未获准时传 None。

    Returns:
        仅基于独立适配器返回的实际读取回执和结论生成的判定。
    """
    expected = frozenset(capture.key for capture in captures)
    incomplete = decide_visual_review(mode, expected, (), round_number)
    if mode == "off":
        return incomplete
    if approved_reviewer is None:
        return VisualDecision("SECURITY", mode == "required", False)
    if not _valid_captures(captures, expected):
        return incomplete

    assessments: list[VisualAssessment] = []
    for capture in captures:
        try:
            assessment = approved_reviewer(capture, round_number)
        except OSError:
            return VisualDecision("REVIEW_INCIDENT", mode == "required", False)
        # 已报告风险或审查故障时停止发送，避免后续超时覆盖原始结论。
        decision = decide_visual_review(mode, frozenset({capture.key}), (assessment,), round_number)
        if decision.verdict in ("SECURITY", "REVIEW_INCIDENT"):
            return decision
        if assessment.key != capture.key or assessment.round_number != round_number:
            return incomplete
        assessments.append(assessment)
    return decide_visual_review(mode, expected, tuple(assessments), round_number)


def _valid_captures(captures: tuple[VisualInput, ...], expected: frozenset[VisualStateKey]) -> bool:
    if len({key.revision for key in expected}) != 1 or len({key.state for key in expected}) != len(
        captures
    ):
        return False
    for capture in captures:
        key = capture.key
        if not key.state.strip() or not key.revision.strip():
            return False
        if not capture.actual or sha256(capture.actual).hexdigest() != key.actual_digest:
            return False
        if capture.reference is None:
            if key.reference_digest is not None:
                return False
        elif not capture.reference or sha256(capture.reference).hexdigest() != key.reference_digest:
            return False
    return True


def recheck_visual_review(
    mode: VisualMode,
    current: tuple[VisualInput, ...],
    assessments: tuple[VisualAssessment, ...],
    round_number: int,
) -> VisualDecision:
    """发布前按当前可信清单重算结论，不重新发图或消耗返工预算。

    Args:
        mode: 当前可信配置中的模式。
        current: 重新取得的完整状态、版本与图像快照。
        assessments: 可信存储中的独立审查结果。
        round_number: 当前要求的审查轮次。

    Returns:
        仅供发布复核的判定，保留安全和故障结论，禁止再次派发修复。
    """
    expected = frozenset(capture.key for capture in current)
    decision = decide_visual_review(mode, expected, assessments, round_number)
    if decision.verdict in (None, "SECURITY", "REVIEW_INCIDENT"):
        return decision
    if not _valid_captures(current, expected):
        return VisualDecision("INCONCLUSIVE", mode == "required", False)
    return VisualDecision(decision.verdict, decision.blocks_delivery, False)
