"""Virtual Actor：按员工串行消费 Mailbox，并桥接工作流运行与人工回复。"""

from __future__ import annotations

import json
import mimetypes
import re
import threading
import uuid
from pathlib import Path

from backend.core.shared.interfaces.digital_employee import IDigitalEmployeeStore
from backend.core.shared.models.agent_model_preset import resolve_model_selection
from backend.core.shared.models.digital_employee import (
    ActorMailboxItem,
    EmployeeProfile,
    MessageAttachment,
)
from backend.core.shared.models.workflow import (
    WorkflowNodeExecution,
    WorkflowNodeState,
    WorkflowRun,
    WorkflowRunState,
)
from backend.core.use_cases.agent_runner_factory import (
    WorkflowRuntimeContext,
    create_content_generator,
    create_process_runner,
    create_runner_recovery_store,
    create_workflow_definition_service,
    create_workflow_execution_service,
    create_workflow_run_store,
    load_fresh_agent_runner_settings,
    resolve_repository_targets_with_diagnostics,
)
from backend.core.use_cases.digital_employees import DigitalEmployeeService

_TERMINAL_RUN_STATES = {
    WorkflowRunState.SUCCEEDED,
    WorkflowRunState.FAILED,
    WorkflowRunState.CANCELLED,
    WorkflowRunState.NEEDS_RECONCILIATION,
}
_BUSY_RUN_STATES = {
    WorkflowRunState.PENDING,
    WorkflowRunState.RUNNING,
    WorkflowRunState.WAITING,
}
_EXCLUDED_ARTIFACT_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__"}
_AGENT_PREFERENCE_ORDER = ("codex", "claude", "kimi", "pi")
_REPLY_TIMEOUT_SECONDS = 300
_INTENT_PROMPT = """你是数字员工对话的路由判定器。工作流正停在人工审阅节点，下面是人发来的一条消息。
判断它的意图，只输出一行 JSON，不要任何其他文字：
{{"decision": "approved" | "rework" | "chat", "feedback": "返工意见原文；非返工时为空字符串"}}
approved 表示同意放行；rework 表示要求修改后重做；chat 表示既不是放行也不是返工（例如提问或闲聊）。

待审内容：
{review_text}

人的消息：
{message_text}
"""


