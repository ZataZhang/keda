"""隔离评测的进程适配器。只接收本格题面，无权决定得分。"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path


def _offline(prompt: str) -> str:
    """按合成题的结构化选择产生可判分产物，不解析用户意图。"""
    plan = json.loads(Path("task.json").read_text(encoding="utf-8"))
    selected = plan["default"]
    for choice in plan["choices"]:
        if choice["marker"] in prompt:
            selected = choice["artifact"]
    return plan.get("required", selected)


def main() -> None:
    """让原生和工作流使用相同候选进程，并独立记录实际收到的内容摘要。"""
    prompt = sys.argv[-1]
    markers = json.loads(Path("markers.json").read_text(encoding="utf-8"))
    receipt = {
        "observed": [key for key in markers if key in prompt],
        "input_hash": hashlib.sha256(prompt.encode()).hexdigest(),
    }
    if Path("live.json").exists():
        settings = json.loads(Path("live.json").read_text(encoding="utf-8"))
        request = {key: value for key, value in settings.items() if key != "adapter"}
        response = subprocess.run(
            [settings["adapter"]],
            input=json.dumps({**request, "prompt": prompt}),
            encoding="utf-8",
            capture_output=True,
            timeout=settings["seconds"],
            check=True,
        )
        reply = json.loads(response.stdout)
        if reply["model"] != settings["model"] or reply["effort"] != settings["effort"]:
            raise ValueError("实际模型与批准设置不符。")
        if not isinstance(reply.get("invocation_id"), str) or not reply["invocation_id"].strip():
            raise ValueError("缺少模型调用编号。")
        artifact = reply["artifact"]
        receipt.update(
            {
                key: reply.get(key)
                for key in (
                    "model",
                    "effort",
                    "input_tokens",
                    "output_tokens",
                    "cost_usd",
                    "invocation_id",
                )
            }
        )
    else:
        artifact = _offline(prompt)
    if not isinstance(artifact, str) or len(artifact) > 4096:
        raise ValueError("产物超限或类型不符合要求。")
    Path("receipt.json").write_text(json.dumps({**receipt, "artifact": artifact}), encoding="utf-8")
    print(json.dumps({"issue": artifact}))
    print("KC_RESULT: issue")


if __name__ == "__main__":
    main()
