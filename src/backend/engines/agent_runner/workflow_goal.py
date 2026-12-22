"""工作流 Goal 的已验证能力选择、原生执行与完成证据协调。"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.agent_spec import (
    AGENT_PROFILE_RUN,
    BUILTIN_AGENT_SPECS,
    AgentSpec,
)
from backend.core.shared.models.workflow_goal import WorkflowGoal
from backend.core.use_cases.workflow_budget import (
    GoalBudgetContext,
    GoalTurnObservation,
    goal_output,
    initialize_goal_checkpoint,
    record_goal_turn,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_agent_prompt import build_workflow_agent_prompt
from backend.engines.agent_runner.workflow_completion_capabilities import run_goal_completion
from backend.engines.agent_runner.workflow_local_capabilities import (
    capture_goal_baseline,
    workflow_usage_output,
)
from backend.infrastructure import codex_goal
from backend.infrastructure.agent_stream_usage import StreamUsageCollector

_VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?")


@dataclass(frozen=True)
class GoalInvocation:
    """准备阶段冻结的驱动、配置、能力依据与只读外部依赖。"""

    goal: WorkflowGoal
    effective: dict[str, object]
    config: AppConfig
    driver: str = "native"
    capabilities: dict[str, dict[str, object]] = field(default_factory=dict)
    selection_reason: str = "legacy native Goal"
    github_client: IGitHubClient | None = None

    @classmethod
    def resolve(
        cls,
        context: WorkflowExecutionContext,
        effective: dict[str, object],
        config: AppConfig,
        runtime: object,
    ) -> GoalInvocation:
        """在副作用前核对最终 Agent 配置、实测状态和实际 CLI 版本。"""
        agent_name = str(effective["agent"])
        spec = config.agents[agent_name]
        requested_strategy = cls.goal_strategy(context)
        candidate_drivers = (
            ("native", "managed") if requested_strategy == "auto" else (requested_strategy,)
        )
        candidate_spec = replace(
            spec,
            goal_capabilities=tuple(
                capability
                for capability in spec.goal_capabilities
                if capability.driver in candidate_drivers
            ),
        )
        capabilities = _capability_snapshot(
            agent_name,
            candidate_spec,
            context.repository_root,
            getattr(runtime, "process_runner"),
        )
        selected_driver = next(
            (
                driver
                for driver in candidate_drivers
                if capabilities[driver]["status"] == "verified"
            ),
            None,
        )
        if selected_driver is None:
            capability_reasons = "；".join(
                f"{driver}={capabilities[driver]['status']}: {capabilities[driver]['reason']}"
                for driver in candidate_drivers
            )
            raise ValueError(
                f"Goal 策略 {requested_strategy} 没有已验证驱动，Agent 调用次数为零。"
                f"缺失能力：{capability_reasons}。"
            )
        selected_snapshot = capabilities[selected_driver]
        selection_reason = (
            f"agent={agent_name}，strategy={requested_strategy}，"
            f"version={selected_snapshot['actual_version']}，"
            f"依据={selected_snapshot['evidence']}"
        )
        invocation = cls(
            goal=cls.goal_from_context(context),
            effective=effective,
            config=config,
            driver=selected_driver,
            capabilities=capabilities,
            selection_reason=selection_reason,
            github_client=getattr(runtime, "github_client", None),
        )
        if selected_driver == "native":
            invocation.executable()
        return invocation

    @staticmethod
    def goal_from_context(context: WorkflowExecutionContext) -> WorkflowGoal:
        """读取已由定义入口校验的同一 Goal 模型。"""
        from backend.core.shared.models.workflow_goal import workflow_goal

        goal = workflow_goal(context.node)
        if goal is None:
            raise ValueError("Goal 执行器收到未声明 goal 的节点。")
        return goal

    @staticmethod
    def goal_strategy(context: WorkflowExecutionContext) -> str:
        """返回旧定义默认 native、新定义显式选择的策略。"""
        return GoalInvocation.goal_from_context(context).strategy

    def public_config(self) -> dict[str, object]:
        """返回随有效 Agent 配置持久化的驱动选择快照。"""
        return {
            **self.goal.model_dump(mode="json"),
            "selected_driver": self.driver,
            "selection_reason": self.selection_reason,
            "capabilities": self.capabilities,
        }

    def selection_output(self) -> dict[str, object]:
        """返回运行详情中的请求策略、唯一驱动与选择依据。"""
        return {
            "requested_strategy": self.goal.strategy,
            "driver": self.driver,
            "selection_reason": self.selection_reason,
            "capabilities": self.capabilities,
        }

    def executable(self) -> str:
        """只接受原生 Codex 的标准写入配置，不扩大既有权限。"""
        spec = self.config.agents[str(self.effective["agent"])]
        default = BUILTIN_AGENT_SPECS["codex"]
        if (
            self.driver != "native"
            or Path(spec.bin).name not in {"codex", "codex.exe"}
            or spec.profiles.get(AGENT_PROFILE_RUN) != default.profiles[AGENT_PROFILE_RUN]
        ):
            raise ValueError("原生 Goal 仅支持已验证的 Codex 标准 run 配置。")
        return spec.bin


def _capability_snapshot(
    agent_name: str,
    spec: AgentSpec,
    repository_root: Path,
    process_runner: IProcessRunner,
) -> dict[str, dict[str, object]]:
    """分别计算原生与托管能力，声明支持续传本身不构成 verified。"""
    snapshots: dict[str, dict[str, object]] = {}
    for driver in ("native", "managed"):
        declaration = next(
            (capability for capability in spec.goal_capabilities if capability.driver == driver),
            None,
        )
        snapshot: dict[str, object] = {
            "status": declaration.status if declaration is not None else "unknown",
            "agent": agent_name,
            "run_profile": (
                asdict(run_profile)
                if (run_profile := spec.profiles.get(AGENT_PROFILE_RUN)) is not None
                else None
            ),
            "resume_args": list(spec.resume_args),
            "version_range": list(declaration.versions) if declaration is not None else [],
            "evidence": declaration.evidence if declaration is not None else "",
            "reason": (
                declaration.reason
                if declaration is not None and declaration.reason
                else "没有该驱动的真实 Goal 验收记录"
            ),
            "actual_version": None,
        }
        shape_error = _goal_shape_error(agent_name, spec, driver)
        if shape_error is not None and declaration is not None:
            snapshot.update(status="unsupported", reason=shape_error)
        elif declaration is not None and declaration.status == "verified":
            actual_version = _read_cli_version(spec.bin, repository_root, process_runner)
            snapshot["actual_version"] = actual_version
            if actual_version is None:
                snapshot.update(status="unknown", reason="无法读取实际 CLI 版本，需重新核验")
            elif actual_version not in declaration.versions:
                snapshot.update(
                    status="unknown",
                    reason=f"实际版本 {actual_version} 不在已实测范围 {list(declaration.versions)}",
                )
        snapshots[driver] = snapshot
    return snapshots


def _goal_shape_error(agent_name: str, spec: AgentSpec, driver: str) -> str | None:
    """核对最终入口、配置档和权限形态，防止继承能力后悄悄换实现。"""
    if driver == "native":
        if agent_name != "codex" or Path(spec.bin).name not in {"codex", "codex.exe"}:
            return "原生目标事件仅对 Codex 验证"
        if (
            spec.profiles.get(AGENT_PROFILE_RUN)
            != BUILTIN_AGENT_SPECS["codex"].profiles[AGENT_PROFILE_RUN]
        ):
            return "Codex run 配置档已偏离已验证权限与协议"
        return None
    executable_names = {
        "codex": {"codex", "codex.exe"},
        "claude": {"claude", "claude.exe"},
        "dsh": {"dsh", "dsh.exe"},
    }
    if (
        agent_name not in executable_names
        or Path(spec.bin).name not in executable_names[agent_name]
    ):
        return "同会话托管仅对 Claude Code 或 DeepSeek Harness 开放实测门禁"
    default = BUILTIN_AGENT_SPECS[agent_name]
    if spec.profiles.get(AGENT_PROFILE_RUN) != default.profiles[AGENT_PROFILE_RUN]:
        return f"{agent_name} run 配置档已偏离已验证权限与输出协议"
    if not spec.supports_resume or spec.resume_args != default.resume_args:
        return "缺少已验证的同会话续传参数"
    return None


def _read_cli_version(
    executable: str, repository_root: Path, process_runner: IProcessRunner
) -> str | None:
    """通过既有进程端口读取工具版本，失败时不启动 Agent。"""
    try:
        version_result = process_runner.run(
            [executable, "--version"],
            cwd=repository_root,
            check=False,
            timeout=10,
            capture_output=True,
            label="Goal capability version",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version_match = _VERSION_PATTERN.search(version_result.stdout)
    return version_match.group(0) if version_result.return_code == 0 and version_match else None


def run_workflow_goal(
    context: WorkflowExecutionContext,
    invocation: GoalInvocation,
    root: Path,
    runner: IProcessRunner,
) -> WorkflowExecutionOutcome:
    """执行唯一原生驱动，再按同一基线记录硬条件、轮次和用量。"""
    goal = invocation.goal
    effective = invocation.effective
    prompt = build_workflow_agent_prompt(context, str(effective["role"]))
    prompt += (
        f"\n本次目标：{goal.objective}\n本次必须新建或更新下列非空文件："
        f"{json.dumps(goal.expected_outputs, ensure_ascii=False)}。"
        "允许动作仅限当前工作树内完成目标所需的读取和普通文件写入。"
        f"剩余轮次={goal.max_turns}，剩余 token 预算={goal.token_budget}。"
        "完成后读回核对，使用 update_goal 将目标标记为 complete，并回复 KC_RESULT: success。"
        "尚未完成时继续工作。需要人工决定时说明阻塞原因并回复 KC_RESULT: needs_human。"
    )
    timeout = min(invocation.config.runner.timeout_seconds, context.remaining_seconds() or 900)
    if timeout <= 0:
        raise ValueError("Goal 需要正数执行时限。")
    checkpoint_root = dict(getattr(context.execution, "checkpoint", None) or {})
    budget_context = GoalBudgetContext(
        run=context.run,
        node=context.node,
        execution=context.execution,
        ownership_version=context.ownership_version,
        execution_history=context.execution_history,
    )
    budget_checkpoint = checkpoint_root.get("goal_budget")
    if not isinstance(budget_checkpoint, dict):
        budget_checkpoint = initialize_goal_checkpoint(budget_context)
    baseline_ref = checkpoint_root.get("baseline_ref")
    if not isinstance(baseline_ref, dict):
        baseline_ref = capture_goal_baseline(context, goal, root, runner)
    request = {
        "bin": invocation.executable(),
        "goal": goal.model_dump(mode="json"),
        "prompt": prompt,
        "timeout": timeout,
        "model": effective.get("model"),
        "effort": effective.get("reasoning_effort"),
    }
    try:
        process_result = runner.run(
            [sys.executable, "-I", "-X", "utf8", str(Path(codex_goal.__file__).resolve())],
            cwd=root,
            input_text=json.dumps(request),
            check=False,
            timeout=timeout + 6,
            capture_output=True,
            label=f"Codex Goal · {context.node.id}",
            cancel_check=context.cancel_check,
        )
        if process_result.return_code:
            raise WorkflowOutcomeUnknownError("Goal 进程未正常返回，请先核对工作树。")
        report = json.loads(process_result.stdout)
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
        process_result = replace(
            process_result,
            token_usage=collector.usage,
            reported_model=report.get("model"),
            session_id=report.get("thread_id"),
        )
    native_success = (
        reason == "complete"
        and report.get("status") == "complete"
        and report.get("missing_outputs") == []
        and report.get("verified_outputs") == list(goal.expected_outputs)
        and bool(report.get("thread_id"))
        and bool(report.get("turns"))
        and len(report["turns"]) <= goal.max_turns
        and all(turn.get("status") == "completed" for turn in report["turns"])
    )
    if reason == "complete" and not native_success:
        raise WorkflowOutcomeUnknownError("Goal 完成声明与实际交付记录不符，请先核对工作树。")
    completion = run_goal_completion(context, runner, invocation.github_client, baseline_ref)
    invocation_usage = workflow_usage_output(process_result)["invocation_usage"]
    if isinstance(invocation_usage, dict):
        invocation_usage = dict(invocation_usage)
        invocation_usage.update(source="goal", measurement="cumulative")
    decision = record_goal_turn(
        budget_context,
        budget_checkpoint,
        GoalTurnObservation(
            completion=completion,
            invocation_usage=invocation_usage,
            event_id=f"{context.execution.execution_id}:{context.attempt_index}:native",
            session_id=process_result.session_id,
            observed_turns=len(report.get("turns", [])) or 1,
        ),
    )
    checkpoint_root.update(baseline_ref=baseline_ref, goal_budget=decision.checkpoint)
    success = (
        native_success and completion["verdict"] == "complete" and not decision.needs_reconciliation
    )
    human_stop_reasons = {
        "approval_required",
        "agent_stopped",
        "blocked",
        "budgetLimited",
        "paused",
        "timeout",
        "turn_limit",
        "cleared",
        "interrupted",
    }
    metering_unknown = decision.needs_reconciliation and reason in {"complete", "missing_outputs"}
    if success:
        outcome_name = "success"
    elif completion["verdict"] == "blocked" or reason in human_stop_reasons:
        outcome_name = "needs_human"
    elif metering_unknown or completion["verdict"] == "unknown":
        outcome_name = "unknown"
    else:
        outcome_name = "failed"
    stop_reason = reason if reason != "complete" else completion["verdict"]
    outputs = {
        "goal": {
            **goal_output(decision),
            **report,
            **invocation.selection_output(),
            "turn_count": len(report.get("turns", [])),
            "check_verdict": completion["verdict"],
            "checks": completion["checks"],
            "stop_reason": stop_reason,
        },
        "completion": completion,
        "response": response,
        "effective_agent": effective,
        "success": success,
        "failed": outcome_name == "failed",
        "needs_human": outcome_name == "needs_human",
        "invocation_usage": invocation_usage,
    }
    if not success:
        outputs["error_summary"] = f"Goal 已停止（{stop_reason}），请核对产物及执行记录。"
    return WorkflowExecutionOutcome(
        result=outcome_name,
        outputs=outputs,
        state="unknown" if outcome_name == "unknown" else "completed",
        checkpoint=checkpoint_root,
    )


__all__ = ["GoalInvocation", "run_workflow_goal"]
