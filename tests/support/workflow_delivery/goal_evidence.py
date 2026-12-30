"""对真实入口回放结果断言并导出逐轮请求、预算及本地替身观察结果。"""

import json
import re
import socket
import subprocess
import sys
from pathlib import Path

OUTPUT = (
    Path(__file__).resolve().parents[3]
    / "tasks/evidence/P0-BUG-20261222-110334-prd-goal-drift-recovery"
)
GROUPS = {
    1: ("old", "export", "contract"),
    2: ("delete", "defer", "legal", "approved", "empty", "notes", "checked", "closeout", "blocked"),
    3: ("doc", "investigate", "stall", "takeover", "resume"),
    4: ("handoff", "unknown"),
}


def _check_readback(
    case: str, environment: dict[str, str], budget: list[list[str]], logs: str
) -> dict:
    """对照每轮请求、CLI 终态与进程退出后独立读取的状态。"""
    output = subprocess.check_output(
        [sys.executable, str(Path(__file__).with_name("goal_readback.py"))],
        env=environment,
        text=True,
    )
    persisted = json.loads(output)
    outcomes = {
        "stall": ["failed"],
        "takeover": ["blocked"],
        "resume": ["deferred", "completed"],
    }.get(case, ["completed"])
    phases = [
        json.loads(line.removeprefix("KC_PROGRESS "))["phase"]
        for line in logs.splitlines()
        if line.startswith("KC_PROGRESS ") and '"event":"run.finished"' in line
    ]
    assert phases[-1] == {"completed": "draft_pr_published"}.get(outcomes[-1], outcomes[-1])
    if case == "resume":
        assert "recovery state=waiting" in logs
    used = len(budget) - 1
    assert budget == [[]] + [[f"{index}/2"] for index in range(1, used + 1)]
    assert persisted == {"used": used, "limit": 2, "remaining": 2 - used, "outcomes": outcomes}, (
        case,
        persisted,
        budget,
    )
    return persisted


def collect(case: str, directory: Path, environment: dict[str, str]) -> None:
    """只导出脱敏后的请求、CLI 输出及交接，不上传夹具配置或私钥。"""
    group = next(key for key, cases in GROUPS.items() if case in cases)
    state = json.loads((directory / "forge-state.json").read_text(encoding="utf-8"))
    logs = (directory / "raw.log").read_text(encoding="utf-8")
    requests = [
        json.loads(line)
        for line in (directory / "requests.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    comments = [
        entry["body"] for entry in state["issue_comments"] if "kc:claim " not in entry["body"]
    ]
    tree = directory / "repository/.kc-worktrees/kc/owner/repo/issue-1"
    samples = directory / "sample.json"
    archive = list((tree / "tasks/archive").glob("*.md"))
    work = [
        prompt
        for prompt in requests
        if prompt.lstrip().startswith(("Complete GitHub", "Repair GitHub"))
    ]
    assert work and len(work) <= (7 if case in ("old", "export") else 4)
    passed = case in ("export", "legal", "approved", "blocked", "doc", "investigate", "resume")
    assert ('"status":"succeeded"' in logs) == passed, case
    if passed:
        assert len(state["pull_requests"]) == 1 and archive
    if case in ("delete", "defer", "empty", "unknown"):
        assert not archive
        assert (
            "缺失认领时的执行责任"
            if case in ("delete", "defer")
            else "基线未知"
            if case == "unknown"
            else "清单以外"
        ) in "".join(work[1:])
        assert not any("Finish the delivery closeout" in prompt for prompt in requests)
    if case == "approved":
        original = (directory / "repository" / "tasks/pending" / archive[0].name).read_text(
            encoding="utf-8"
        )
        assert (
            original.count("- [ ] 本地导出") == 10
            and archive[0].read_text(encoding="utf-8").count("- [~] 本地导出") == 10
        )
    if case in ("notes", "checked", "closeout"):
        assert not archive and "尚未核实实现" in work[1]
        assert all("[WIP]" in pr["body"] for pr in state["pull_requests"])
        assert not any("Finish the delivery closeout" in prompt for prompt in requests)
        if case != "notes":
            pending = next((tree / "tasks/pending").glob("*.md")).read_text(encoding="utf-8")
            assert pending.count("- [x] 本地导出") == 10 and "待人工验收" in pending
            assert ("## Change Log" in pending) == (case == "checked")
    if case == "doc":
        assert len(work) == 1 and any("只读核实交付物" in prompt for prompt in requests)
        assert "[x] README.md" in archive[0].read_text(encoding="utf-8")
    if case == "old":
        assert len(work) == 7 and not samples.exists()
        assert "without a commit request" in work[-1]
    if case in ("export", "blocked", "handoff"):
        assert json.loads(samples.read_text(encoding="utf-8")) == {"rows": [1, 2]}
        report = archive[0].read_text(encoding="utf-8")
        assert "验证阻塞" in report and report.count("- [ ] 本地导出") == 10
    if case == "export":
        assert len(work) == 2
        assert all(
            word in work[1]
            for word in ("本地导出", "先实现可独立验证", "真实命令读回", "在线账号", "未知条件")
        )
    if case in ("contract", "takeover", "resume"):
        assert len(requests) == 1
    if case in ("contract", "takeover"):
        assert '"phase":"blocked"' in logs and not state["pull_requests"]
    if case == "investigate":
        assert len(work) == 3 and "接口已核实" in work[2]
    if case == "stall":
        assert len(work) == 2
    if case == "handoff":
        assert len(work) == 4
        handoff = next(body for body in comments if "kc:failure-context" in body)
        assert all(
            term in handoff
            for term in (
                "首要缺口",
                "管理员",
                "sample.json",
                "最近错误",
                "without a commit request",
                "[REDACTED]",
            )
        )
        assert "fixtureSecret" not in "".join(comments) + logs
        assert any("首要缺口" in body and "(live)" in body for body in comments)
    budget = [re.findall(r"Recovery attempt: (\d+/\d+)", prompt)[:1] for prompt in work]
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tree, text=True).strip()
    payload = json.dumps(
        dict(
            case=case,
            head=sha,
            attempts=len(work),
            recovery=budget,
            **(
                {"readback": _check_readback(case, environment, budget, logs)} if group == 3 else {}
            ),
            requests=requests,
            comments=comments,
            cli=logs.splitlines(),
            sample=samples.read_text(encoding="utf-8") if samples.exists() else None,
        ),
        ensure_ascii=False,
        indent=2,
    )
    payload = (
        payload.replace(str(directory), "<SCENE>")
        .replace(str(Path.home()), "<HOME>")
        .replace(socket.gethostname(), "<HOST>")
    )
    payload = re.sub(r"ghp_[A-Za-z0-9_]+", "[REDACTED]", payload)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / f"rv-{group}-{case}.txt").write_text(payload + "\n", encoding="utf-8")
    print("PASS", case, len(work), budget, flush=True)
