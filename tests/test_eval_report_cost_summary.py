"""``kc eval report`` Token 用量与单次合格交付费用汇总测试。"""

from __future__ import annotations

import json
from pathlib import Path

from backend.core.use_cases.model_benchmark.matrix import summarize


def test_summarize_output_aggregates_token_usage_and_cost_per_accepted(
    tmp_path: Path,
) -> None:
    """汇总应统一统计 native 与 keda 组的 Token，并计算已知费用与覆盖率。"""
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "arms": ["native", "keda-no-review"],
                "cases": ["case-a"],
                "schedule": [
                    {"repeat": 1, "case": "case-a", "arm": "native"},
                    {"repeat": 1, "case": "case-a", "arm": "keda-no-review"},
                ],
            }
        ),
        encoding="utf-8",
    )

    native_dir = tmp_path / "r1" / "case-a" / "native"
    native_dir.mkdir(parents=True)
    (native_dir / "result.json").write_text(
        json.dumps(
            {
                "arm": "native",
                "case": "case-a",
                "repeat": 1,
                "execution": {
                    "seconds": 100.0,
                    "delivered": True,
                    "agent_calls": [
                        {
                            "cost_usd": 0.42,
                            "turn_usages": [
                                {
                                    "input_tokens": 1000,
                                    "cached_input_tokens": 800,
                                    "cache_write_input_tokens": 0,
                                    "output_tokens": 250,
                                }
                            ],
                        }
                    ],
                },
                "score": {"valid": True, "accepted": True, "passed": ["t1"], "failure": []},
            }
        ),
        encoding="utf-8",
    )

    keda_dir = tmp_path / "r1" / "case-a" / "keda-no-review"
    keda_dir.mkdir(parents=True)
    (keda_dir / "result.json").write_text(
        json.dumps(
            {
                "arm": "keda-no-review",
                "case": "case-a",
                "repeat": 1,
                "execution": {
                    "seconds": 90.0,
                    "delivered": True,
                    "agent_calls": [
                        {
                            "usage": {
                                "input_tokens": 300,
                                "cache_read_input_tokens": 900,
                                "cache_creation_input_tokens": 10,
                                "output_tokens": 150,
                            }
                        }
                    ],
                },
                "score": {"valid": True, "accepted": True, "passed": ["t1"], "failure": []},
            }
        ),
        encoding="utf-8",
    )

    summary = summarize(tmp_path, write=False)
    native_arm = summary["arms"]["native"]
    assert native_arm["token_usage"]["input_tokens"] == 200
    assert native_arm["token_usage"]["cache_read_input_tokens"] == 800
    assert native_arm["token_usage"]["output_tokens"] == 250
    assert native_arm["cost_summary"]["known_cost_usd"] == 0.42
    assert native_arm["cost_summary"]["cost_per_delivered_accepted_usd"] == 0.42
    assert native_arm["cost_summary"]["cost_coverage"] == 1.0

    keda_arm = summary["arms"]["keda-no-review"]
    assert keda_arm["token_usage"]["input_tokens"] == 300
    assert keda_arm["token_usage"]["output_tokens"] == 150
    assert keda_arm["cost_summary"]["known_cost_usd"] is None
    assert keda_arm["cost_summary"]["cost_coverage"] == 0.0
