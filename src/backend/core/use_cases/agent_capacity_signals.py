"""上游 provider 额度上限、余额不足与恢复时间的统一识别规则。

各 agent 独有的特征声明在 :class:`AgentSpec.capacity_rules`（单一真相源），
本模块叠加全局通用兜底规则，向失败分类（``agent_runner_failure``）、评论摘要
（``agent_runner_failure_format``）、调用观测（``agent_invocation_tracing``）
与统计聚合（``console_stats``）提供同一份结构化判断。
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

from backend.core.shared.models.agent_spec import (
    BUILTIN_AGENT_SPECS,
    AgentCapacityRules,
    AgentSpec,
)


class ProviderCapacityKind(StrEnum):
    """上游 provider 容量/额度类失败的细分类型。"""

    QUOTA_LIMIT = "quota_limit"
    BALANCE_EXHAUSTED = "balance_exhausted"


@dataclass(frozen=True)
class ProviderCapacitySignal:
    """从 agent 失败输出中提取的结构化额度/余额信号。

    Attributes:
        kind: 细分类型（临时限流/用量上限 vs 账户欠费/余额不足）。
        reset_at: 可选的恢复时间文本；仅上游明确给出且非欠费时有值。
    """

    kind: ProviderCapacityKind
    reset_at: str | None = None


#: 全局兜底：账户余额不足（需人工充值，没有自动恢复窗口）。
_GLOBAL_BALANCE_EXHAUSTED_PATTERN = re.compile(
    r"insufficient\s+balance" r"|credit(?:s)?\s+(?:exhausted|insufficient)",
    re.IGNORECASE,
)

#: 全局兜底：临时用量上限 / 限流 / 过载特征。
#:
#: ``usage limit`` **不加** "exceeded/reached" 限定：codex 的原文是
#: "You've hit your usage limit."。数字状态码排除 Issue 编号和路径，
#: 但保留 ``HTTP-529`` 等原有错误格式。
_GLOBAL_QUOTA_LIMIT_PATTERN = re.compile(
    r"usage limit"
    r"|daily count exceeded"
    r"|insufficient[_\s]quota"
    r"|quota exceeded"
    r"|spend limit"
    r"|resource.exhausted"
    r"|request rejected \(429\)"
    r"|(?<!issue-)(?<![\w/#\\])429\b"
    r"|too many requests"
    r"|rate.?limit"
    r"|overloaded"
    r"|(?<!issue-)(?<![\w/#\\])529\b",
    re.IGNORECASE,
)

#: 全局兜底：两种常见重置时刻写法：Claude 的 "resets at <ISO>" 与
#: Codex 的 "try again at <自然语言时间>"。
_GLOBAL_RESET_AT_PATTERN = re.compile(
    r"resets\s+at\s+(?P<iso>\S+)" r"|try again\s+at\s+(?P<prose>[^\n]+)",
    re.IGNORECASE,
)


@lru_cache(maxsize=256)
def _compile_rule_pattern(pattern: str) -> re.Pattern[str]:
    """编译并缓存声明在 AgentSpec 中的规则正则。"""
    return re.compile(pattern, re.IGNORECASE | re.DOTALL)


def strip_agent_tool_lines(raw_text: str) -> str:
    """剔除结构化流式输出中的 ``[agent tool]`` 行，避免把工具内容误判为失败原因。"""
    return "\n".join(
        line for line in raw_text.splitlines() if not line.lstrip().startswith("[agent tool]")
    )


def extract_failure_output_text(exc: BaseException) -> str:
    """提取可供失败特征匹配的异常输出文本。

    子进程异常（``CalledProcessError``）跳过 ``str(exc)`` 中的命令行（可能包含
    工作树路径、Issue 编号或提示词），仅读取 ``output`` / ``stderr`` 并剔除
    ``[agent tool]`` 行；超时保留 ``timed out`` 语义，同时附带已捕获的部分输出。
    """
    if isinstance(exc, subprocess.TimeoutExpired):
        failure_text_parts = ["timed out"]
    elif isinstance(exc, subprocess.CalledProcessError):
        failure_text_parts = []
    else:
        failure_text_parts = [str(exc)]
    for attribute_name in ("output", "stderr"):
        attribute_value = getattr(exc, attribute_name, None)
        if attribute_value:
            output_text = (
                attribute_value.decode("utf-8", errors="replace")
                if isinstance(attribute_value, bytes)
                else str(attribute_value)
            )
            cleaned_text = strip_agent_tool_lines(output_text)
            if cleaned_text:
                failure_text_parts.append(cleaned_text)
    return "\n".join(failure_text_parts)


def extract_command_output_text(stdout: str, stderr: str) -> str:
    """从非零退出的 ``CommandResult`` 中提取剔除工具行后的输出文本。"""
    parts = [
        cleaned
        for raw_stream in (stdout, stderr)
        if raw_stream and (cleaned := strip_agent_tool_lines(raw_stream))
    ]
    return "\n".join(parts)


def _iter_applicable_rules(
    *,
    agent_name: str | None,
    agent_specs: Mapping[str, AgentSpec] | None,
) -> Iterable[AgentCapacityRules]:
    """按指定 agent 或全量已注册 spec 产出待匹配的容量规则。"""
    specs = agent_specs if agent_specs is not None else BUILTIN_AGENT_SPECS
    if agent_name is not None:
        spec = specs.get(agent_name)
        if spec is not None:
            yield spec.capacity_rules
        return
    for spec in specs.values():
        yield spec.capacity_rules


def _matches_any_rule(patterns: Iterable[str], failure_text: str) -> bool:
    """检查文本是否命中任一条声明式规则正则。"""
    for pattern in patterns:
        if _compile_rule_pattern(pattern).search(failure_text) is not None:
            return True
    return False


def _extract_reset_at(
    failure_text: str,
    *,
    rules_list: list[AgentCapacityRules],
) -> str | None:
    """从限流输出中提取恢复时间字符串；优先 agent 专属规则，再回落全局规则。"""
    for rules in rules_list:
        for pattern in rules.reset_at_patterns:
            match = _compile_rule_pattern(pattern).search(failure_text)
            if match is None:
                continue
            group_dict = match.groupdict()
            raw_reset = group_dict.get("reset_at")
            if raw_reset is None and match.lastindex:
                raw_reset = match.group(1)
            if raw_reset:
                cleaned = raw_reset.strip().rstrip(".,;)")
                if cleaned:
                    return cleaned
    global_match = _GLOBAL_RESET_AT_PATTERN.search(failure_text)
    if global_match is None:
        return None
    cleaned = (global_match.group("iso") or global_match.group("prose") or "").strip()
    cleaned = cleaned.rstrip(".,;)")
    return cleaned or None


def detect_provider_capacity_signal(
    failure_text: str,
    *,
    agent_name: str | None = None,
    agent_specs: Mapping[str, AgentSpec] | None = None,
) -> ProviderCapacitySignal | None:
    """从失败输出中识别上游 provider 的余额不足或用量上限信号。

    匹配顺序：
    1. 账户余额不足（agent 专属规则 → 全局兜底）— 优先于普通限流，因为欠费不会自动重置。
    2. 临时用量上限/限流（agent 专属规则 → 全局兜底），并按需提取 ``reset_at``。

    Args:
        failure_text: 已剥离命令行与 ``[agent tool]`` 行的失败文本。
        agent_name: 可选的当前执行器名；未指定时检查所有已注册 spec 的规则。
        agent_specs: 可选的已加载 ``AgentSpec`` 映射；省略时使用 ``BUILTIN_AGENT_SPECS``。

    Returns:
        命中时返回 :class:`ProviderCapacitySignal`，否则返回 ``None``。
    """
    if not failure_text:
        return None
    rules_list = list(_iter_applicable_rules(agent_name=agent_name, agent_specs=agent_specs))
    balance_patterns = (
        pattern for rules in rules_list for pattern in rules.balance_exhausted_patterns
    )
    if (
        _matches_any_rule(balance_patterns, failure_text)
        or _GLOBAL_BALANCE_EXHAUSTED_PATTERN.search(failure_text) is not None
    ):
        return ProviderCapacitySignal(kind=ProviderCapacityKind.BALANCE_EXHAUSTED)

    quota_patterns = (pattern for rules in rules_list for pattern in rules.quota_limit_patterns)
    if (
        _matches_any_rule(quota_patterns, failure_text)
        or _GLOBAL_QUOTA_LIMIT_PATTERN.search(failure_text) is not None
    ):
        reset_at = _extract_reset_at(failure_text, rules_list=rules_list)
        return ProviderCapacitySignal(kind=ProviderCapacityKind.QUOTA_LIMIT, reset_at=reset_at)
    return None


__all__ = [
    "ProviderCapacityKind",
    "ProviderCapacitySignal",
    "detect_provider_capacity_signal",
    "extract_command_output_text",
    "extract_failure_output_text",
    "strip_agent_tool_lines",
]
