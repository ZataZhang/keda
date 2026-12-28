"""内置交付步骤仅记录结构化事实，不保存命令、提示或进程原文。"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
    from backend.core.use_cases.agent_runner_evidence_check import EvidenceCheckReport

_active_outputs: ContextVar[dict[str, object] | None] = ContextVar("delivery_outputs", default=None)
_MAX_ITEMS = 50


@contextmanager
def capture_delivery_outputs(outputs: dict[str, object]) -> Iterator[None]:
    """隔离每次激活的结果，嵌套子图结束后恢复父节点。"""
    token = _active_outputs.set(outputs)
    try:
        yield
    finally:
        _active_outputs.reset(token)


def record_delivery_outputs(**facts: object) -> None:
    """追加由节点选取的非敏感字段，非工作流调用无需记录。"""
    outputs = _active_outputs.get()
    if outputs is not None:
        outputs.update(facts)


def record_evidence_report(report: EvidenceCheckReport, logger: logging.Logger) -> None:
    """优先保留失败项，只从诊断中提取子进程超时秒数。"""
    from backend.core.use_cases.agent_runner_evidence_check import STATUS_PASSED

    for item_result in report.item_results:
        if item_result.status != STATUS_PASSED:
            continue
        logger.info(
            "Realistic Validation item %s re-executed in %.1fs.",
            item_result.block.item_number,
            item_result.duration_seconds,
        )
    if _active_outputs.get() is None:
        return
    results = report.item_results
    selected = results
    if len(results) > _MAX_ITEMS:
        selected = tuple(sorted(results, key=lambda result: result.passed)[:_MAX_ITEMS])
    checks = []
    for result in selected:
        check = {
            "item": result.block.item_number,
            "status": result.status,
            "duration_seconds": round(result.duration_seconds, 2),
            "exit_code": result.exit_code,
            "failure_kind": result.failure_kind,
        }
        if not result.passed:
            timeout = re.search(r"timed out after (\d{1,8}(?:\.\d{1,3})?) seconds", result.detail)
            if timeout:
                check["reported_timeout_seconds"] = float(timeout[1])
        checks.append(check)
    record_delivery_outputs(
        rv_item_count=len(results),
        rv_failed_count=len(report.failed_item_results),
        rv_manifest_errors=len(report.manifest_failures),
        rv_omitted=len(results) - len(checks),
        rv_items=checks,
    )


@dataclass
class CommitInputs:
    """提交图复用实际执行上下文及已确认的提交，不额外调用 Git。"""

    request: AgentExecutionRequest
    has_prd: bool
    committed_sha: str | None = None

    def for_node(self, node_id: str, attempt_index: int, failure_type: str) -> dict[str, object]:
        """实现节点进入后才递增轮次，其他节点沿用当前轮次。"""
        recovery = (
            attempt_index + 1 if node_id in {"implement", "repair"} else max(attempt_index, 0)
        )
        stage = self.request.publish_stage
        config = self.request.config
        inputs: dict[str, object] = {
            "publish_stage": stage.value,
            "recovery_attempt": recovery,
            "max_recovery_attempts": max(0, config.runner.max_recovery_attempts),
        }
        if node_id == "implement":
            inputs["phase"] = "fix" if recovery else "implementation"
            if recovery:
                inputs["failure_type"] = failure_type
        elif node_id == "repair":
            inputs.update(phase="verifier_repair", commit_sha=self.committed_sha)
        elif node_id == "verifier":
            inputs.update(
                commit_sha=self.committed_sha,
                reexecute_evidence=not stage.skips_rv_reexecution
                and config.validation.reexecute_commands,
                independent_review=not stage.skips_independent_verification,
            )
        elif node_id == "evidence" and not stage.skips_review_and_repo_verification:
            from backend.core.use_cases.recovery_evidence import evidence_contract

            inputs["local_evidence_contract"] = evidence_contract(config)
        elif node_id == "prd":
            inputs["has_prd"] = self.has_prd
        elif node_id == "check":
            inputs["configured_commands"] = len(config.runner.verification_commands)
        return inputs
