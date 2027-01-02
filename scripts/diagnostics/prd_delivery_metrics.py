"""从只读 Console 账本按仓库和需求汇总交付，不使用标题、异常正文或模型自述。"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from backend.core.use_cases.agent_runner_token_stats import (
    _USAGE_INT_FIELDS,
    _parse_detail_json,
    _totals_from_payload,
)


@dataclass
class Delivery:
    """按需求维护一次有效交付和全部重试的观测成本。"""

    runs: int = 0
    tracked: int = 0
    qualified: bool = False
    takeover: bool = False
    blocked: bool = False
    seen: set[str] = field(default_factory=set)
    resolved: set[str] = field(default_factory=set)
    repeated: int = 0
    observations: int = 0

    def observe(self, facts: dict, state: str) -> None:
        """仅完整核实可确认消除，后续复发重新算作开放。"""
        self.takeover |= facts.get("human_takeover") is True
        self.blocked |= bool(facts.get("framework_blocker")) and state == "failed"
        for fingerprint in facts.get("finding_ids", []):
            self.observations += 1
            self.repeated += fingerprint in self.seen
            self.seen.add(fingerprint)
            self.resolved.discard(fingerprint)
        if facts.get("review_passed") is True:
            self.resolved.update(self.seen.intersection(facts.get("resolved_ids", [])))


def _ratio(count: int, denominator: int) -> float | None:
    return count / denominator if denominator else None


def report(db: sqlite3.Connection, since: str = "", repositories: tuple[str, ...] = ()) -> dict:
    """只读取顶层需求及明确关联的子图。无可比较证据时保留空值。"""
    owners: dict[str, Delivery] = {}
    issues: dict[tuple[str, int], Delivery] = {}
    workflows = {}
    outcomes = Counter()
    other = 0
    children = []
    for run, repo, issue, kind, state, trigger in db.execute(
        """SELECT run_id,repository_id,issue_number,workflow_id,state,trigger_inputs_json
        FROM workflow_runs WHERE created_at>=? ORDER BY created_at""",
        (since,),
    ):
        if repositories and repo not in repositories:
            continue
        inputs = _parse_detail_json(trigger)
        if kind != "delivery":
            children.append((run, repo, inputs.get("parent_run_id"), kind, state))
            continue
        if not issue or "source/prd" not in (inputs.get("labels") or []):
            other += 1
            continue
        owner = issues.setdefault((repo, issue), Delivery())
        owner.runs += 1
        outcomes[state] += 1
        owners[run] = owner
        workflows[run] = (repo, kind, state, run)
    for run, repo, parent, kind, state in children:
        if parent in owners and workflows[parent][0] == repo:
            owners[run] = owners[parent]
            workflows[run] = (repo, kind, state, workflows[parent][3])
    terminal_failures = {}
    blockers = {}
    tracked = set()
    verdicts = {}
    for run, node, state, raw in db.execute(
        """SELECT run_id,node_id,state,outputs_json FROM workflow_node_executions
        WHERE created_at>=? ORDER BY created_at,activation_index""",
        (since,),
    ):
        if run not in owners:
            continue
        facts = _parse_detail_json(raw)
        owner = owners[run]
        _, kind, status, parent = workflows[run]
        if kind == "delivery":
            if (
                node == "claim"
                and facts.get("delivery_tracking_version") == 1
                and run not in tracked
            ):
                tracked.add(run)
                owner.tracked += 1
            if status == "failed" and state == "failed":
                terminal_failures[run] = node
                if reason := facts.get("framework_blocker"):
                    blockers[run] = reason
            if node == "prepare" and state == "failed" and status == "failed":
                owner.blocked = True
        owner.observe(facts, state)
        if kind == "publication" and node == "final_verify":
            verdicts[parent] = bool(
                workflows[parent][2] == "succeeded"
                and status == "succeeded"
                and state == "succeeded"
                and facts.get("verdict_present") is True
                and facts.get("verdict_marker_found") is True
                and facts.get("verdict_risk") in ("green", "yellow")
                and facts.get("verified_head_sha")
                and facts["verified_head_sha"] == facts.get("verdict_input_sha")
                and facts.get("pr_url")
            )
    for parent, passed in verdicts.items():
        owners[parent].qualified |= passed
    calls: dict[tuple[str, str], int | None] = {}
    for run, invocation, event, raw in db.execute(
        """SELECT run_id,invocation_id,event_type,detail_json FROM agent_invocation_events
        WHERE occurred_at>=?""",
        (since,),
    ):
        if not run or run.removeprefix("workflow:") not in owners:
            continue
        key = (run, invocation)
        calls.setdefault(key, None)
        if event == "invocation_finished":
            usage = _parse_detail_json(raw).get("token_usage")
            totals = _totals_from_payload(usage)
            if totals and all(
                type(usage.get(k)) is int and usage[k] >= 0 for k in _USAGE_INT_FIELDS
            ):
                calls[key] = totals.total_tokens
    group = list(issues.values())
    qualified = sum(task.qualified for task in group)
    automated = sum(
        task.qualified and not task.takeover and task.tracked == task.runs for task in group
    )
    complete = sum(task.tracked == task.runs for task in group)
    billed = [amount for amount in calls.values() if amount is not None]
    return {
        "issues": len(group),
        "runs": dict(outcomes),
        "other_delivery_runs": other,
        "failed_nodes": dict(Counter(terminal_failures.values())),
        "framework_reasons": dict(Counter(blockers.values())),
        "qualified": qualified,
        "qualified_rate": _ratio(qualified, len(group)),
        "tracked_issues": complete,
        "observed_takeovers": sum(task.takeover for task in group)
        if complete and complete == len(group)
        else None,
        "autonomous_rate": _ratio(automated, complete),
        "framework_blocked_issues": sum(task.blocked for task in group),
        "framework_blocked_rate": _ratio(
            sum(task.blocked and task.tracked == task.runs for task in group), complete
        ),
        "finding_count": sum(len(task.seen) for task in group),
        "resolution_rate": _ratio(
            sum(len(task.resolved) for task in group), sum(len(task.seen) for task in group)
        ),
        "repeat_rate": _ratio(
            sum(task.repeated for task in group), sum(task.observations for task in group)
        ),
        "calls": len(calls),
        "calls_with_usage": len(billed),
        "observed_tokens": sum(billed) if billed else None,
        "tokens_per_qualified": _ratio(sum(billed), qualified)
        if billed and len(billed) == len(calls)
        else None,
    }


def main() -> None:
    """用带偏移的开始时间筛选，输出无原始内容的 JSON。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--since", type=datetime.fromisoformat)
    parser.add_argument("--repo-id", action="append", default=[])
    args = parser.parse_args()
    if args.since and not args.since.tzinfo:
        parser.error("--since 需要明确时区")
    since = args.since.astimezone(UTC).isoformat(timespec="microseconds") if args.since else ""
    with closing(
        sqlite3.connect(args.db.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.execute("BEGIN")
        print(json.dumps(report(db, since, tuple(args.repo_id)), indent=2))


if __name__ == "__main__":
    main()