class EmployeeActor:
    """每个员工逻辑常驻：无消息时不占用线程，收到消息后在后台线程串行处理。"""

    def __init__(
        self,
        store: IDigitalEmployeeStore,
        service: DigitalEmployeeService,
        *,
        reply_timeout: int = _REPLY_TIMEOUT_SECONDS,
        agent_call=None,
        background: bool = True,
    ) -> None:
        """绑定员工存储、消息服务和可选的 Agent 调用替身。

        Args:
            store: 员工运行事实存储。
            service: 用于写频道消息的服务。
            reply_timeout: 单次只读 Agent 调用的超时秒数。
            agent_call: 可选的 Agent 调用替身，签名为 ``(profile, prompt) -> text``。
            background: 为 ``False`` 时不启动后台线程，由调用方同步 ``drain``。
        """
        self._store = store
        self._service = service
        self._reply_timeout = reply_timeout
        self._agent_call = agent_call
        self._background = background
        self._draining: set[str] = set()
        self._drain_lock = threading.Lock()

    def wake(self, employee_id: str) -> None:
        """请求唤醒员工；已有线程在处理时只入队，由该线程继续消费。"""
        if not self._background:
            return
        with self._drain_lock:
            if employee_id in self._draining:
                return
            self._draining.add(employee_id)
        threading.Thread(
            target=self._drain_safely,
            args=(employee_id,),
            name=f"keda-actor-{employee_id}",
            daemon=True,
        ).start()

    def drain(self, employee_id: str) -> int:
        """同步处理完该员工当前全部待处理消息，返回处理条数。"""
        self._store.requeue_stale_mailbox(employee_id)
        processed = 0
        while True:
            item = self._store.claim_next_mailbox_item(employee_id)
            if item is None:
                return processed
            processed += 1
            self._handle_safely(item)

    def _drain_safely(self, employee_id: str) -> None:
        try:
            self.drain(employee_id)
        except Exception:  # noqa: BLE001 - 后台线程不得向外抛出未捕获异常。
            self._store.requeue_stale_mailbox(employee_id)
        finally:
            with self._drain_lock:
                self._draining.discard(employee_id)

    def _handle_safely(self, item: ActorMailboxItem) -> None:
        profile = self._store.get_employee(item.employee_id)
        if profile is None or profile.status != "active":
            self._store.finish_mailbox_item(item.item_id, "done", "员工不存在或已停用。")
            return
        try:
            self._handle(profile, item)
        except Exception as exc:  # noqa: BLE001 - 单条消息失败不得中断后续消息。
            self._store.finish_mailbox_item(item.item_id, "failed", str(exc))
            self._service.post_message(
                item.employee_id,
                item.channel_id,
                sender="system",
                event_type="error",
                text=f"处理消息时出错：{exc}",
            )
        else:
            self._store.finish_mailbox_item(item.item_id, "done")
        self._restore_actor_state(item.employee_id)

    def _handle(self, profile: EmployeeProfile, item: ActorMailboxItem) -> None:
        run = self._active_run(profile)
        if run is not None and self._waiting_review(run) is not None:
            self._respond_to_review(profile, item, run)
            return
        if run is not None and run.state in _BUSY_RUN_STATES:
            self._service.post_message(
                profile.employee_id,
                item.channel_id,
                sender="employee",
                event_type="status",
                text="任务仍在执行中，这条消息已记录；进入人工审阅或结束后我会再处理。",
                webhook_event="message.created",
            )
            return
        if profile.default_workflow_id:
            self._start_workflow(profile, item)
        else:
            self._chat(profile, item)

    def _active_run(self, profile: EmployeeProfile) -> WorkflowRun | None:
        """返回员工当前托管且未结束的工作流运行。"""
        if not profile.active_run_id:
            return None
        run = create_workflow_run_store().get_run(profile.active_run_id)
        if run is None or run.state in _TERMINAL_RUN_STATES:
            return None
        return run

    def _waiting_review(self, run: WorkflowRun) -> WorkflowNodeExecution | None:
        """返回运行中等待人工响应的 ``wait.human_review`` 激活。"""
        node_capabilities = {node.id: node.capability for node in run.frozen_definition.nodes}
        return next(
            (
                execution
                for execution in create_workflow_run_store().list_executions(run.run_id)
                if execution.state is WorkflowNodeState.WAITING
                and execution.result == "waiting"
                and node_capabilities.get(execution.node_id) == "wait.human_review"
            ),
            None,
        )

    def _respond_to_review(
        self, profile: EmployeeProfile, item: ActorMailboxItem, run: WorkflowRun
    ) -> None:
        """把人的回复路由为放行、带意见返工，或继续对话。"""
        execution = self._waiting_review(run)
        assert execution is not None
        decision, feedback = self._classify_review_reply(item.text, _review_text(run, execution))
        if decision == "chat":
            self._chat(profile, item)
            return
        repository_root = self._repository_root(profile)
        try:
            updated_run = self._execution_service(profile).submit_human_review(
                run.run_id,
                repository_root,
                decision=decision,
                feedback=feedback,
            )
        except (ValueError, RuntimeError) as exc:
            raise RuntimeError(f"人工响应未生效：{exc}") from exc
        action_text = "已放行，继续执行。" if decision == "approved" else "已按意见返工。"
        self._service.post_message(
            profile.employee_id,
            item.channel_id,
            sender="employee",
            event_type="status",
            text=action_text,
            payload={"run_id": run.run_id, "decision": decision},
            webhook_event="message.created",
        )
        self._project(profile, item.channel_id, updated_run)

    def _start_workflow(self, profile: EmployeeProfile, item: ActorMailboxItem) -> None:
        """确认任务后发起并推进该员工绑定的工作流运行。"""
        repository_root = self._repository_root(profile)
        try:
            definition = create_workflow_definition_service().validate(
                repository_root, profile.default_workflow_id or ""
            )
        except FileNotFoundError as exc:
            raise RuntimeError(f"找不到工作流 {profile.default_workflow_id}。") from exc
        workflow_run = self._execution_service(profile).start_run(
            repository_id=profile.repository_id or "",
            issue_number=None,
            workflow_definition=definition,
            trigger_inputs={
                "task": item.text,
                "employee_id": profile.employee_id,
                "channel_id": item.channel_id,
            },
        )
        self._store.set_actor_state(
            profile.employee_id, actor_state="running", active_run_id=workflow_run.run_id
        )
        self._service.post_message(
            profile.employee_id,
            item.channel_id,
            sender="employee",
            event_type="status",
            text=f"已接收任务，开始执行工作流 {workflow_run.workflow_id}。",
            payload={"run_id": workflow_run.run_id},
            webhook_event="message.created",
        )
        processed_run = self._execution_service(profile).process_run(
            workflow_run.run_id, repository_root
        )
        self._project(profile, item.channel_id, processed_run)

    def _project(self, profile: EmployeeProfile, channel_id: str, run: WorkflowRun) -> None:
        """把运行的节点结果、产物和等待位置投影为频道图文消息。"""
        node_names = {node.id: node.name for node in run.frozen_definition.nodes}
        review_parameters = {node.id: node.parameters for node in run.frozen_definition.nodes}
        announced_ids = self._announced_execution_ids(channel_id, run.run_id)
        executions = create_workflow_run_store().list_executions(run.run_id)
        for execution in executions:
            if execution.state not in {WorkflowNodeState.SUCCEEDED, WorkflowNodeState.FAILED}:
                continue
            if execution.execution_id in announced_ids:
                continue
            outcome_text = "完成" if execution.state is WorkflowNodeState.SUCCEEDED else "失败"
            detail_text = str(execution.outputs.get("error_summary") or "").strip()
            message_text = (
                f"节点「{node_names.get(execution.node_id, execution.node_id)}」{outcome_text}。"
            )
            if detail_text:
                message_text = f"{message_text} {detail_text}"
            self._service.post_message(
                profile.employee_id,
                channel_id,
                sender="employee",
                event_type="milestone",
                text=message_text,
                payload={"run_id": run.run_id, "execution_id": execution.execution_id},
                attachments=self._attachments(profile, execution),
            )
        waiting_execution = self._waiting_review(run)
        if waiting_execution is not None:
            self._service.post_message(
                profile.employee_id,
                channel_id,
                sender="employee",
                event_type="human_review",
                text=_review_text(run, waiting_execution),
                payload={
                    "run_id": run.run_id,
                    "execution_id": waiting_execution.execution_id,
                    "node_id": waiting_execution.node_id,
                    "prompt": review_parameters.get(waiting_execution.node_id, {}).get("prompt"),
                },
                attachments=self._attachments(profile, waiting_execution),
                webhook_event="human_review.requested",
            )
            self._store.set_actor_state(
                profile.employee_id, actor_state="waiting", active_run_id=run.run_id
            )
            return
        if run.state is WorkflowRunState.SUCCEEDED:
            self._finish_run(profile, channel_id, run, "任务已完成。", "workflow.completed")
        elif run.state is WorkflowRunState.FAILED:
            self._finish_run(
                profile, channel_id, run, "任务执行失败，请调整要求后重试。", "workflow.failed"
            )

    def _finish_run(
        self, profile: EmployeeProfile, channel_id: str, run: WorkflowRun, text: str, event: str
    ) -> None:
        """收尾一次运行：发结论、写员工记忆并清空托管运行。"""
        self._service.post_message(
            profile.employee_id,
            channel_id,
            sender="employee",
            event_type="text",
            text=text,
            payload={"run_id": run.run_id, "state": run.state.value},
            webhook_event=event,
        )
        task_text = str(run.trigger_inputs.get("task") or "").strip()
        self._store.add_memory_note(
            profile.employee_id, f"任务「{task_text}」{text} 运行 {run.run_id}。", run.run_id
        )
        self._store.set_actor_state(profile.employee_id, actor_state="sleeping", active_run_id=None)

    def _announced_execution_ids(self, channel_id: str, run_id: str) -> set[str]:
        """从已发送的里程碑消息恢复已播报的节点激活，避免重启后重复汇报。"""
        return {
            str(message.payload.get("execution_id"))
            for message in self._store.list_messages(channel_id, limit=1000)
            if message.event_type == "milestone" and message.payload.get("run_id") == run_id
        }

    def _attachments(
        self, profile: EmployeeProfile, execution: WorkflowNodeExecution
    ) -> tuple[MessageAttachment, ...]:
        """把节点输入和输出中位于工作区内的真实文件收集为产物附件。"""
        candidate_values: list[object] = [execution.outputs, execution.inputs.get("artifacts")]
        attachments: list[MessageAttachment] = []
        seen_paths: set[Path] = set()
        for candidate_path in _iter_path_candidates(candidate_values):
            resolved_path = Path(candidate_path)
            if not resolved_path.is_absolute():
                resolved_path = self._repository_root(profile) / resolved_path
            resolved_path = resolved_path.resolve()
            if (
                resolved_path in seen_paths
                or not resolved_path.is_file()
                or _EXCLUDED_ARTIFACT_DIRS & set(resolved_path.parts)
            ):
                continue
            seen_paths.add(resolved_path)
            attachments.append(
                MessageAttachment(
                    attachment_id=uuid.uuid4().hex,
                    name=resolved_path.name,
                    path=str(resolved_path),
                    mime_type=mimetypes.guess_type(resolved_path.name)[0]
                    or "application/octet-stream",
                    size_bytes=resolved_path.stat().st_size,
                )
            )
            if len(attachments) >= 10:
                break
        return tuple(attachments)

    def _chat(self, profile: EmployeeProfile, item: ActorMailboxItem) -> None:
        """用只读 Agent 结合员工人设与记忆直接回复。"""
        memory_notes = self._store.list_memory_notes(profile.employee_id)
        history = self._store.list_messages(item.channel_id, limit=12)
        prompt = "\n".join(
            [
                f"你是数字员工「{profile.name}」。岗位设定：{profile.persona or '乐于协助的助理'}",
                "直接用简洁中文回复对方最后一条消息，不要复述这些设定。",
                f"岗位记忆：{'；'.join(memory_notes) or '暂无'}",
                "最近对话：",
                *[f"[{message.sender}] {message.text}" for message in history],
            ]
        )
        reply_text = self._call_agent(profile, prompt).strip() or "我没有理解这条消息，请换种说法。"
        self._service.post_message(
            profile.employee_id,
            item.channel_id,
            sender="employee",
            event_type="text",
            text=reply_text,
            webhook_event="message.created",
        )

    def _classify_review_reply(self, message_text: str, review_text: str) -> tuple[str, str]:
        """把审阅回复判为 approved / rework / chat；显式指令优先于模型判定。"""
        stripped_text = message_text.strip()
        lowered_text = stripped_text.lower()
        if lowered_text == "/approve" or lowered_text.startswith("/approve "):
            return "approved", stripped_text[8:].strip()
        if lowered_text.startswith("/rework"):
            return "rework", stripped_text[7:].strip() or "请按要求返工。"
        try:
            raw_verdict = self._call_agent(
                None, _INTENT_PROMPT.format(review_text=review_text, message_text=stripped_text)
            )
            verdict = json.loads(_first_json_object(raw_verdict))
            decision = str(verdict.get("decision"))
            feedback = str(verdict.get("feedback") or "").strip()
        except (OSError, RuntimeError, ValueError):
            return _keyword_fallback(stripped_text)
        if decision == "rework":
            return "rework", feedback or stripped_text
        if decision == "approved":
            return "approved", feedback
        return "chat", ""

    def _call_agent(self, profile: EmployeeProfile | None, prompt: str) -> str:
        """调用只读 Agent 生成一段文本；可用替身离线运行。"""
        if self._agent_call is not None:
            return self._agent_call(profile, prompt)
        config = load_fresh_agent_runner_settings()
        repository_root = self._repository_root(profile) if profile else Path.cwd()
        agent_name, model_selection = _select_agent(config, profile.preset if profile else None)
        result = create_content_generator(create_process_runner(), config=config).generate(
            agent_name,
            prompt,
            cwd=repository_root,
            timeout=self._reply_timeout,
            model_selection=model_selection,
        )
        if result.return_code != 0:
            raise RuntimeError((result.stderr or "Agent 调用失败。").strip())
        return result.stdout

    def _repository_root(self, profile: EmployeeProfile) -> Path:
        """解析员工所属仓库的工作区根目录。"""
        return self._repository_context(profile).repo_path

    def _repository_context(self, profile: EmployeeProfile):
        """查找员工所属仓库的运行上下文。"""
        repository_contexts, _failures = resolve_repository_targets_with_diagnostics(
            load_fresh_agent_runner_settings()
        )
        repository_context = next(
            (
                context
                for context in repository_contexts
                if context.repo_id == profile.repository_id
            ),
            None,
        )
        if repository_context is None:
            raise RuntimeError(f"员工所属仓库 {profile.repository_id} 未启用或不可用。")
        return repository_context

    def _execution_service(self, profile: EmployeeProfile):
        """按员工所属仓库配置装配工作流执行服务。"""
        repository_context = self._repository_context(profile)
        runtime_config = repository_context.config
        runtime_context = WorkflowRuntimeContext(
            repository_id=repository_context.repo_id,
            repository_root=repository_context.repo_path,
            config=runtime_config,
            issue=None,
            github_client=None,
            process_runner=create_process_runner(),
            recovery_store=create_runner_recovery_store(),
            content_generator=create_content_generator(
                create_process_runner(), config=runtime_config
            ),
        )
        return create_workflow_execution_service(runtime_context)

    def _restore_actor_state(self, employee_id: str) -> None:
        """一条消息处理完后，按托管运行的实际状态回到休眠、等待确认或执行中。"""
        profile = self._store.get_employee(employee_id)
        if profile is None:
            return
        run = self._active_run(profile)
        if run is None:
            self._store.set_actor_state(employee_id, actor_state="sleeping", active_run_id=None)
        elif self._waiting_review(run) is not None:
            self._store.set_actor_state(
                employee_id, actor_state="waiting", active_run_id=run.run_id
            )


