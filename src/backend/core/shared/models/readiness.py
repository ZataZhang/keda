"""跨仓条件的封闭语法。任务只能给出版本、登记名和比较值。"""

import re
from dataclasses import dataclass

_NAME = r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}"
_VALUE = r"[A-Za-z0-9][A-Za-z0-9_./+-]{0,127}"
_RELEASE = re.compile(rf"released\(tag=({_VALUE})(,source=tag)?\)")
_DEPLOY = re.compile(rf"deployed\(environment=({_NAME}),version=({_VALUE})\)")
_CUSTOM = re.compile(rf"custom\(name=({_NAME}),expected=({_VALUE})\)")


@dataclass(frozen=True)
class Readiness:
    """同一条边上的所有条件都必须成立。"""

    tag: str = ""
    tag_only: bool = False
    environment: str = ""
    version: str = ""
    checks: tuple[tuple[str, str], ...] = ()

    @classmethod
    def parse(cls, tokens: list[str]) -> "Readiness":
        """解析规范化的条件列表，拒绝重复或互相矛盾的约束。"""
        tag = environment = version = ""
        tag_only = False
        checks = {}
        for token in tokens:
            if (release := _RELEASE.fullmatch(token)) and not tag:
                tag, tag_only = release[1], bool(release[2])
            elif (deploy := _DEPLOY.fullmatch(token)) and not environment:
                environment, version = deploy.groups()
            elif (custom := _CUSTOM.fullmatch(token)) and custom[1] not in checks:
                checks[custom[1]] = custom[2]
            else:
                raise ValueError("未知、重复或格式错误的交付条件")
        if (tag and version and tag != version) or len(checks) > 8:
            raise ValueError("版本冲突或检查数量超限")
        return cls(tag, tag_only, environment, version, tuple(sorted(checks.items())))

    def tokens(self) -> list[str]:
        """生成供 PRD、命令行和隐藏声明共用的表示。"""
        terms = []
        if self.tag:
            suffix = ",source=tag" if self.tag_only else ""
            terms.append(f"released(tag={self.tag}{suffix})")
        if self.environment:
            terms.append(f"deployed(environment={self.environment},version={self.version})")
        terms.extend(f"custom(name={name},expected={value})" for name, value in self.checks)
        return terms


@dataclass(frozen=True)
class ProbeRequest:
    """从本机授权表选出的固定来源及缓存隔离范围。"""

    policy: dict
    scope: tuple[str, ...]
    reuse: dict | None = None


@dataclass(frozen=True)
class ProbeObservation:
    """只在本进程内传递已选出的结构化值，禁止输出原文。"""

    checked_at: float
    next_at: float
    value: object = None
    reason: str = ""
