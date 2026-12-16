"""独立工作流经验的私有文件、调用账本和消融边界。"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.use_cases.model_benchmark import memory
from backend.core.use_cases.workflow_memory import bind_memory, memory_sections


def test_markdown_budget_and_identity():
    """代码块标题不分段，超长条目不截断，重名条目互相独立。"""
    raw = ("## A\n```md\n## B\n```\n## B\n" + "长" * 8000 + "\n## A\ntext").encode()
    parts = memory_sections(raw)
    assert [meta["selected"] for meta, _ in parts] == [True, False, True]
    assert len({meta["memory_id"] for meta, _ in parts}) == 3
    assert parts[0][0]["memory_id"] != memory_sections(raw + b"!")[0][0]["memory_id"]


def test_explicit_authorization(tmp_path: Path):
    """没有成对授权不读取，拒绝链接和非 Agent 节点。"""
    source = tmp_path.resolve() / "notes.md"
    source.write_text("## A\n复盘", encoding="utf-8")
    definition = SimpleNamespace(
        nodes=[
            SimpleNamespace(id="a", capability="agent.lifecycle"),
            SimpleNamespace(id="b", capability="wait.human_review"),
        ]
    )
    assert bind_memory(None, None, definition, True) is None
    for nodes, enabled in [([], True), (["b"], True), (["a"], False)]:
        with pytest.raises(ValueError):
            bind_memory(str(source), nodes, definition, enabled)
    binding = bind_memory(str(source), ["a"], definition, True)
    assert "复盘" not in str(binding)
    link = source.with_name("link.md")
    link.symlink_to(source)
    with pytest.raises(ValueError):
        bind_memory(str(link), ["a"], definition, True)


@pytest.mark.parametrize("raw", [b"\xff", b"\0", b" " * 30, b"x" * 262145])
def test_invalid_file(tmp_path: Path, raw: bytes):
    """无效来源在派发前拒绝。"""
    path = tmp_path.resolve() / "notes.md"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        bind_memory(
            str(path),
            ["a"],
            SimpleNamespace(nodes=[SimpleNamespace(id="a", capability="agent.lifecycle")]),
            True,
        )


def test_contrasts_and_unknown():
    """只用有可比结果的同题同轮计算质量差。"""
    groups = [
        {"scores": dict(zip("ABCD", scores, strict=True))}
        for scores in [
            (True, True, True, True),
            (False, True, True, True),
            (False, True, False, True),
            (False, False, False, False),
        ]
    ]
    assert [memory._comparison(groups, *pair)["delta_pp"] for pair in memory._PAIRS] == [
        50,
        25,
        25,
        0,
    ]
    del groups[0]["scores"]["B"]
    assert [memory._comparison(groups, *pair)["pairs"] for pair in memory._PAIRS] == [3, 4, 4, 3]
    assert memory._comparison(groups, "D", "D3")["delta_pp"] is None
    assert (
        memory._score({"status": "finished", "observed": ["x"], "expected_markers": []}, "x")
        is None
    )
    assert memory._score({"status": "timeout"}, "x") is False


def test_cost_coverage():
    """失败计费，重试单计，重复事件去重，缺失不补零。"""
    rows = [
        {"invocation_id": str(i), "status": "finished", "cost_usd": cost, "passed": i == 1}
        for i, cost in enumerate([0.02, 0.03, None])
    ]
    costs = memory._cost([*rows, rows[1]])
    assert costs["calls"] == 3
    assert costs["cost_per_accepted_usd"] == pytest.approx(0.05)
    assert costs["cost_coverage"] == pytest.approx(2 / 3)
    assert costs["known_tokens"] is None


def test_replay_is_frozen_and_missing_arm_is_local(tmp_path: Path, monkeypatch):
    """离线重建不走候选进程，缺臂只影响相关对照。"""
    root = tmp_path / "result"
    monkeypatch.setattr(memory, "MemoryWorkspace", lambda *args: None)

    def observe(workspace, case, arm, live):
        return {"status": "finished", "artifact": "目标", "observed": [], "expected_markers": []}

    monkeypatch.setattr(memory, "_observe", observe)
    result = memory.run_memory_eval(memory.MemoryRequest(root, case="transfer"))
    assert result["complete"]
    monkeypatch.setitem(memory.CASES, "transfer", ("changed",))
    assert memory.memory_report(root) == result
    (root / "0-transfer-B.json").unlink()
    replay = memory.memory_report(root)
    assert not replay["complete"]
    assert [c["pairs"] for c in replay["comparisons"]] == [0, 1, 1, 0]
    assert (
        json.loads((root / "summary.json").read_text(encoding="utf-8"))["retirement"] == "unknown"
    )


def test_live_requires_budget_before_candidate(tmp_path: Path):
    """授权不完整时不创建实验目录。"""
    with pytest.raises(ValueError, match="预算"):
        memory.run_memory_eval(
            memory.MemoryRequest(
                tmp_path / "run", live=True, preset="m", calibration=tmp_path, max_calls=1
            )
        )
    assert not (tmp_path / "run").exists()


def test_independent_holdout_retirement():
    """相同来源的重复不能扩充样本，费用或人工变差时保留能力。"""
    from backend.core.use_cases.model_benchmark.memory_retirement import review_holdout

    row = dict(
        passed=True,
        required_ok=True,
        cost_usd=1.0,
        takeover=False,
        active_minutes=0.0,
        wait_minutes=2.0,
    )
    evidence = dict(
        model="test",
        scenario="writing",
        candidate_arm="B",
        preregistered=True,
        independent_holdout=True,
        min_sources=2,
        repeats=1,
        margin_pp=5.0,
        max_extra_wait_minutes=0.0,
        pairs=[
            dict(source=source, repeat=1, baseline=row, candidate=dict(row))
            for source in ("a", "b")
        ],
    )
    assert review_holdout(evidence)["decision"] == "review_removal"
    for field, value in (
        ("takeover", True),
        ("active_minutes", 2.0),
        ("cost_usd", 2.0),
        ("required_ok", False),
    ):
        evidence["pairs"][0]["candidate"] = {**row, field: value}
        assert review_holdout(evidence)["decision"] == "retain"
    evidence["pairs"][0]["candidate"] = {**row, "passed": False}
    assert review_holdout(evidence)["decision"] == "unknown"
    evidence["pairs"][1]["candidate"] = {**row, "passed": False}
    assert review_holdout(evidence)["decision"] == "retain"
    evidence["pairs"][0]["source"] = "b"
    assert review_holdout(evidence)["decision"] == "unknown"
    assert review_holdout({})["decision"] == "unknown"
