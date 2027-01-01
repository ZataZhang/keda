"""协调合并共用的仓库策略快照。"""

from __future__ import annotations

import json
from dataclasses import asdict
from hashlib import sha256

from backend.core.shared.models.agent_runner import AppConfig


def coordinated_policy_digest(config: AppConfig) -> str:
    """计算预览和协调端均须重新读取的仓库策略摘要。"""
    policy = {
        "labels": asdict(config.labels),
        "safety": asdict(config.safety),
        "autopilot": asdict(config.autopilot),
        "git": asdict(config.git),
        "validation": asdict(config.validation),
        "runner": asdict(config.runner),
    }
    encoded = json.dumps(policy, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return sha256(encoded).hexdigest()
