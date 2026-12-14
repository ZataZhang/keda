"""将对照实验投影到本机 Console，只登记计价、判分和识别实验所需字段。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.engines.model_evaluation import service


def _fields(record: dict | None, fields: str) -> dict[str, Any]:
    return {key: record[key] for key in fields.split() if record and key in record}


def register_experiment(plan: dict, records: list[dict], prices: dict) -> None:
    """登记脱敏后的矩阵，不保留题面、文件路径、模型输出或错误原文。"""
    identity = json.dumps(plan, sort_keys=True).encode("utf-8")
    experiment_id = hashlib.sha256(identity).hexdigest()
    header = _fields(plan, "suite_id suite_version created_at seconds arms")
    header["schedule"] = [_fields(cell, "case repeat arm") for cell in plan["schedule"]]
    for role in ("implementation_model", "alternate_review_model"):
        header[role] = _fields(plan.get(role), "preset_name model")
    header["prices"] = list(prices.values())
    usage_keys = (
        "input_tokens output_tokens cache_read_input_tokens cache_creation_input_tokens "
        "cached_input_tokens cache_write_input_tokens"
    )
    cells = []
    for record in records:
        execution = record.get("execution") or {}
        calls = []
        for call in execution.get("agent_calls") or []:
            projected = _fields(call, "model cost_usd")
            if call.get("usage") is not None:
                projected["usage"] = _fields(call["usage"], usage_keys)
            else:
                projected["turn_usages"] = [
                    _fields(turn, usage_keys) for turn in call.get("turn_usages") or []
                ]
            calls.append(projected)
        cells.append(
            {
                **_fields(record, "case repeat arm"),
                "score": _fields(record.get("score"), "valid accepted"),
                "harness_error": bool(record.get("harness_error")),
                "execution": {"seconds": execution.get("seconds"), "agent_calls": calls},
            }
        )
    service.save_experiment(experiment_id, {"plan": header, "records": cells})
