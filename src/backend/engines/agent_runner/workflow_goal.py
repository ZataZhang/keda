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
    remaining_goal_budget,
)
from backend.core.use_cases.workflow_completion import validate_goal_completion_checks
from backend.core.shared.models.workflow_control import (
    WorkflowControlOutcome,
    WorkflowControlRegistration,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_agent_prompt import build_workflow_agent_prompt
from backend.engines.agent_runner.workflow_completion_capabilities import (
    CompletionEvaluationRequest,
    run_goal_completion,
)
from backend.engines.agent_runner.workflow_local_capabilities import (
    capture_goal_baseline,
    workflow_usage_output,
)
from backend.infrastructure import codex_goal
from backend.infrastructure.agent_stream_usage import StreamUsageCollector

_VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?")


@dataclass(frozen=True)
class GoalCapabilityRequest:
    """一次 Goal 驱动预览所需的实际配置和只读进程边界。"""

    effective: dict[str, object]
    config: AppConfig
    repository_root: Path
    process_runner: IProcessRunner
    requested_strategy: str
    candidate_drivers: tuple[str, ...]


@dataclass(frozen=True)
class GoalCapabilitySelection:
    """同一套保存预览与执行前选择共用的能力结论。"""

    requested_strategy: str
    driver: str | None
    capabilities: dict[str, dict[str, object]]
    selection_reason: str

    def as_dict(self) -> dict[str, object]:
        """返回 Console 可展示且不含凭据的能力预览。"""
        return {
            "requested_strategy": self.requested_strategy,
            "driver": self.driver,
            "can_save": self.driver is not None,
            "selection_reason": self.selection_reason,
            "capabilities": self.capabilities,
        }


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
        checkpoint = context.execution.checkpoint or {}
        budget = checkpoint.get("goal_budget") or {}
        resuming = bool(budget.get("turn_count") or budget.get("session_id"))
        if resuming and (
            requested_strategy == "native"
            or not isinstance(budget.get("session_id"), str)
            or not budget["session_id"].strip()
            or checkpoint.get("goal_binding") != _resume_binding(effective, spec)
        ):
            raise ValueError("Goal 原会话或续传配置无法核对，禁止切换执行器或新开会话。")
        if resuming:
            candidate_drivers = ("managed",)
        else:
            candidate_drivers = (
                ("native", "managed") if requested_strategy == "auto" else (requested_strategy,)
            )
        selection = select_goal_driver(
            GoalCapabilityRequest(
                effective=effective,
                config=config,
                repository_root=context.repository_root,
                process_runner=getattr(runtime, "process_runner"),
                requested_strategy=requested_strategy,
                candidate_drivers=candidate_drivers,
            )
        )
        if selection.driver is None:
            raise ValueError(selection.selection_reason)
        capabilities = selection.capabilities
        selected_driver = selection.driver
        selection_reason = selection.selection_reason
        # 仅复用首次选择的说明，实际续传仍须通过上面的入口、身份与版本检查。
        original_reason = checkpoint.get("goal_selection_reason")
        if resuming and isinstance(original_reason, str) and original_reason:
            selection_reason = original_reason
        invocation = cls(
            goal=cls.goal_from_context(context),
            effective=effective,
            # 实际命令和等待绑定都沿用准备阶段核验过的规格。
            config=replace(config, agents={**config.agents, agent_name: spec}),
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
        """读取策略，未指定时按已验证的预算能力选择。"""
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

    def resume_binding(self) -> dict[str, object]:
        """保存等待中的托管会话使用的入口和模型配置。"""
        return _resume_binding(self.effective, self.config.agents[str(self.effective["agent"])])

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


def _managed_templates(effective: dict[str, object], spec: AgentSpec) -> dict[str, list[str]]:
    """只核对本轮实际展开到托管命令的模板，原生线程直接传模型与推理档。"""
    templates = {}
    if effective.get("model") is not None:
        templates["model_args"] = list(spec.model_args)
    if effective.get("reasoning_effort") is not None:
        templates["reasoning_effort_args"] = list(spec.reasoning_effort_args)
    return templates


def _resume_binding(effective: dict[str, object], spec: AgentSpec) -> dict[str, object]:
    """仅绑定影响原会话身份的配置，权限、协议和版本仍须每轮核验。"""
    return {
        "driver": "managed",
        "bin": spec.bin,
        **_managed_templates(effective, spec),
        **{key: effective.get(key) for key in ("agent", "model", "preset", "reasoning_effort")},
    }


def _capability_snapshot(
    effective: dict[str, object],
    spec: AgentSpec,
    repository_root: Path,
    process_runner: IProcessRunner,
) -> dict[str, dict[str, object]]:
    """分别计算原生与托管能力，声明支持续传本身不构成 verified。"""
    agent_name = str(effective["agent"])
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
        shape_error = _goal_shape_error(effective, spec, driver)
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
            else:
                snapshot["reason"] = "入口、run 配置档和版本符合实测记录"
                if driver == "managed":
                    snapshot.update(_managed_templates(effective, spec))
        snapshots[driver] = snapshot
    return snapshots


def select_goal_driver(request: GoalCapabilityRequest) -> GoalCapabilitySelection:
    """按请求策略选择已验证驱动，保存预览与真实执行共用同一判定。

    Args:
        request: 实际 Agent 配置、版本读取边界和候选驱动。

    Returns:
        包含逐项限制、唯一驱动和人读依据的选择结果。

    """
    agent_name = str(request.effective["agent"])
    spec = request.config.agents[agent_name]
    candidate_spec = replace(
        spec,
        goal_capabilities=tuple(
            capability
            for capability in spec.goal_capabilities
            if capability.driver in request.candidate_drivers
        ),
    )
    capabilities = _capability_snapshot(
        request.effective,
        candidate_spec,
        request.repository_root,
        request.process_runner,
    )
    selected_driver = next(
        (
            driver
            for driver in request.candidate_drivers
            if capabilities[driver]["status"] == "verified"
        ),
        None,
    )
    if selected_driver is None:
        capability_reasons = "；".join(
            f"{driver}={capabilities[driver]['status']}: {capabilities[driver]['reason']}"
            for driver in request.candidate_drivers
        )
        selection_reason = (
            f"Goal 策略 {request.requested_strategy} 没有已验证驱动，Agent 调用次数为零。"
            f"缺失能力：{capability_reasons}。"
        )
    else:
        selected_snapshot = capabilities[selected_driver]
        selection_reason = (
            f"agent={agent_name}，strategy={request.requested_strategy}，"
            f"version={selected_snapshot['actual_version']}，driver={selected_driver}，"
            f"依据={selected_snapshot['evidence']}"
        )
    if request.requested_strategy == "auto" and selected_driver == "managed":
        selection_reason += f"；未选 native：{capabilities['native']['reason']}"
    return GoalCapabilitySelection(
        requested_strategy=request.requested_strategy,
        driver=selected_driver,
        capabilities=capabilities,
        selection_reason=selection_reason,
    )


def _goal_shape_error(effective: dict[str, object], spec: AgentSpec, driver: str) -> str | None:
    """核对最终入口、配置档和权限形态，防止继承能力后悄悄换实现。"""
    agent_name = str(effective["agent"])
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
    verified_templates = _managed_templates(effective, default)
    for name, template in _managed_templates(effective, spec).items():
        if not template or template != verified_templates[name]:
            return f"{agent_name} 的 {name} 缺失或偏离已验证的参数模板"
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
    remaining = remaining_goal_budget(budget_context, budget_checkpoint, goal)
    timeout = remaining.timeout_seconds(invocation.config.runner.timeout_seconds)
    prompt = build_workflow_agent_prompt(context, str(effective["role"]), remaining)
    prompt += (
        "\n本次必须新建或更新声明的非空文件。完成后读回核对，"
        "使用 update_goal 将目标标记为 complete，并回复 KC_RESULT: success。"
        "尚未完成时继续工作。需要人工决定时说明阻塞原因并回复 KC_RESULT: needs_human。"
    )
    request = {
        "bin": invocation.executable(),
        "goal": {
            **goal.model_dump(mode="json"),
            "max_turns": remaining.turns,
            "token_budget": remaining.tokens,
        },
        "deadline": remaining.deadline.isoformat(),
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
        and len(report["turns"]) <= remaining.turns
        and all(turn.get("status") == "completed" for turn in report["turns"])
    )
    if reason == "complete" and not native_success:
        raise WorkflowOutcomeUnknownError("Goal 完成声明与实际交付记录不符，请先核对工作树。")
    completion = run_goal_completion(
        CompletionEvaluationRequest(
            context=context,
            process_runner=runner,
            github_client=invocation.github_client,
            completion_checks=validate_goal_completion_checks(goal),
            baseline_ref=baseline_ref,
        )
    )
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


class WorkflowGoalControlAdapter:
    """把已登记的 Goal 控制请求投递到同一会话的 Codex 协议。"""

    _CONTROL_VERSION = "0.180.0"

    def __init__(self, runtime: object) -> None:
        """保存实际仓库、执行器配置与进程端口。"""
        self._runtime = runtime

    def capability(self, registration: WorkflowControlRegistration) -> dict[str, str]:
        """只在精确版本、标准 run 配置和会话身份都可核对时开放动作。"""
        agent_name = str(registration.effective_agent_config.get("agent", ""))
        spec = self._runtime.config.agents.get(agent_name)
        action = registration.receipt.action.value
        mode_by_action = {
            "steer": "native-active-turn",
            "pause": "managed-turn-interrupt",
            "resume": "managed-checkpoint",
            "interrupt": "native-active-turn",
            "cancel": "native-active-turn",
            "fork": "native-read-only-fork",
        }
        mode = mode_by_action.get(action, "local")
        if agent_name != "codex" or spec is None or registration.session_id is None:
            return {
                "status": "unsupported",
                "mode": mode,
                "reason": "当前执行器没有已验证的可寻址 Codex 会话。",
            }
        actual_version = _read_cli_version(
            spec.bin, self._runtime.repository_root, self._runtime.process_runner
        )
        managed_capability = next(
            (capability for capability in spec.goal_capabilities if capability.driver == "managed"),
            None,
        )
        if (
            actual_version != self._CONTROL_VERSION
            or managed_capability is None
            or managed_capability.status != "verified"
            or actual_version not in managed_capability.versions
            or spec.profiles.get(AGENT_PROFILE_RUN)
            != BUILTIN_AGENT_SPECS["codex"].profiles[AGENT_PROFILE_RUN]
        ):
            return {
                "status": "unsupported",
                "mode": mode,
                "reason": f"Codex {actual_version or '未知版本'} 及当前配置未通过会话控制核验。",
            }
        return {
            "status": "verified",
            "mode": mode,
            "reason": f"Codex {actual_version} 协议能力已核验。",
        }

    def dispatch(self, registration: WorkflowControlRegistration) -> WorkflowControlOutcome:
        """通过独立控制进程读写同一线程，失败时保留 unknown 而非假成功。"""
        request = {
            "control": {
                "action": registration.receipt.action.value,
                "bin": self._runtime.config.agents[
                    str(registration.effective_agent_config["agent"])
                ].bin,
                "thread_id": registration.session_id,
                "message": registration.message,
                "request_id": registration.receipt.request_id,
            }
        }
        action = registration.receipt.action.value
        if action == "cancel":
            request["control"]["action"] = "interrupt"
        if action in {"steer", "pause", "interrupt", "cancel"}:
            report = codex_goal.send_codex_control_to_owner(
                self._runtime.repository_root
                / ".kedacode"
                / "workflow-control"
                / f"{registration.receipt.execution_id}.json",
                request["control"],
            )
        else:
            try:
                process_result = self._runtime.process_runner.run(
                    [sys.executable, "-I", "-X", "utf8", str(Path(codex_goal.__file__).resolve())],
                    cwd=self._runtime.repository_root,
                    input_text=json.dumps(request, ensure_ascii=False),
                    check=False,
                    timeout=40,
                    capture_output=True,
                    label=f"Codex control · {registration.receipt.receipt_id}",
                )
            except Exception as exc:  # noqa: BLE001 - 进程边界没有可信回执。
                return WorkflowControlOutcome(
                    status="unknown", detail=f"控制进程未返回（{type(exc).__name__}）。"
                )
            try:
                report = json.loads(process_result.stdout)
            except (TypeError, json.JSONDecodeError):
                report = {}
            if process_result.return_code != 0 or not isinstance(report, dict):
                return WorkflowControlOutcome(
                    status="unknown", detail="控制回执不可读，结果待核对。"
                )
        status = report.get("status")
        if status not in {"applied", "rejected", "unknown"}:
            status = "unknown"
        return WorkflowControlOutcome(
            status=status,
            detail=str(report.get("detail") or "执行器没有提供有效回执。"),
            child_thread_id=(
                report["child_thread_id"]
                if isinstance(report.get("child_thread_id"), str)
                else None
            ),
        )


__all__ = [
    "GoalCapabilityRequest",
    "GoalCapabilitySelection",
    "GoalInvocation",
    "WorkflowGoalControlAdapter",
    "run_workflow_goal",
    "select_goal_driver",
]
