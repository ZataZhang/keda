"""隔离单次交付的只读审核线索，缺口记录没有放行权。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Literal

from backend.core.use_cases.repair_decision import RepairDecision, RepairRejected, strict_object
from backend.core.use_cases.verification_excerpts import safe_diagnostic


@dataclass(frozen=True)
class Finding:
    """稳定标识仅用于比较，旧回复用脱敏后的精确内容作保守匹配。"""

    key: str
    gap: str
    next_step: str

    @property
    def fingerprint(self) -> str:
        """持久化只保留摘要，不写入模型原文。"""
        return hashlib.sha256(self.key.encode()).hexdigest()[:24]

    def payload(self) -> dict[str, str]:
        """渲染给受限会话，避免控制字符逃出数据区。"""
        return {"id": self.key, "gap": self.gap, "next": self.next_step}


def parse_findings(proof: str) -> tuple[Finding, ...]:
    """兼容旧单项合同，整组非法时保持未知。"""
    if not proof.startswith("UNKNOWN ") or len(proof) > 4096:
        return ()
    try:
        first = json.loads(proof.removeprefix("UNKNOWN "))
    except (ValueError, RecursionError):
        return ()
    if not isinstance(first, dict):
        return ()
    others = first.get("related", [])
    if not isinstance(others, list) or len(others) > 5:
        return ()
    batch: dict[str, Finding] = {}
    for entry in [first, *others]:
        if not isinstance(entry, dict):
            return ()
        gap, action = entry.get("gap"), entry.get("next")
        if (
            not isinstance(gap, str)
            or not gap.strip()
            or not isinstance(action, str)
            or not action.strip()
        ):
            return ()
        gap = " ".join(safe_diagnostic(gap).split())[:400]
        action = " ".join(safe_diagnostic(action).split())[:400]
        key = entry.get("id")
        if key is None:
            key = "legacy-" + hashlib.sha256(gap.encode()).hexdigest()[:16]
        if (
            not isinstance(key, str)
            or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,80}", key)
            or key in batch
        ):
            return ()
        batch[key] = Finding(key, gap, action)
    return tuple(batch.values())


@dataclass
class ReviewHistory:
    """保留未证明解决的线索，直到完整核实通过或本次执行链结束。"""

    seen: dict[str, Finding] = field(default_factory=dict)
    latest: tuple[str, ...] = ()
    round_number: int = 0
    counts: dict[str, int] = field(default_factory=dict)

    def observe(self, findings: tuple[Finding, ...], *, passed: bool) -> dict[str, object]:
        """返回本次节点可记录的非敏感事实，未提及不等于通过。"""
        self.round_number += 1
        current = tuple(f.key for f in findings)
        repeated = [f.fingerprint for f in findings if f.key in self.seen]
        resolved = [f.fingerprint for f in self.seen.values()] if passed else []
        if passed:
            self.seen.clear()
            self.counts.clear()
        self.seen.update((f.key, f) for f in findings)
        for key in current:
            self.counts[key] = self.counts.get(key, 0) + 1
        self.latest = current
        return {
            "review_round": self.round_number,
            "review_passed": passed,
            "finding_ids": [f.fingerprint for f in findings],
            "repeated_ids": repeated,
            "resolved_ids": resolved,
        }

    def context(self) -> list[dict[str, object]]:
        """最新一组优先，其余缺口仍需复核。"""
        ordered = dict.fromkeys((*self.latest, *reversed(self.seen)))
        return [
            {
                "id": key,
                "gap": self.seen[key].gap[:145],
                "latest": key in self.latest,
                "occurrences": self.counts[key],
            }
            for key in list(ordered)[:10]
        ]


@dataclass(frozen=True)
class PrdReview:
    """旧核实结论、新动作与协议错误互斥，不从空线索推断授权。"""

    status: Literal["legacy", "decision", "invalid"]
    findings: tuple[Finding, ...] = ()
    decision: RepairDecision | None = None
    error: str = ""


def parse_review(proof: str) -> PrdReview:
    """解析完整的监督回复，拒绝截断、冲突或隐藏在关联项中的动作。

    Args:
        proof: 未截断的最终回复。
    Returns:
        携带明确协议状态的结论。
    """
    if len(proof) > 4096:
        return PrdReview("invalid", error="监督回复超过 4096 字符")
    proof = proof.strip()
    if proof == "UNKNOWN":
        return PrdReview("legacy")
    if not proof.startswith("UNKNOWN ") or len(proof.splitlines()) != 1:
        return PrdReview("invalid", error="缺少完整的单行决定")
    try:
        fields = json.loads(proof[8:], object_pairs_hook=strict_object)
        findings = parse_findings(proof)
        if not findings or not isinstance(fields, dict):
            raise RepairRejected("缺口结构无效")
        allowed = {"id", "gap", "next"}
        if any(set(entry) - allowed for entry in fields.get("related", [])):
            raise RepairRejected("关联项不能附带动作")
        extra = {k: v for k, v in fields.items() if k not in allowed | {"related"}}
        if not extra:
            return PrdReview("legacy", findings)
        decision = RepairDecision.parse(extra)
        if decision.action == "pass":
            raise RepairRejected("通过与缺口冲突")
        return PrdReview("decision", findings, decision)
    except RepairRejected as exc:
        return PrdReview("invalid", error=str(exc))
    except (ValueError, RecursionError):
        return PrdReview("invalid", error="监督回复不是完整 JSON")
