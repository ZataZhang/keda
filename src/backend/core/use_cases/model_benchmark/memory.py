"""外部经验与工作流的四组对照、逐条消融及离线重建。"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from backend.core.shared.models.platform_support import require_posix_process_groups
from backend.core.shared.models.product_identity import state_home

from .common import runner_fingerprint, save_json
from .memory_cases import CASES, MARKERS, NOTES, MemoryWorkspace

_KIND = "workflow-memory"
_PAIRS = (("B", "A"), ("D", "C"), ("C", "A"), ("D", "B"))
_CONTROLS = {"review", "revoke", "compat"}


@dataclass(frozen=True)
class MemoryRequest:
    """显式实验范围，缺省只在本机运行受控样例。"""

    output: Path
    case: str | None = None
    ablate_top: int = 0
    repeats: int = 1
    seconds: int = 60
    live: bool = False
    calibration: Path | None = None
    preset: str | None = None
    register: bool = False
    max_calls: int | None = None
    holdout_evidence: Path | None = None


def _load(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("实验记录必须是 JSON 对象。")
    return payload


def _hash(payload: object) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _score(row: dict, expected: str) -> bool | None:
    if row.get("status") == "timeout":
        return False
    if row.get("status") != "finished" or row.get("observed") != row.get("expected_markers"):
        return None
    return row.get("artifact") == expected


def _comparison(groups: list[dict], positive: str, baseline: str) -> dict:
    wins = losses = both = neither = 0
    differences = {"input_tokens": [], "cost_usd": [], "seconds": []}
    for group in groups:
        scores = group["scores"]
        left, right = scores.get(positive), scores.get(baseline)
        if left is None or right is None:
            continue
        records = group.get("records", {})
        for field, values in differences.items():
            a = records.get(positive, {}).get(field)
            b = records.get(baseline, {}).get(field)
            if all(
                type(value) in (int, float) and math.isfinite(value) and value >= 0
                for value in (a, b)
            ):
                values.append(a - b)
        if left and right:
            both += 1
        elif left:
            wins += 1
        elif right:
            losses += 1
        else:
            neither += 1
    pairs = wins + losses + both + neither
    return {
        "label": f"{positive} − {baseline}",
        "pairs": pairs,
        "unknown": len(groups) - pairs,
        "wins": wins,
        "paired_deltas": {
            field: {"known_pairs": len(values), "total": sum(values) if values else None}
            for field, values in differences.items()
        },
        "losses": losses,
        "both": both,
        "neither": neither,
        "delta_pp": round(100 * (wins - losses) / pairs, 3) if pairs else None,
    }


def _cost(rows: list[dict]) -> dict:
    calls = {}
    for index, row in enumerate(rows):
        if row["status"] in {"unexposed", "missing", "invalid"}:
            continue
        key = (row.get("run_id"), row.get("invocation_id") or index)
        calls[key] = row
    known = [
        row["cost_usd"]
        for row in calls.values()
        if type(row.get("cost_usd")) in (int, float)
        and math.isfinite(row["cost_usd"])
        and row["cost_usd"] >= 0
    ]
    accepted = sum(row["passed"] is True for row in calls.values())
    tokens = [
        row["input_tokens"] + row["output_tokens"]
        for row in calls.values()
        if all(type(row.get(k)) is int and row[k] >= 0 for k in ("input_tokens", "output_tokens"))
    ]
    return {
        "calls": len(calls),
        "known_tokens": sum(tokens) if tokens else None,
        "token_coverage": len(tokens) / len(calls) if calls else None,
        "known_cost_usd": sum(known) if known else None,
        "cost_coverage": len(known) / len(calls) if calls else None,
        "cost_per_accepted_usd": sum(known) / accepted if known and accepted else None,
        "accepted": accepted,
        "human_takeover": None,
    }


def _calibrate() -> None:
    for metadata in CASES.values():
        case = metadata[-1]
        for _ in range(3):
            reference = {
                "status": "finished",
                "observed": [],
                "expected_markers": [],
                "artifact": metadata[-1],
            }
            if (
                _score(reference, case) is not True
                or _score({**reference, "artifact": "bad"}, case) is not False
                or _score({**reference, "observed": ["leak"]}, case) is not None
            ):
                raise ValueError("记忆评测校准失败。")


def _live_settings(request: MemoryRequest, plan: dict) -> dict:
    if not request.live:
        return {}
    if not request.calibration or not request.preset or not request.max_calls:
        raise ValueError("实跑须提供 --calibration、--preset、--max-calls。")
    if request.max_calls < plan["max_calls"]:
        raise ValueError("计划超过调用预算，未启动模型。")
    root = request.calibration.expanduser().resolve()
    previous = _load(root / "manifest.json")
    if (
        previous.get("mode") != "offline"
        or previous.get("fingerprint") != plan["fingerprint"]
        or not previous.get("complete")
    ):
        raise ValueError("校准过期、范围不同或尚未完成。")
    calibrated = memory_report(root, write=False)
    if not calibrated["complete"] or any(
        row["status"] != "finished"
        for arm in ("A", "B", "C", "D")
        for row in calibrated["ledger"][arm]
    ):
        raise ValueError("离线校准缺少可核验的记录。")
    adapter = os.environ.get("KC_MEMORY_EVAL_ADAPTER", "")
    if (
        os.environ.get("KC_MEMORY_EVAL_LIVE") != "1"
        or not Path(adapter).is_absolute()
        or not os.access(adapter, os.X_OK)
    ):
        raise ValueError("实跑需要显式开启并提供受信的隔离执行器 KC_MEMORY_EVAL_ADAPTER。")
    from backend.core.use_cases.agent_runner_factory import (
        build_app_config_from_settings,
        load_fresh_agent_runner_settings,
    )

    from .workflow import benchmark_model

    selected = benchmark_model(
        request.preset, build_app_config_from_settings(load_fresh_agent_runner_settings())
    )
    return {
        "adapter": adapter,
        "model": selected.model,
        "effort": selected.reasoning_effort,
        "seconds": request.seconds,
    }


def _observe(workspace: MemoryWorkspace, case: str, arm: str, live: dict) -> dict:
    omitted = int(arm[1:]) if len(arm) > 1 else 0
    markers = (
        [marker for index, marker in enumerate(MARKERS[:2], 1) if index != omitted]
        if arm not in ("A", "C")
        else []
    )
    if omitted > 2:
        return {"status": "unexposed", "reason": "预算截断，完整组未注入"}
    if live:
        save_json(workspace.repo / "live.json", live)
    started = time.monotonic()
    try:
        result = workspace.run(case, arm)
        return {
            **result,
            "expected_markers": markers,
            "status": "finished",
            "seconds": round(time.monotonic() - started, 3),
        }
    except TimeoutError:
        return {"status": "timeout", "seconds": workspace.seconds}


def run_memory_eval(request: MemoryRequest) -> dict:
    """执行隔离校准或已授权对照，保留未完成的计划和失败原因。"""
    require_posix_process_groups("kc eval memory")
    if request.case not in {None, "matrix", "ablation", *_CONTROLS, *CASES}:
        raise ValueError("未知记忆评测场景。")
    if request.case == "ablation" and not request.ablate_top:
        raise ValueError("单条消融须指定 --ablate-top。")
    if request.live and request.case in _CONTROLS:
        raise ValueError("兼容和人审场景仅接受离线运行。")
    _calibrate()
    cases = (
        []
        if request.case in _CONTROLS
        else ([request.case] if request.case in CASES else list(CASES))
    )
    arms = [
        "A",
        "B",
        "C",
        "D",
        *(f"D{i}" for i in range(1, min(request.ablate_top, len(NOTES)) + 1)),
    ]
    plan = {
        "experiment_kind": _KIND,
        "version": 1,
        "id": uuid4().hex,
        "mode": "live" if request.live else "offline",
        "cases": cases,
        "answers": {case: CASES[case][-1] for case in cases},
        "entries": [
            {"index": i, "marker": marker, "included": i <= 2}
            for i, marker in enumerate(MARKERS, 1)
        ],
        "arms": arms,
        "repeats": request.repeats,
        "seconds": request.seconds,
        "max_calls": len(cases) * request.repeats * len(arms),
        "seed": 1729,
        "fingerprint": _hash(
            [
                runner_fingerprint(),
                CASES,
                NOTES,
                cases,
                arms,
                [
                    _hash(Path(__file__).with_name(f).read_text(encoding="utf-8"))
                    for f in ("memory.py", "memory_cases.py", "memory_candidate.py")
                ],
            ]
        ),
        "source_version": hashlib.sha256("\n".join(NOTES).encode()).hexdigest(),
        "complete": False,
    }
    if request.holdout_evidence:
        from .memory_retirement import review_holdout

        supplied = _load(request.holdout_evidence.expanduser())
        plan["external_holdout"] = {**review_holdout(supplied), "digest": _hash(supplied)}
    live = _live_settings(request, plan)
    plan["preset"] = request.preset
    plan["model"] = live.get("model")
    plan["effort"] = live.get("effort")
    root = request.output.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=False)
    save_json(root / "manifest.json", plan)
    order = random.Random(plan["seed"])
    controls = (
        sorted(_CONTROLS)
        if request.case is None and not live
        else ([request.case] if request.case in _CONTROLS else [])
    )
    with tempfile.TemporaryDirectory(prefix="kc-memory-") as temp:
        staging = Path(temp)
        for control in controls:
            workspace = MemoryWorkspace(staging / control, request.seconds)
            facts = (
                workspace.run("irrelevant", "C")
                if control == "compat"
                else workspace.review(revoke=control == "revoke")
            )
            save_json(root / f"{control}.json", facts)
        for repeat in range(request.repeats):
            for case in cases:
                for arm in order.sample(arms, k=len(arms)):
                    name = f"{repeat}-{case}-{arm}"
                    try:
                        row = _observe(
                            MemoryWorkspace(staging / name, request.seconds), case, arm, live
                        )
                    except (ValueError, OSError, subprocess.SubprocessError) as error:
                        save_json(root / f"{name}.json", {"status": "error", "reason": str(error)})
                        memory_report(root)
                        raise
                    save_json(root / f"{name}.json", row)
    plan["controls"] = controls
    plan["complete"] = True
    plan["checksums"] = {
        p.name: _hash(_load(p)) for p in root.glob("*.json") if p.name != "manifest.json"
    }
    save_json(root / "manifest.json", plan)
    summary = memory_report(root)
    if request.register and summary["complete"]:
        save_json(
            state_home() / "memory-reports" / (plan["id"] + ".json"),
            {key: summary[key] for key in ("id", "mode", "comparisons")},
        )
    return summary


def memory_report(root: Path, *, write: bool = True) -> dict:
    """只从封存的记录重建比较，缺臂和未知费用不补零。"""
    plan = _load(root / "manifest.json")
    if plan.get("experiment_kind") != _KIND or plan.get("version") != 1:
        raise ValueError("不支持的记忆报告版本。")
    arms = plan["arms"]
    if (
        arms[:4] != ["A", "B", "C", "D"]
        or not set(arms) <= {"A", "B", "C", "D", "D1", "D2", "D3"}
        or not set(plan["cases"]) <= set(CASES)
        or not 1 <= plan["repeats"] <= 100
    ):
        raise ValueError("记忆实验清单不合法。")
    groups = []
    complete = plan["complete"]
    ledger = {arm: [] for arm in arms}
    for control in plan.get("controls", []):
        if control not in _CONTROLS:
            raise ValueError("未知校准项。")
        ref = root / f"{control}.json"
        if not ref.is_file() or _hash(_load(ref)) != plan.get("checksums", {}).get(ref.name):
            complete = False
    for repeat in range(plan["repeats"]):
        for case in plan["cases"]:
            scores = {}
            for arm in arms:
                path = root / f"{repeat}-{case}-{arm}.json"
                try:
                    row = (
                        _load(path)
                        if path.is_file() and not path.is_symlink()
                        else {"status": "missing"}
                    )
                except (ValueError, OSError):
                    row = {"status": "invalid"}
                if plan["complete"] and _hash(row) != plan["checksums"].get(path.name):
                    row = {"status": "invalid", "reason": "记录缺失或已变更"}
                if row.get("status") not in ("finished", "timeout", "unexposed"):
                    row.setdefault("status", "invalid")
                    complete = False
                scores[arm] = _score(row, plan["answers"][case])
                if scores[arm] is None and row["status"] != "unexposed":
                    complete = False
                ledger[arm].append({**row, "case": case, "repeat": repeat, "passed": scores[arm]})
            groups.append(
                {
                    "case": case,
                    "repeat": repeat,
                    "scores": scores,
                    "records": {arm: ledger[arm][-1] for arm in arms},
                }
            )
    contrasts = [*_PAIRS, *[("D", arm) for arm in arms[4:]]]
    comparisons = [_comparison(groups, *pair) for pair in contrasts] if groups else []
    summary = {
        "id": plan["id"],
        "mode": plan["mode"],
        "complete": complete,
        "comparisons": comparisons,
        "by_case": {
            case: [
                _comparison([g for g in groups if g["case"] == case], *pair) for pair in contrasts
            ]
            for case in plan["cases"]
        },
        "costs": {arm: _cost(rows) for arm, rows in ledger.items()},
        "ledger": ledger,
        "retirement": "unknown",
        "external_holdout": plan.get("external_holdout"),
        "review_cost_usd": None,
        "entries": plan["entries"],
        "source_version": plan.get("source_version"),
        "model": plan.get("model"),
        "effort": plan.get("effort"),
        "retirement_by_case": {
            case: {
                "decision": "unknown",
                "reason": "缺少独立来源、真人接管和等待证据",
                "preset": plan.get("preset"),
            }
            for case in plan["cases"]
        },
    }
    if write:
        save_json(root / "summary.json", summary)
        lines = [
            "# 记忆效果评测",
            "",
            "受控样例，未验证真实模型收益。"
            if plan["mode"] == "offline"
            else "模型试跑，仅供探索。",
            "A 原生，B 原生加经验，C 工作流，D 工作流加经验。Dn 表示从 D 移除第 n 条。",
            "缺少独立留出题与真人接管记录，退役结论未知。",
            "",
            "| 对照 | 有效对 | 前者独过 | 后者独过 | 不可比较 | 净贡献（百分点） |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for row in comparisons:
            delta = row["delta_pp"] if row["delta_pp"] is not None else "未知"
            lines.append(
                f"| {row['label']} | {row['pairs']} | {row['wins']} | {row['losses']} | {row['unknown']} | {delta} |"
            )
        lines += [
            "",
            "## 成本和覆盖率",
            "",
            "| 组 | 合格数 | 已知费用（美元） | 费用覆盖率 | 每次合格的已知费用（美元） |",
            "|---|---:|---:|---:|---:|",
        ]
        for arm, costs in summary["costs"].items():
            values = [
                costs[key]
                for key in ("accepted", "known_cost_usd", "cost_coverage", "cost_per_accepted_usd")
            ]
            lines.append(
                f"| {arm} | "
                + " | ".join("未知" if v is None else str(round(v, 6)) for v in values)
                + " |"
            )
        lines += ["", "## 逐题结果", "", "详见 [调用和费用账本](summary.json)。", ""]
        for group in groups:
            lines.append(
                f"- {group['case']} / {group['repeat'] + 1} "
                + ", ".join(
                    f"[{arm}]({group['repeat']}-{group['case']}-{arm}.json) "
                    + {True: "通过", False: "失败", None: "未知"}[score]
                    for arm, score in group["scores"].items()
                )
            )
        if external := summary["external_holdout"]:
            lines += [
                "",
                "## 独立留出证据（用户另行提供）",
                "",
                "此判断只适用于外部记录，未核实来源声明，不影响上面的试跑。",
                "",
                f"建议 `{external['decision']}`。{external['reason']}。范围与证据摘要见 summary.json。",
            ]
        (root / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def try_memory_report(root: Path) -> dict | None:
    """保留没有记忆类型标记的旧报告分派。"""
    manifest = root / "manifest.json"
    return (
        memory_report(root)
        if manifest.is_file() and _load(manifest).get("experiment_kind") == _KIND
        else None
    )


def memory_reports() -> list[dict]:
    """仅展示 CLI 主动登记的脱敏摘要，不接受外部路径。"""
    folder = state_home() / "memory-reports"
    if not folder.is_dir() or folder.is_symlink():
        return []
    reports = []
    paths = [p for p in folder.glob("*.json") if not p.is_symlink() and p.is_file()]
    for path in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
        try:
            if path.stat().st_size > 65536 or len(path.stem) != 32:
                continue
            record = _load(path)
            if record["id"] != path.stem or record["mode"] not in ("live", "offline"):
                continue
            int(path.stem, 16)
            labels = {f"{a} − {b}" for a, b in _PAIRS} | {"D − D1", "D − D2", "D − D3"}
            comparisons = []
            for row in record["comparisons"]:
                if row["label"] not in labels or any(
                    type(row[k]) is not int or row[k] < 0 for k in ("pairs", "unknown")
                ):
                    raise ValueError
                if row["delta_pp"] is not None and not -100 <= row["delta_pp"] <= 100:
                    raise ValueError
                comparisons.append(
                    {key: row[key] for key in ("label", "pairs", "unknown", "delta_pp")}
                )
            reports.append({"id": path.stem, "mode": record["mode"], "comparisons": comparisons})
        except (KeyError, ValueError, TypeError, OSError):
            continue
    return reports
