"""按预览三元组选择已经授权的本地校验，逐项返回实际回执。"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit, error_envelope
from backend.core.use_cases.issue_recovery import IssueRecovery
from backend.core.use_cases.recovery_evidence import EvidenceRecovery, EvidenceRecoveryConflict


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    if len(dict(pairs)) != len(pairs):
        raise ValueError("重复字段")
    return dict(pairs)


def read_selection(path: Path, repo_id: str) -> dict[int, str]:
    """只接收同仓库无重复的三元组数组，在首项执行前验证整个文件。"""
    try:
        rows = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, OSError, RecursionError) as exc:
        raise CliError("无法读取计划选择文件。", code=ExitCode.USAGE) from exc
    if not isinstance(rows, list) or not rows:
        raise CliError("请选择至少一个预览三元组。", code=ExitCode.USAGE)
    selected: dict[int, str] = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"repo_id", "issue_number", "plan_id"}
            or row["repo_id"] != repo_id
            or type(row["issue_number"]) is not int
            or row["issue_number"] <= 0
            or row["issue_number"] in selected
            or not isinstance(row["plan_id"], str)
            or not re.fullmatch("[0-9a-f]{24}", row["plan_id"])
        ):
            raise CliError("计划选择包含越仓、重复或无效字段。", code=ExitCode.USAGE)
        selected[row["issue_number"]] = row["plan_id"]
    return selected


def apply_selection(
    recovery: IssueRecovery, plans: list[dict[str, object]], selected: dict[int, str], fmt: str
) -> int:
    """按明确选择逐项复查，部分失败仍保留全部回执。"""
    current = {plan["issue_number"]: plan for plan in plans}
    receipts = []
    code = ExitCode.SUCCESS
    for number, plan_id in selected.items():
        plan = current.get(number)
        status = ExitCode.SUCCESS
        if not plan or plan["plan_id"] != plan_id:
            status, detail = ExitCode.CONFLICT, "计划已变化，请重新预览。"
        elif not (plan["safe"] or plan.get("queue_review")):
            status, detail = ExitCode.PERMISSION, "没有可执行的本地校验授权。"
        else:
            try:
                detail = EvidenceRecovery(
                    recovery, number, plan_id, bool(plan.get("queue_review"))
                ).apply()
            except EvidenceRecoveryConflict as exc:
                status, detail = ExitCode.CONFLICT, str(exc)
            except (RuntimeError, OSError, ValueError, sqlite3.Error):
                status, detail = (
                    ExitCode.CONFLICT,
                    "锁、归属、外部回执或证据校验未通过，请重新核对。",
                )
        code = max(code, status)
        receipts.append(
            {
                "issue_number": number,
                "plan_id": plan_id,
                "applied": status == ExitCode.SUCCESS,
                "exit_code": int(status),
                "detail": detail,
                "diagnosis": plan,
            }
        )
    result = {"version": 1, "repo_id": recovery.context.repo_id, "receipts": receipts}
    if code:
        result.update(error_envelope(CliError("所选步骤未全部完成。", code=code)))
    emit(result, fmt=fmt)
    return int(code)
