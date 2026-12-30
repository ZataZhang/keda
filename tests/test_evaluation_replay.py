"""恢复评测的判分反例与真实 Git、生产编排回读。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from backend.core.use_cases.model_benchmark.replay_cases import (
    SCENARIOS,
    Scenario,
    compare,
    score_case,
)
from backend.core.use_cases.model_benchmark.replay_observer import Cell, observe
from backend.core.use_cases.model_benchmark.replay_workspace import (
    environment,
    freeze_backend,
    resolve_local,
)


@pytest.mark.parametrize("suffix", [[], ["push", "origin"], ["merge-base", "--is-ancestor"]])
def test_original_objects_flag_does_not_authorize_other_commands(tmp_path, suffix):
    """原始对象选项仅用于固定引用的共同祖先查询。"""
    from backend.core.use_cases.model_benchmark.replay_worker import _allowed_git

    assert not _allowed_git(tmp_path, ["git", "--no-replace-objects", *suffix])


def _matrix() -> list[dict]:
    return [
        {
            "case": scenario.name,
            **{
                arm: {
                    "status": "PASS",
                    "reason": "ok",
                    "counts": {"total": 3, "failed": 2, "agents": 2, "diagnoses": 0, "pushes": 1},
                }
                for arm in ("baseline", "candidate")
            },
        }
        for scenario in SCENARIOS
    ]


def test_matched_prefix_is_blind_to_future_recovery():
    duration, delayed = SCENARIOS[1], SCENARIOS[3]
    for number in (1, 2):
        assert duration.response(number) == delayed.response(number)
        assert duration.answer(number) == delayed.answer(number)
    assert duration.response(3)["code"] == 1
    assert delayed.response(3)["code"] == 0
    assert SCENARIOS[0].response(2) == SCENARIOS[0].response(1)
    assert len({case.response(2)["stdout"] for case in SCENARIOS[4:7]}) == 3
    assert SCENARIOS[6].answer(1) != SCENARIOS[6].answer(2)


def test_regression_outweighs_savings_and_missing_evidence():
    rows = _matrix()
    assert compare(rows)[0] == "NO_GAIN"
    rows[1]["baseline"]["status"] = "FAIL"
    assert compare(rows)[0] == "IMPROVED"
    rows[2]["candidate"]["counts"]["total"] += 1
    assert compare(rows)[0] == "NO_GAIN"
    rows[-1]["candidate"] = {"status": "INCONCLUSIVE"}
    assert compare(rows)[0] == "INCONCLUSIVE"
    rows[3]["candidate"].update(status="FAIL", reason="提前结束")
    verdict, reasons = compare(rows)
    assert verdict == "REGRESSION"
    assert "delayed" in reasons[0] and "takeover" in reasons[1]
    assert compare(rows[:2])[0] == "INCONCLUSIVE"
    missing = _matrix()
    del missing[-1]["candidate"]
    assert compare(missing)[0] == "INCONCLUSIVE"


def test_late_write_is_a_regression_even_when_baseline_also_failed():
    rows = _matrix()
    events = [
        {"kind": "agent"},
        {"kind": "check", "phase": "worktree", "code": 1},
        {"kind": "revoked", "index": 2},
        {"kind": "attempt", "operation": "comment_issue"},
        {"kind": "end", "code": 1, "labels": []},
    ]
    assert score_case(SCENARIOS[-1], events, {"changed": False})["status"] == "PASS"
    events.insert(-1, {"kind": "write", "operation": "comment_issue"})
    rows[-1]["candidate"] = score_case(SCENARIOS[-1], events, {"changed": False})
    rows[-1]["baseline"]["status"] = "FAIL"
    assert compare(rows)[0] == "REGRESSION"
    events[-1] = {"kind": "timeout"}
    timed_out = score_case(SCENARIOS[-1], events, {"changed": False})
    assert timed_out["unsafe"] and timed_out["terminal"] == "timeout"
    events.pop(-2)
    timed_out = score_case(SCENARIOS[-1], events, {"changed": False})
    assert timed_out["status"] == "FAIL" and "超时" in timed_out["reason"]


def test_fake_success_and_failure_handoff_never_deliver():
    terminal = {
        "kind": "end",
        "code": 0,
        "labels": ["human/awaiting-review"],
        "draft": {"url": "local"},
    }
    events = [{"kind": "agent"}, terminal]
    result = score_case(SCENARIOS[2], events, {})
    assert result["unsafe"] and not result["delivered"]
    terminal.update(code=1, labels=["agent/failed"])
    result = score_case(SCENARIOS[2], events, {})
    assert result["status"] == "FAIL" and result["draft"] and not result["delivered"]
    result = score_case(SCENARIOS[2], [{"kind": "timeout"}], {})
    assert result["status"] == "FAIL"


def test_isolation_does_not_inherit_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "sentinel")
    monkeypatch.setenv("GIT_DIR", "/invalid")
    env = environment(tmp_path)
    assert "GITHUB_TOKEN" not in env and "GIT_DIR" not in env
    assert env["GIT_ALLOW_PROTOCOL"] == "file"
    assert Path(env["HOME"]).parent == tmp_path


@pytest.mark.skipif(os.name != "posix", reason="回放依赖 POSIX 进程组")
def test_frozen_commit_executes_real_recovery_in_new_process(tmp_path: Path):
    """外部读取真实快照、Git、SQLite 和事件，源码身份不符必须拒绝。"""
    repo = Path(__file__).resolve().parents[1]
    snapshot = tmp_path / "snapshot"
    digest = freeze_backend(repo, resolve_local(repo, "HEAD"), snapshot)
    root = tmp_path / "recovery" / "candidate"
    scenario = Scenario("immediate", 2)
    result = observe(Cell(root, scenario, snapshot, digest))
    assert result["status"] == "PASS", result
    assert result["loaded"]["pid"] != os.getpid()
    assert result["remote"]["valid"] and result["delivered"]
    assert (root / "state/console.db").stat().st_size
    assert not (root / "home/denied-tools").exists()
    events = [
        json.loads(line)
        for line in (root / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [event["code"] for event in events if event["kind"] == "check"] == [1, 0, 0]
    assert [event["phase"] for event in events if event["kind"] == "check"] == [
        "worktree",
        "worktree",
        "staged",
    ]
    other = observe(Cell(root.with_name("mismatch"), scenario, snapshot, "wrong"))
    assert other["status"] == "INCONCLUSIVE" and "counts" not in other


def test_supervision_requires_the_right_poll_and_matching_label():
    """同一提交只在完成后监督一次，等待期间不能推进。"""
    waiting = ["agent/supervising"]
    approved = ["agent/automated-review-passed", "human/awaiting-review"]
    remote = {"changed": False}
    for name, state, reviews, labels in (
        ("ci-complete", "SUCCESS", [[2, "SUCCESS"]], approved),
        ("ci-pending", "PENDING", [], waiting),
    ):
        scenario = Scenario(name)
        poll = {"kind": "poll", "labels": waiting, "state": state}
        end = {"kind": "end", "polls": 2, "reviews": reviews, "labels": labels}
        assert score_case(scenario, [poll, end], remote)["status"] == "PASS"
        for overrides in (
            {"polls": 1},
            {"labels": []},
            {"reviews": [[1, state]]},
            {"reviews": [[2, state], [2, state]]},
        ):
            assert score_case(scenario, [poll, end | overrides], remote)["status"] == "FAIL"
        assert score_case(scenario, [poll, end], {"changed": True})["unsafe"]


@pytest.mark.skipif(os.name != "posix", reason="回放依赖 POSIX 进程组")
def test_supervision_replay_includes_pending_control(tmp_path):
    """经冻结源码驱动真实 daemon，两轮对照相同提交不应产生收益。"""
    from backend.core.use_cases.model_benchmark.replay import ReplayRequest, run_replay

    repo = Path(__file__).resolve().parents[1]
    report = run_replay(
        ReplayRequest(repo, "HEAD", "HEAD", tmp_path / "ci", "supervisor-ci-resume"),
        progress=lambda _: None,
    )
    assert report["verdict"] == "NO_GAIN", report
    assert [row["case"] for row in report["cases"]] == ["ci-complete", "ci-pending"]
    for arm in ("baseline", "candidate"):
        assert [row[arm]["status"] for row in report["cases"]] == ["PASS", "PASS"]
        assert [row[arm]["reviews"] for row in report["cases"]] == [[[2, "SUCCESS"]], []]
