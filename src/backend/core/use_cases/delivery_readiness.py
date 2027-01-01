"""在上游身份及交付已确认后核对维护者登记的实际运行记录。"""

import hashlib
import json
import re
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from backend.core.shared.models.agent_runner import UpstreamDelivery
from backend.core.shared.models.readiness import ProbeRequest, Readiness


@dataclass
class DeliveryRead:
    """建边只校验配置；仅一次队列扫描显式传入共享缓存。"""

    validate_only: bool = False
    target: int | None = None
    reuse: dict | None = None
    expires_at: float = float("inf")
    failure_kind: str = ""

    @property
    def fresh(self) -> bool:
        """同一次决策的所有读数在最后一次查询结束后仍须有效。"""
        return time.time() < self.expires_at


def approved_probes(source: dict, requirements: Readiness) -> list[tuple[str, str, dict]]:
    """所有名字先授权再请求，任何未知名称阻止整条边的读取。"""
    approved = []
    if requirements.environment:
        policy = source["environments"][requirements.environment]
        if not isinstance(policy["service"], str) or not policy["service"]:
            raise ValueError("缺少目标服务")
        approved.append(("environment", requirements.version, policy))
    for name, expected in requirements.checks:
        approved.append(("custom", expected, source["checks"][name]))
    for _, _, policy in approved:
        if not all(
            isinstance(policy[key], str) and policy[key] for key in ("field", "address", "url")
        ):
            raise ValueError("未登记完整的只读来源")
    return approved


def matches_build(source: dict, version: str, merge: str, build: str) -> bool:
    """仅接受相同提交，或本机维护者对该版本登记的唯一构建映射。"""
    if not isinstance(build, str) or not re.fullmatch("[a-f0-9]{40}", build) or build == "0" * 40:
        return False
    mapping = source.get("builds", {}).get(version)
    if mapping is None:
        return merge == build
    return mapping["merge"] == merge and mapping["commit"] == build


def _replica_status(
    records: object, source: dict, delivery: UpstreamDelivery, policy: dict
) -> tuple[bool, str]:
    requirements = delivery.reference.readiness
    if not isinstance(records, list) or not records:
        return False, "未知"
    versions = set()
    for replica in records:
        if not isinstance(replica, dict) or not all(
            isinstance(replica.get(field), str) and replica[field]
            for field in ("repository_id", "environment", "service", "version", "commit")
        ):
            return False, "未知"
        if (
            replica.get("repository_id") != source["node_id"]
            or replica.get("environment") != requirements.environment
            or replica.get("service") != policy["service"]
        ):
            return False, "环境、服务或来源不符"
        version = replica.get("version")
        if version != requirements.version and (
            not isinstance(version, str)
            or not re.fullmatch(r"v?[0-9]{1,8}(?:\.[0-9]{1,8}){0,3}", version)
        ):
            return False, "未知或不符"
        if not re.fullmatch("[a-f0-9]{40}", replica["commit"]):
            return False, "未知"
        versions.add(version)
        if not matches_build(
            source, requirements.version, delivery.merge_sha, replica.get("commit")
        ):
            return False, version + "（提交不符）"
    return versions == {requirements.version}, next(iter(versions)) if len(
        versions
    ) == 1 else "混合版本"


def verify_probes(
    delivery: UpstreamDelivery, source: dict, client, read: DeliveryRead
) -> UpstreamDelivery:
    """匹配所有副本和命名检查。投影不包含响应正文、任意字段或凭据。"""
    requirements = delivery.reference.readiness
    probes = approved_probes(source, requirements)
    if read.validate_only or not probes or delivery.waiting_reason:
        return delivery
    revision = hashlib.sha256(json.dumps(source, sort_keys=True).encode()).hexdigest()
    for kind, expected, policy in probes:
        scope = (
            revision,
            delivery.merge_sha,
            requirements.environment,
            requirements.tag or requirements.version,
        )
        observation = client.read_delivery_probe(ProbeRequest(policy, scope, read.reuse))
        read.expires_at = min(read.expires_at, observation.next_at)
        actual = observation.reason
        if actual:
            read.failure_kind = "unknown"
        if not actual:
            if not read.fresh:
                actual = "已过期"
                read.failure_kind = "unknown"
            elif kind == "environment":
                matched, actual = _replica_status(observation.value, source, delivery, policy)
                if matched:
                    continue
                if actual in {"未知", "未知或不符"}:
                    read.failure_kind = "unknown"
            elif type(observation.value) in (int, str):
                if str(observation.value) == expected:
                    continue
                actual = "检查字段不符"
            else:
                actual = "检查字段不可核实"
                read.failure_kind = "unknown"
        if not read.failure_kind:
            read.failure_kind = "unmet"
        checked = (
            datetime.fromtimestamp(observation.checked_at, UTC)
            .astimezone()
            .isoformat(timespec="seconds")
        )
        retry = (
            datetime.fromtimestamp(observation.next_at, UTC)
            .astimezone()
            .isoformat(timespec="seconds")
        )
        return replace(
            delivery,
            waiting_reason=f"期望 {expected} · 实际 {actual} · 查询 {checked} · 下次检查 {retry}",
        )
    if not read.fresh:
        read.failure_kind = "unknown"
        return replace(delivery, waiting_reason="前序检查已过期，请重新检查")
    return replace(delivery, verified_readiness=requirements)
