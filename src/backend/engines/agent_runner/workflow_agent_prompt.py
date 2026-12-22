"""工作流 Agent 节点的上下文与输出协议。"""

import json

from backend.core.shared.models.agent_spec import (
    AGENT_PROFILE_DELIBERATE,
    AGENT_PROFILE_GENERATE,
    AGENT_PROFILE_RUN,
)
from backend.core.use_cases.workflow_execution import WorkflowExecutionContext


def workflow_agent_profile(role_name: str) -> str:
    """按工作流角色选择既有 Agent 执行配置。"""
    if role_name == "content_generation":
        return AGENT_PROFILE_GENERATE
    if role_name in {"verifier", "review", "security_review", "planner", "deliberate"}:
        return AGENT_PROFILE_DELIBERATE
    return AGENT_PROFILE_RUN


def build_workflow_agent_prompt(context: WorkflowExecutionContext, role_name: str) -> str:
    """构造包含节点输入、上游结果和运行身份的可审计 Agent 指令。"""
    issue_number = context.run.issue_number
    issue_title = context.inputs.get("title", context.run.trigger_inputs.get("title", ""))
    issue_body = context.inputs.get("body", context.run.trigger_inputs.get("body", ""))
    issue_url = context.inputs.get("url", context.run.trigger_inputs.get("url", ""))
    custom_instructions = context.node.parameters.get("instructions", "")
    explicit_prompt = context.inputs.get("prompt", "")
    content_target = context.node.parameters.get("content_target")
    raw_goal = context.node.parameters.get("goal")
    goal_instruction = ""
    if isinstance(raw_goal, dict):
        goal_checkpoint = (context.execution.checkpoint or {}).get("goal_budget", {})
        previous_gaps = (
            goal_checkpoint.get("last_gaps", []) if isinstance(goal_checkpoint, dict) else []
        )
        goal_instruction = (
            "本轮 Goal："
            + json.dumps(
                {
                    "objective": raw_goal.get("objective"),
                    "expected_outputs": raw_goal.get("expected_outputs", []),
                    "checks": raw_goal.get("checks", []),
                    "turn": context.attempt_index,
                    "previous_gaps": previous_gaps,
                    "allowed_actions": "仅在当前工作树读取并写入完成目标所需的普通文件",
                    "remaining_turns": max(
                        0,
                        int(raw_goal.get("max_turns", 4)) - context.attempt_index + 1,
                    ),
                    "remaining_token_budget": raw_goal.get("token_budget", 90000),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            + "\n必须产生可由声明条件核对的变化；只报告计划或声明完成不等于完成。"
        )
    input_context = json.dumps(context.inputs, ensure_ascii=False, sort_keys=True, indent=2)
    trigger_context = (
        json.dumps(context.run.trigger_inputs, ensure_ascii=False, sort_keys=True, indent=2)
        if issue_number is None
        else None
    )
    if role_name == "content_generation":
        target_output = {
            "issue": '返回 JSON，并包含非空的 "issue" Markdown 字段。',
            "prompt_issue": '返回 JSON，并包含非空的 "issue" Markdown 字段。',
            "issue_body": '返回 JSON，并包含非空的 "issue_body" Markdown 字段。',
            "prd": (
                '返回 JSON，并包含非空的 "prd" Markdown 与仓库相对路径 "prd_path"。'
                "PRD 必须以 `# PRD:` 开头并包含 `- GitHub Issue:` 行。若上游提供 context.issue_url，该行必须引用此地址。"
            ),
            "draft_pr": '返回 JSON，并包含非空的 "draft_pr" Markdown 字段。',
        }.get(str(content_target), '返回 JSON，并包含非空的 "issue" Markdown 字段。')
        result_marker = "prd" if content_target == "prd" else "issue"
        output_protocol = (
            f"只输出 JSON 对象并在末尾写 `KC_RESULT: {result_marker}`。{target_output}"
        )
    elif role_name == "closeout":
        output_protocol = (
            "成功收尾时写 `KC_RESULT: ready`；无法完成时写 "
            "`KC_RESULT: needs_human` 或 `KC_RESULT: failed`。"
        )
    else:
        output_protocol = (
            "输出清晰的结果标记：审核通过使用 `KC_RESULT: approved`，需要返工使用 "
            "`KC_RESULT: failed`，普通成功使用 `KC_RESULT: success`。"
        )
    return "\n".join(
        (
            f"工作流节点：{context.node.name} ({context.node.id})",
            f"节点角色：{role_name}",
            f"工作流触发：{f'Issue #{issue_number}' if issue_number is not None else '本地独立运行'} {issue_title}",
            f"Issue 链接：{issue_url}",
            f"Issue 正文：\n{issue_body}",
            f"本地触发输入：\n{trigger_context}" if trigger_context is not None else "",
            f"节点指令：\n{custom_instructions}",
            f"显式输入提示：\n{explicit_prompt}",
            f"已绑定输入与上游结果：\n{input_context}",
            goal_instruction,
            "按照节点角色执行。只读审核节点不得修改文件；写入节点通过 .agent-runner/commit-request.json 请求提交，不要直接 git commit。",
            output_protocol,
        )
    )


def build_workflow_goal_continuation_prompt(context: WorkflowExecutionContext) -> str:
    """托管续传只发送当前缺口与剩余预算，不重复首轮材料。"""
    raw_goal = context.node.parameters.get("goal", {})
    checkpoint = (context.execution.checkpoint or {}).get("goal_budget", {})
    usage = checkpoint.get("usage", {}) if isinstance(checkpoint, dict) else {}
    used_tokens = usage.get("total_tokens", 0) if isinstance(usage, dict) else 0
    remaining_budget = {
        "turns": max(
            0,
            int(raw_goal.get("max_turns", 4)) - int(checkpoint.get("turn_count", 0)),
        ),
        "tokens": max(0, int(raw_goal.get("token_budget", 90000)) - int(used_tokens)),
        "deadline": checkpoint.get("deadline"),
    }
    gaps = checkpoint.get("last_gaps", []) if isinstance(checkpoint, dict) else []
    return (
        "同一会话继续。首轮目标和材料已在会话中，不要重复已完成操作。"
        "仅补齐下列完成证据缺口，完成后读回核对并回复 KC_RESULT: success；"
        "无法安全完成时回复 KC_RESULT: needs_human。\n"
        + json.dumps(
            {"gaps": gaps, "remaining_budget": remaining_budget},
            ensure_ascii=False,
            sort_keys=True,
        )
    )
