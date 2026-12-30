"""隔离单次交付的只读审核线索，缺口记录没有放行权。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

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
