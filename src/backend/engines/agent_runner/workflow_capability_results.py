"""工作流 Agent 结构化结果的共享解析规则。"""

from __future__ import annotations

import json
import re

from backend.engines.agent_runner.workflow_content_output import _validate_prd_artifact_path


def parse_workflow_agent_output(response_text: str) -> dict[str, object]:
    """尽力读取 Agent 返回的 JSON 对象，不把解析失败当成功结构。

    Args:
        response_text: Agent 返回的文本，可能包含结果标记。

    Returns:
        解析出的对象；无有效对象时为空字典。
    """
    match = re.search(r"\{[\s\S]*\}", response_text)
    if match is None:
        return {}
    try:
        parsed_payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed_payload, dict):
        return {}
    return {
        key: value
        for key, value in parsed_payload.items()
        if isinstance(key, str)
        and isinstance(value, (str, int, float, bool, list, dict, type(None)))
    }


def workflow_agent_result(
    role_name: str,
    response_text: str,
    *,
    legacy_implementation: bool = False,
    output_payload: dict[str, object] | None = None,
    content_target: str | None = None,
) -> str:
    """把 Agent 的结构化结果标记映射到能力声明结果。"""
    result_match = re.search(r"KC_RESULT:\s*([a-z_]+)", response_text, re.IGNORECASE)
    declared_result = result_match.group(1).lower() if result_match else ""
    if legacy_implementation:
        return "success"
    if role_name in {"verifier", "review", "security_review"}:
        return (
            declared_result
            if declared_result in {"approved", "failed", "needs_human"}
            else "needs_human"
        )
    if role_name == "supervisor":
        return (
            declared_result
            if declared_result in {"ready", "needs_human", "failed"}
            else "needs_human"
        )
    if role_name == "content_generation":
        required_output = {
            "issue": "issue",
            "prompt_issue": "issue",
            "issue_body": "issue_body",
            "prd": "prd",
            "draft_pr": "draft_pr",
        }.get(content_target or "issue", "issue")
        target_output = (output_payload or {}).get(required_output)
        if (
            declared_result in {"prd", "issue"}
            and bool(content_target == "prd") == (declared_result == "prd")
            and isinstance(target_output, str)
            and target_output.strip()
        ):
            prd_path = (output_payload or {}).get("prd_path")
            if content_target != "prd":
                return declared_result
            if isinstance(prd_path, str) and prd_path.strip():
                try:
                    _validate_prd_artifact_path(prd_path)
                except ValueError:
                    return "failed"
                return declared_result
        return "failed"
    if role_name == "closeout":
        if declared_result in {"ready", "needs_human", "failed"}:
            return declared_result
        return "ready" if declared_result == "success" else "failed"
    if role_name == "deliberate":
        return (
            declared_result
            if declared_result in {"ready", "needs_human", "failed"}
            else "needs_human"
        )
    return declared_result if declared_result in {"success", "failed", "needs_human"} else "failed"
