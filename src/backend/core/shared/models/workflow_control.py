"""会话控制请求、回执与执行器投递结果。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WorkflowControlAction(StrEnum):
    """针对同一 Agent 执行实例的控制动作。"""

    STEER = "steer"
    PAUSE = "pause"
    RESUME = "resume"
    INTERRUPT = "interrupt"
    CANCEL = "cancel"
    FORK = "fork"


class WorkflowControlStatus(StrEnum):
    """控制请求在投递与回读后的实际状态。"""

    REQUESTED = "requested"
    APPLIED = "applied"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


class WorkflowControlRequest(BaseModel):
    """由操作者提交的一次精确控制请求。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: WorkflowControlAction
    execution_id: str = Field(min_length=1, max_length=128)
    attempt_id: str = Field(min_length=1, max_length=128)
    expected_state_version: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    operator: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:@/+=-]{0,127}$")
    message: str | None = Field(default=None, max_length=8000)

    @model_validator(mode="after")
    def validate_message_scope(self) -> WorkflowControlRequest:
        """只允许 steer 携带补充文本，其他动作不得夹带隐式指令。"""
        if self.action is WorkflowControlAction.STEER and not self.message:
            raise ValueError("steer 必须提供非空 message。")
        if self.action is not WorkflowControlAction.STEER and self.message is not None:
            raise ValueError("只有 steer 可以携带 message。")
        return self

    @property
    def message_digest(self) -> str | None:
        """返回补充文本的不可逆摘要，避免审计保存原文。"""
        if self.message is None:
            return None
        return hashlib.sha256(self.message.encode("utf-8")).hexdigest()

    @property
    def request_digest(self) -> str:
        """计算幂等比较所需的完整请求指纹。"""
        canonical_request = {
            **self.model_dump(mode="json", exclude={"message"}),
            "message_sha256": self.message_digest,
            "message_length": len(self.message) if self.message is not None else None,
        }
        canonical_json = json.dumps(
            canonical_request, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


class WorkflowControlReceipt(BaseModel):
    """独立客户端可回读的控制回执，不包含补充文本原文。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: str
    state_version: str
    request_id: str
    request_digest: str
    run_id: str
    execution_id: str
    attempt_id: str
    action: WorkflowControlAction
    expected_state_version: str
    operator: str
    status: WorkflowControlStatus
    detail: str
    message_sha256: str | None = None
    message_length: int | None = None
    delivery_count: int = Field(ge=0, le=1)
    child_thread_id: str | None = None
    requested_at: str
    updated_at: str


@dataclass(frozen=True)
class WorkflowControlRegistration:
    """登记结果及仅供本次投递使用的执行器绑定。"""

    receipt: WorkflowControlReceipt
    deliver: bool
    session_id: str | None
    effective_agent_config: dict[str, object] = field(default_factory=dict)
    message: str | None = None


@dataclass(frozen=True)
class WorkflowControlOutcome:
    """执行器在一次实际调用后返回的可持久化结果。"""

    status: Literal["applied", "rejected", "unknown"]
    detail: str
    child_thread_id: str | None = None


class WorkflowControlConflictError(RuntimeError):
    """请求版本或幂等内容与已登记事实冲突。"""
