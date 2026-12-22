"""自定义工作流的 Codex 原生目标适配器。"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.agent_spec import AGENT_PROFILE_RUN, BUILTIN_AGENT_SPECS
from backend.core.shared.models.workflow_goal import WorkflowGoal
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_agent_prompt import build_workflow_agent_prompt
from backend.engines.agent_runner.workflow_local_capabilities import workflow_usage_output
from backend.infrastructure import codex_goal
from backend.infrastructure.agent_stream_usage import StreamUsageCollector


@dataclass(frozen=True)
class GoalInvocation:
    """准备阶段冻结的配置，不重新选择候选 Agent。"""

    goal: WorkflowGoal
    effective: dict[str, object]
    config: AppConfig

    def executable(self) -> str:
        """只接受原生 Codex 的标准写入配置，不把自定义权限转换成更宽的权限。"""
        spec = self.config.agents[str(self.effective["agent"])]
        default = BUILTIN_AGENT_SPECS["codex"]
        if (
            Path(spec.bin).name not in {"codex", "codex.exe"}
            or spec.profiles.get(AGENT_PROFILE_RUN) != default.profiles[AGENT_PROFILE_RUN]
        ):
            raise ValueError("Goal 仅支持原生 Codex 标准 run 配置，不会自动切换执行器。")
        return spec.bin


def run_workflow_goal(
    context: WorkflowExecutionContext,
    invocation: GoalInvocation,
    root: Path,
    runner: IProcessRunner,
) -> WorkflowExecutionOutcome:
    """执行一次有界原生目标，透传工作流输入及既有进程监督。"""
    goal = invocation.goal
    effective = invocation.effective
    prompt = build_workflow_agent_prompt(context, str(effective["role"]))
    prompt += (
        f"\n本次目标：{goal.objective}\n本次必须新建或更新下列非空文件："
        f"{json.dumps(goal.expected_outputs,ensure_ascii=False)}。"
        "完成后读回核对，使用 update_goal 将目标标记为 complete，并回复 KC_RESULT: success。"
        "尚未完成时继续工作。需要人工决定时说明阻塞原因并回复 KC_RESULT: needs_human。"
    )
    timeout = min(invocation.config.runner.timeout_seconds, context.remaining_seconds() or 900)
    if timeout <= 0:
        raise ValueError("Goal 需要正数执行时限。")
    request = {
        "bin": invocation.executable(),
        "goal": goal.model_dump(),
        "prompt": prompt,
        "timeout": timeout,
        "model": effective.get("model"),
        "effort": effective.get("reasoning_effort"),
    }
    try:
        result = runner.run(
            [sys.executable, "-I", "-X", "utf8", str(Path(codex_goal.__file__).resolve())],
            cwd=root,
            input_text=json.dumps(request),
            check=False,
            timeout=timeout + 6,
            capture_output=True,
            label=f"Codex Goal · {context.node.id}",
        )
        if result.return_code:
            raise WorkflowOutcomeUnknownError("Goal 进程未正常返回，请先核对工作树。")
        report = json.loads(result.stdout)
        if not isinstance(report, dict) or not isinstance(report.get("reason"), str):
            raise ValueError("无效的 Goal 报告")
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        raise WorkflowOutcomeUnknownError(
            "未收到可信的 Goal 执行结果，请核对工作树和会话。"
        ) from exc
    reason = report["reason"]
    if reason in {
        "disconnected",
        "protocol_error",
        "turn_mismatch",
        "goal_missing",
        "goal_mismatch",
        "no_turn",
        "rpc_error",
    } and report.get("thread_id"):
        raise WorkflowOutcomeUnknownError(
            f"Goal 结果待核对，原因 {reason}，线程 {report['thread_id']}。"
        )
    usage = report.pop("usage", None)
    response = report.pop("response", "")
    if isinstance(usage, dict):
        # App Server total 是整条线程的快照，只送入一次，沿用 exec 的缓存拆分。
        collector = StreamUsageCollector()
        collector.observe_line(
            json.dumps(
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": usage.get("inputTokens"),
                        "cached_input_tokens": usage.get("cachedInputTokens", 0),
                        "output_tokens": usage.get("outputTokens"),
                        "reasoning_output_tokens": usage.get("reasoningOutputTokens"),
                    },
                }
            )
        )
        result = replace(result, token_usage=collector.usage, reported_model=report.get("model"))
    success = (
        reason == "complete"
        and report.get("status") == "complete"
        and report.get("missing_outputs") == []
        and report.get("verified_outputs") == goal.expected_outputs
        and bool(report.get("thread_id"))
        and bool(report.get("turns"))
        and len(report["turns"]) <= goal.max_turns
        and all(turn.get("status") == "completed" for turn in report["turns"])
    )
    if reason == "complete" and not success:
        raise WorkflowOutcomeUnknownError("Goal 完成声明与实际交付记录不符，请先核对工作树。")
    outcome = (
        "success"
        if success
        else "failed"
        if reason in {"turn_failed", "unsupported", "rpc_error", "missing_outputs", "unsafe_output"}
        else "needs_human"
    )
    return WorkflowExecutionOutcome(
        result=outcome,
        outputs={
            "goal": report,
            "response": response,
            "effective_agent": effective,
            "success": success,
            "failed": outcome == "failed",
            "needs_human": outcome == "needs_human",
            **workflow_usage_output(result),
            **(
                {}
                if success
                else {"error_summary": f"Goal 已停止（{reason}），请核对产物及执行记录。"}
            ),
        },
    )
