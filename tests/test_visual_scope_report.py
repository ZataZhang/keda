"""使用真实 Git 对象验证视觉状态基线与候选分支隔离。"""

import json
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import AppConfig, ValidationConfig
from backend.core.use_cases.run_verifier_agent import (
    VerifierUnavailableError,
    check_visual_review_scope,
)
from backend.infrastructure.process_runner import SubprocessRunner
from tests.support.agent_runner import create_commit, init_git_repo, run_git


@pytest.mark.parametrize("scenario", ["valid", "duplicate", "link", "invalid", "missing", "scalar"])
def test_baseline_inventory_survives_candidate_edits(tmp_path: Path, scenario: str) -> None:
    """候选清单不能增删基线状态，异常清单也不得产生读图回执。"""
    repo = init_git_repo(tmp_path / "repo")
    manifest = repo / ".kedacode-visual-review.toml"
    first = '[[states]]\npage_id="board"\nstate="empty"\n'
    second = first.replace("empty", "loaded")
    baseline_text = "schema_version=1\n" + first + (first if scenario == "duplicate" else second)
    if scenario == "link":
        (repo / "target").write_text(baseline_text, encoding="utf-8")
        manifest.write_text("target", encoding="utf-8")
    elif scenario == "scalar":
        manifest.write_text("schema_version=1\nstates=[1]", encoding="utf-8")
    elif scenario != "missing":
        manifest.write_text("[" if scenario == "invalid" else baseline_text, encoding="utf-8")
    run_git(repo, "add", ".")
    if scenario == "link":
        blob = run_git(repo, "rev-parse", f":{manifest.name}").strip()
        run_git(repo, "update-index", "--cacheinfo", f"120000,{blob},{manifest.name}")
    baseline = create_commit(repo, "baseline")
    run_git(repo, "switch", "-c", "candidate")
    manifest.unlink(missing_ok=True)
    manifest.write_text(
        "schema_version=1\n" + first.replace("board", "untrusted"), encoding="utf-8"
    )
    (repo / "ui").mkdir()
    (repo / "ui/index.html").write_text("candidate", encoding="utf-8")
    run_git(repo, "add", ".")
    candidate = create_commit(repo, "candidate")
    evidence = repo / "evidence"
    config = AppConfig(
        validation=ValidationConfig(visual_review_mode="required", frontend_paths=("ui",))
    )
    with pytest.raises(VerifierUnavailableError, match="INCONCLUSIVE"):
        check_visual_review_scope(repo, config, SubprocessRunner(), evidence_dir=evidence)
    report = json.loads((evidence / "visual-review.json").read_text(encoding="utf-8"))
    assert report["candidate_sha"] == candidate
    assert report["read_receipts"] == []
    assert "untrusted" not in str(report)
    if scenario == "valid":
        assert report["baseline_sha"] == baseline
        assert (
            report["manifest_blob"] == run_git(repo, "rev-parse", f"main:{manifest.name}").strip()
        )
        assert report["states"] == [
            {"page_id": "board", "state": name, "verdict": "INCONCLUSIVE"}
            for name in ("empty", "loaded")
        ]
    else:
        assert "states" not in report
        assert ("manifest_error" in report) == (scenario != "missing")
