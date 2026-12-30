"""汇总独立视觉审查结果，限制返工次数。"""

from collections.abc import Callable
from dataclasses import dataclass, replace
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
class VisualBlocker:
    """单项硬性偏差的依据、影响和可复验的修复要求。"""

    dimension: Literal["fidelity", "quality"]
    basis: Literal["design", "rule", "interaction"]
    location: str
    expected: str
    observed: str
    evidence: str
    impact: str
    repair: str
    recheck: str


@dataclass(frozen=True)
class VisualAssessment:
    """单状态分项结论，读取回执由图像适配器提供，不能从模型回复推断。"""

    key: VisualStateKey
    receipt: VisualReadReceipt
    fidelity: VisualVerdict | None
    quality: VisualVerdict
    round_number: int
    blockers: tuple[VisualBlocker, ...] = ()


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
    if (
        mode not in ("off", "report", "required")
        or type(round_number) is not int
        or round_number not in (1, 2)
    ):
        raise ValueError("视觉审查模式或轮次无效")
    if mode == "off":
        return VisualDecision(None, False, False)

    seen: set[VisualStateKey] = set()
    outcomes: set[VisualVerdict] = set()
    for assessment in assessments:
        if not isinstance(assessment, VisualAssessment):
            outcomes.add("REVIEW_INCIDENT")
            continue
        key = assessment.key
        if not (
            isinstance(key, VisualStateKey)
            and isinstance(key.state, str)
            and isinstance(key.revision, str)
            and isinstance(key.actual_digest, str)
            and isinstance(key.reference_digest, str | None)
            and isinstance(assessment.quality, str)
            and isinstance(assessment.fidelity, str | None)
            and type(assessment.round_number) is int
        ):
            # 外部结果和缓存可能只满足外层类型，先保留安全告警再拒绝损坏字段。
            outcomes.add(
                "SECURITY"
                if "SECURITY" in (assessment.quality, assessment.fidelity)
                else "REVIEW_INCIDENT"
            )
            continue
        # 两项评价各自举证，不能用还原度发现代替质量问题或用偏好触发返工。
        blocked = {
            dimension
            for dimension in ("fidelity", "quality")
            if getattr(assessment, dimension) == "BLOCKER"
        }
        if (
            not isinstance(assessment.blockers, tuple)
            or any(
                not isinstance(finding, VisualBlocker)
                or finding.dimension not in ("fidelity", "quality")
                or finding.basis not in ("design", "rule", "interaction")
                or (finding.basis == "design" and key.reference_digest is None)
                or not all(
                    isinstance(detail, str) and detail.strip()
                    for detail in (
                        finding.location,
                        finding.expected,
                        finding.observed,
                        finding.evidence,
                        finding.impact,
                        finding.repair,
                        finding.recheck,
                    )
                )
                for finding in assessment.blockers
            )
            or {finding.dimension for finding in assessment.blockers} != blocked
        ):
            outcomes.add("INCONCLUSIVE")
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


@dataclass(frozen=True)
class VisualBatch:
    """分别保存可信基线固定的必查输入与采集结果，漏采不能缩小审查范围。"""

    expected: frozenset[VisualStateKey]
    captures: tuple[VisualInput, ...]

    def is_complete(self) -> bool:
        """检查所有必查状态恰好出现一次，并逐图核对摘要。"""
        expected = self.expected
        captures = self.captures
        if not isinstance(expected, frozenset) or not isinstance(captures, tuple):
            return False
        if expected != frozenset(capture.key for capture in captures):
            return False
        if len({key.revision for key in expected}) != 1 or len(
            {key.state for key in expected}
        ) != len(captures):
            return False
        for capture in captures:
            key = capture.key
            if not key.state.strip() or not key.revision.strip():
                return False
            if (
                not isinstance(capture.actual, bytes)
                or not capture.actual
                or sha256(capture.actual).hexdigest() != key.actual_digest
            ):
                return False
            if capture.reference is None:
                if key.reference_digest is not None:
                    return False
            elif (
                not isinstance(capture.reference, bytes)
                or not capture.reference
                or sha256(capture.reference).hexdigest() != key.reference_digest
            ):
                return False
        return True


@dataclass(frozen=True)
class ApprovedVisualReviewer:
    """可信环境完成敏感检查后，仅向指定批次和轮次开放固定目的地的调用。"""

    mode: VisualMode
    expected: frozenset[VisualStateKey]
    round_number: int
    review: Callable[[VisualInput, int], VisualAssessment]


