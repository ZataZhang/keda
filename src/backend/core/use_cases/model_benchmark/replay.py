"""从固定评测端运行两份可信提交，输出逐题可追溯的恢复对照。"""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from backend.core.shared.models.platform_support import require_posix_process_groups
from backend.engines.model_evaluation.service import EvaluationActionError

from .common import runner_fingerprint, save_json
from .replay_cases import CI_SCENARIOS, CI_STATES, CI_SUITE, CONTROLS, SCENARIOS, SUITE, compare
from .replay_observer import Cell, observe
from .replay_workspace import freeze_backend, resolve_local

_ARMS = ("baseline", "candidate")


@dataclass(frozen=True)
class ReplayRequest:
    """两份本地 Git 引用和本次独占的结果目录。"""

    repository: Path
    baseline: str
    candidate: str
    output: Path
    suite: str = SUITE


def _digest(payload: object) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def _render_side(side: dict) -> str:
    counts = side.get("counts")
    if not counts:
        return f"INCONCLUSIVE {side['reason']}"
    if "reviews" in side:
        return f"{side['status']} {side['reason']}"
    phases = "/".join(str(counts[key]) for key in ("worktree", "staged", "final"))
    return f"{side['status']} {phases} 共 {counts['total']} 次，{side['reason']}"


def render_report(report: dict) -> str:
    """CLI 与落盘报告共享同一结论、成本和证据入口。

    Args:
        report: 已判定的回放报告。

    Returns:
        人读 Markdown。
    """
    supervision = report["suite"] == CI_SUITE
    lines = [
        f"# {report['suite']} · {report['verdict']}",
        "",
        *(f"- {reason}" for reason in report["reasons"]),
        "",
        *(f"{arm} `{report['versions'][arm]['commit']}`" for arm in _ARMS),
        "",
        "差值为候选减基线的监督次数，按是否正确接续判分。"
        if supervision
        else "检查按工作树 / 暂存后 / 提交后计数。差值为候选减基线。",
        "",
        "| 题目 | 基线 | 候选 | 监督次数差 |"
        if supervision
        else "| 题目 | 基线 | 候选 | 检查差值 |",
        "|---|---|---|---|",
    ]
    for row in report["cases"]:
        delta = row["check_delta"]
        difference = "—" if delta is None else f"{delta:+d}"
        links = [f"[{_render_side(row[arm])}]({row[arm]['evidence']}/result.json)" for arm in _ARMS]
        lines.append(f"| {row['case']} | {links[0]} | {links[1]} | {difference} |")
    return "\n".join([*lines, "", f"证据目录 {report['output_dir']}", ""])


def _run_cells(
    output: Path, versions: dict, progress: Callable[[str], None], scenarios: tuple
) -> list[dict]:
    rows = {scenario.name: {"case": scenario.name} for scenario in scenarios}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {}
        for scenario in scenarios:
            for arm, version in versions.items():
                # 路径不能向受测进程提示本题是否会在下一轮恢复。
                root = output / "cells" / uuid4().hex
                if "error" in version:
                    root.mkdir(parents=True)
                    result = {
                        "status": "INCONCLUSIVE",
                        "reason": version["error"],
                        "evidence": str(root.relative_to(output)),
                    }
                    save_json(root / "result.json", result)
                    rows[scenario.name][arm] = result
                    continue
                cell = Cell(root, scenario, output / "versions" / arm, version["digest"])
                futures[pool.submit(observe, cell)] = (scenario.name, arm)
        for future in as_completed(futures):
            name, arm = futures[future]
            result = future.result()
            rows[name][arm] = result
            progress(f"{name} {arm} {result['status']}")
    seeds = {row[arm]["seed"] for row in rows.values() for arm in _ARMS if "seed" in row[arm]}
    for row in rows.values():
        if len(seeds) > 1:
            for arm in _ARMS:
                row[arm].update(status="INCONCLUSIVE", reason="任务起始提交不一致")
        baseline, candidate = row["baseline"].get("counts"), row["candidate"].get("counts")
        row["check_delta"] = (
            candidate["total"] - baseline["total"] if baseline and candidate else None
        )
    return list(rows.values())


def run_replay(request: ReplayRequest, *, progress: Callable[[str], None]) -> dict:
    """按同一题目和预算运行两版生产编排，候选不参与本次判分。

    Args:
        request: 本地输入引用和输出路径。
        progress: 已完成单格的进度接收器。

    Returns:
        包含逐题证据路径与比较结论的报告。

    Raises:
        EvaluationActionError: 评测集错误或结果目录已存在。
        ValueError: 非本地 Git 提交。
    """
    require_posix_process_groups("kc eval replay")
    if request.suite not in (SUITE, CI_SUITE):
        raise EvaluationActionError("invalid", f"离线回放仅支持 {SUITE} 或 {CI_SUITE}")
    repository = request.repository.expanduser().resolve()
    resolved = {
        ref: resolve_local(repository, ref)
        for ref in dict.fromkeys((request.baseline, request.candidate))
    }
    versions = {arm: resolved[getattr(request, arm)].copy() for arm in _ARMS}
    output = request.output.expanduser().resolve()
    try:
        output.mkdir(mode=0o700, parents=True)
    except FileExistsError as error:
        raise EvaluationActionError("conflict", f"回放目录已存在 {output}") from error
    fingerprint = runner_fingerprint()
    for arm, version in versions.items():
        try:
            version["digest"] = freeze_backend(repository, version, output / "versions" / arm)
        except (ValueError, OSError, subprocess.SubprocessError) as failure:
            version["error"] = f"无法冻结受测源码，{failure}"
    supervision = request.suite == CI_SUITE
    scenarios = CI_SCENARIOS if supervision else SCENARIOS
    controls = (
        {"initial": "PENDING", "workflow": False, "seconds": CONTROLS["seconds"]}
        if supervision
        else CONTROLS
    )
    manifest = {
        "suite": request.suite,
        "versions": versions,
        "judge": fingerprint,
        "controls": controls,
        "controls_digest": _digest(controls),
        "scenarios": [
            {"name": case.name, "state": CI_STATES[case.name]} if supervision else asdict(case)
            for case in scenarios
        ],
        "suite_digest": _digest(CI_STATES)
        if supervision
        else _digest(
            [
                [
                    scenario.name,
                    scenario.passes_at,
                    [
                        (scenario.answer(number), scenario.response(number))
                        for number in range(1, 2 + CONTROLS["recoveries"])
                    ],
                ]
                for scenario in scenarios
            ]
        ),
        "output_dir": str(output),
    }
    save_json(output / "manifest.json", manifest)
    rows = _run_cells(output, versions, progress, scenarios)
    verdict, reasons = compare(rows, scenarios)
    if verdict == "IMPROVED" and versions["baseline"]["commit"] == versions["candidate"]["commit"]:
        verdict, reasons = "INCONCLUSIVE", ["同一提交出现不同表现，不能归因于版本变化"]
    if runner_fingerprint() != fingerprint:
        verdict, reasons = "INCONCLUSIVE", ["运行期间评测器源码已改变"]
    report = {**manifest, "verdict": verdict, "reasons": reasons, "cases": rows}
    save_json(output / "report.json", report)
    (output / "report.md").write_text(render_report(report), encoding="utf-8")
    return report