def _review_text(run: WorkflowRun, execution: WorkflowNodeExecution) -> str:
    """生成等待人工审阅的汇报文本。"""
    node = next(
        (item for item in run.frozen_definition.nodes if item.id == execution.node_id),
        None,
    )
    prompt_text = ""
    if node is not None:
        prompt_value = node.parameters.get("prompt")
        if isinstance(prompt_value, str):
            prompt_text = prompt_value.strip()
    node_name = node.name if node is not None else execution.node_id
    detail_text = prompt_text or "请审阅阶段产物。"
    return f"「{node_name}」等待你的确认：{detail_text} 回复修改意见会触发返工，回复 /approve 直接放行。"


def _iter_path_candidates(values: list[object]) -> list[str]:
    """递归收集输出结构里可能是文件路径的字符串。"""
    found: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, str):
            if value and "\n" not in value and len(value) <= 1024:
                found.append(value)
        elif isinstance(value, dict):
            for child_value in value.values():
                walk(child_value)
        elif isinstance(value, (list, tuple)):
            for child_value in value:
                walk(child_value)

    for value in values:
        walk(value)
    return found


def _first_json_object(text: str) -> str:
    """截取文本中第一个平衡的花括号 JSON 对象。"""
    start_index = text.find("{")
    if start_index == -1:
        raise ValueError("回复中没有 JSON 对象。")
    depth = 0
    for index in range(start_index, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start_index : index + 1]
    raise ValueError("回复中的 JSON 对象不完整。")


def _keyword_fallback(message_text: str) -> tuple[str, str]:
    """模型不可用时按关键词兜底判断审阅意图。"""
    approve_pattern = re.compile(r"^(好的?|可以|同意|通过|放行|没问题|ok|approve)", re.IGNORECASE)
    rework_pattern = re.compile(r"(改|返工|重做|重新|不要|去掉|剪掉|缩短|rework|fix)")
    if approve_pattern.match(message_text.strip()):
        return "approved", ""
    if rework_pattern.search(message_text):
        return "rework", message_text
    return "chat", ""


def _select_agent(config, preset: str | None) -> tuple[str, object]:
    """按员工预设或配置的 Agent 优先级选择一次只读调用的执行者。"""
    if preset:
        selection = resolve_model_selection(preset, config)
        return selection.agent, selection
    default_agent = config.runner.default_agent
    registered_agents = set(config.agents)
    if default_agent in registered_agents and default_agent != "auto":
        return default_agent, None
    for candidate in _AGENT_PREFERENCE_ORDER:
        if candidate in registered_agents:
            return candidate, None
    if not registered_agents:
        raise RuntimeError("没有已注册的 Agent，无法生成回复。")
    return sorted(registered_agents)[0], None


__all__ = ["EmployeeActor"]
