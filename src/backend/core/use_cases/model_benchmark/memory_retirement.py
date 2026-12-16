"""按独立来源复核外部留出实验，建议不改动执行配置。"""

from __future__ import annotations

from collections import defaultdict
from statistics import mean
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class _Observation(BaseModel):
    """同一来源、题目和轮次下的一侧完整记录。"""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    passed: bool
    required_ok: bool
    cost_usd: float = Field(ge=0)
    takeover: bool
    active_minutes: float = Field(ge=0)
    wait_minutes: float = Field(ge=0)


class _Pair(BaseModel):
    """完整工作流 D 和移除某能力后的路径。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(min_length=1)
    repeat: int = Field(ge=1)
    baseline: _Observation
    candidate: _Observation


class _Study(BaseModel):
    """调用方声明的预注册条件与独立留出证据。"""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    model: str = Field(min_length=1, max_length=128)
    scenario: str = Field(min_length=1, max_length=128)
    candidate_arm: Literal["B", "C"]
    preregistered: Literal[True]
    independent_holdout: Literal[True]
    min_sources: int = Field(ge=2)
    repeats: int = Field(ge=1)
    margin_pp: float = Field(ge=0, le=100)
    max_extra_wait_minutes: float = Field(ge=0)
    pairs: list[_Pair]


def review_holdout(evidence: dict) -> dict:
    """按来源取配对通过率差范围，成本按合格次数归一化。"""
    try:
        study = _Study.model_validate(evidence)
    except ValidationError:
        return {"decision": "unknown", "reason": "留出记录不完整或缺少预注册条件"}
    result = {
        "model": study.model,
        "scenario": study.scenario,
        "candidate_arm": study.candidate_arm,
        "decision": "unknown",
    }
    sources = defaultdict(list)
    for pair in study.pairs:
        sources[pair.source].append(pair)
    result["sources"] = len(sources)
    if len(sources) < study.min_sources or any(
        len(rows) != study.repeats
        or sorted(r.repeat for r in rows) != list(range(1, study.repeats + 1))
        for rows in sources.values()
    ):
        return {**result, "reason": "独立来源或配对轮次不足、重复"}
    effects = [
        100 * mean(p.candidate.passed - p.baseline.passed for p in rows)
        for rows in sources.values()
    ]
    result["source_range_pp"] = [min(effects), max(effects)]
    if not all(p.candidate.required_ok for p in study.pairs) or max(effects) < -study.margin_pp:
        return {**result, "decision": "retain", "reason": "强制要求或质量退化"}
    if min(effects) < -study.margin_pp:
        return {**result, "reason": "来源间的质量差跨过预设界限"}
    for side in ("baseline", "candidate"):
        rows = [getattr(p, side) for p in study.pairs]
        accepted = sum(r.passed for r in rows)
        if not accepted:
            return {**result, "reason": "缺少合格交付成本分母"}
        result[side] = {
            "unit_cost": sum(r.cost_usd for r in rows) / accepted,
            "takeover": mean(r.takeover for r in rows),
            "active": mean(r.active_minutes for r in rows),
            "wait": mean(r.wait_minutes for r in rows),
        }
    for key in ("unit_cost", "takeover", "active", "wait"):
        allowance = study.max_extra_wait_minutes if key == "wait" else 0
        if result["candidate"][key] > result["baseline"][key] + allowance:
            return {**result, "decision": "retain", "reason": f"{key} 超过预设界限"}
    return {
        **result,
        "decision": "review_removal",
        "reason": "仅建议人工复核该模型和场景，保留用户知识和明确约束",
    }