def run_visual_review(
    mode: VisualMode,
    batch: VisualBatch,
    round_number: int,
    approved_reviewer: ApprovedVisualReviewer | None,
) -> VisualDecision:
    """整批核对图像后才允许调用独立审查适配器。

    Args:
        mode: 可信项目配置冻结的模式。
        batch: 来自可信基线的必查清单及单独采集的图像。
        round_number: 初验为 1，复验为 2。
        approved_reviewer: 可信环境按授权目的地绑定的适配器，未获准时传 None。

    Returns:
        仅基于独立适配器返回的实际读取回执和结论生成的判定。
    """
    expected = batch.expected
    incomplete = decide_visual_review(mode, expected, (), round_number)
    if mode == "off":
        return incomplete
    if (
        not isinstance(approved_reviewer, ApprovedVisualReviewer)
        or approved_reviewer.mode != mode
        or not isinstance(approved_reviewer.expected, frozenset)
        or approved_reviewer.expected != expected
        or type(approved_reviewer.round_number) is not int
        or approved_reviewer.round_number != round_number
    ):
        return VisualDecision("SECURITY", mode == "required", False)
    if not batch.is_complete():
        return incomplete

    assessments: list[VisualAssessment] = []
    for capture in batch.captures:
        try:
            assessment = approved_reviewer.review(capture, round_number)
        except Exception:  # noqa: BLE001 - 外部适配器故障必须成为可呈递的审查事件
            return VisualDecision("REVIEW_INCIDENT", mode == "required", False)
        # 已报告风险或审查故障时停止发送，避免后续超时覆盖原始结论。
        decision = decide_visual_review(mode, frozenset({capture.key}), (assessment,), round_number)
        if decision.verdict in ("SECURITY", "REVIEW_INCIDENT"):
            return decision
        if assessment.key != capture.key or assessment.round_number != round_number:
            return incomplete
        assessments.append(assessment)
    return decide_visual_review(mode, expected, tuple(assessments), round_number)


def recheck_visual_review(
    mode: VisualMode,
    batch: VisualBatch,
    assessments: tuple[VisualAssessment, ...],
    round_number: int,
) -> VisualDecision:
    """发布前按当前可信清单重算结论，不重新发图或消耗返工预算。

    Args:
        mode: 当前可信配置中的模式。
        batch: 重新取得的完整状态、版本与图像快照。
        assessments: 可信存储中的独立审查结果。
        round_number: 当前要求的审查轮次。

    Returns:
        仅供发布复核的判定，保留安全和故障结论，禁止再次派发修复。
    """
    expected = batch.expected
    decision = decide_visual_review(mode, expected, assessments, round_number)
    if decision.verdict in (None, "SECURITY", "REVIEW_INCIDENT"):
        return decision
    if not batch.is_complete():
        return VisualDecision("INCONCLUSIVE", mode == "required", False)
    return VisualDecision(decision.verdict, decision.blocks_delivery, False)


@dataclass(frozen=True)
class VisualRound:
    """保留每轮独立结论和分项依据，不在返工记录中复制图像。"""

    decision: VisualDecision
    assessments: tuple[VisualAssessment, ...]


@dataclass(frozen=True)
class VisualReviewAttempt:
    """由可信采集端和授权端分别提供本轮输入与独立审查能力。"""

    batch: VisualBatch
    reviewer: ApprovedVisualReviewer | None

    def evaluate(self, mode: VisualMode, round_number: int) -> VisualRound:
        """在现有授权检查之后记录独立适配器返回的逐状态依据。

        Args:
            mode: 首轮固定的项目模式。
            round_number: 初验或复验轮次。

        Returns:
            本轮判定及已取得的分项记录。
        """
        records: list[VisualAssessment] = []
        reviewer = self.reviewer
        if isinstance(reviewer, ApprovedVisualReviewer):
            original_review = reviewer.review

            def record(capture: VisualInput, current_round: int) -> VisualAssessment:
                """保留原始审查结果，避免为了生成返工说明再次发图。"""
                assessment = original_review(capture, current_round)
                if isinstance(assessment, VisualAssessment):
                    records.append(assessment)
                return assessment

            reviewer = replace(reviewer, review=record)
        decision = run_visual_review(mode, self.batch, round_number, reviewer)
        return VisualRound(decision, tuple(records))


def review_with_visual_repair(
    mode: VisualMode,
    initial: VisualReviewAttempt,
    repair_and_recapture: Callable[[VisualRound], VisualReviewAttempt] | None,
) -> tuple[VisualRound, ...]:
    """仅在首轮明确阻断且仍有返工预算时，交给受控修复端一次。

    Args:
        mode: 首轮固定的项目模式。
        initial: 已固定范围的首轮输入。
        repair_and_recapture: 修复并重新采集和授权的入口，预算不足时传空。

    Returns:
        按时间排列的记录。末轮为最终结论，调用方不可再次派发修复。
    """
    first = initial.evaluate(mode, 1)
    if not first.decision.request_repair:
        return (first,)
    first = replace(first, decision=replace(first.decision, request_repair=False))
    if repair_and_recapture is None:
        return (first,)
    try:
        retry = repair_and_recapture(first)
    except Exception:  # noqa: BLE001 - 修复端异常时保留初验依据，禁止再次派发
        return first, VisualRound(VisualDecision("REVIEW_INCIDENT", True, False), ())

    # 只允许候选提交变化，基线、环境和逐状态参考图均沿用初验。
    original = {key.state: key for key in initial.batch.expected}
    if not isinstance(retry, VisualReviewAttempt) or not retry.batch.is_complete():
        return first, VisualRound(VisualDecision("INCONCLUSIVE", True, False), ())
    updated = {key.state: key for key in retry.batch.expected}
    if original.keys() != updated.keys():
        return first, VisualRound(VisualDecision("INCONCLUSIVE", True, False), ())
    for state, before in original.items():
        after = updated[state]
        candidate, separator, context = before.revision.partition(":")
        new_candidate, _, new_context = after.revision.partition(":")
        if (
            not separator
            or not context
            or not candidate
            or not new_candidate
            or candidate == new_candidate
            or context != new_context
            or before.reference_digest != after.reference_digest
        ):
            return first, VisualRound(VisualDecision("INCONCLUSIVE", True, False), ())
    return first, retry.evaluate(mode, 2)
