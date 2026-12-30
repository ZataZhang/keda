"""使用真实 Git 对象验证视觉状态基线与候选分支隔离。"""

import json
from hashlib import sha256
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


@pytest.mark.parametrize(
    "scenario",
    ["valid", "missing", "link", "escape", "pattern", "empty", "short", "unsupported", "oversize"],
)
def test_reference_is_bound_to_baseline_blob(
    tmp_path: Path, scenario: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """只接受基线设计目录里的普通文件，候选替换不改变参考对象。"""
    from backend.core.use_cases.visual_scope_report import VisualScopeReport

    repo = init_git_repo(tmp_path / "repo")
    image = repo / "design/board.png"
    image.parent.mkdir()
    original = b"\x89PNG\r\n\x00\xffbaseline"
    image.write_bytes(b"" if scenario == "empty" else original)
    reference = {
        "escape": "design/../board.png",
        "pattern": "design/*.png",
        "missing": "design/missing.png",
    }.get(scenario, "design/board.png")
    (repo / ".kedacode-visual-review.toml").write_text(
        'schema_version=1\n[[states]]\npage_id="board"\nstate="empty"\n'
        f'reference="{reference}"\n',
        encoding="utf-8",
    )
    run_git(repo, "add", ".")
    blob = run_git(repo, "rev-parse", ":design/board.png").strip()
    if scenario == "link":
        run_git(repo, "update-index", "--cacheinfo", f"120000,{blob},design/board.png")
    baseline = create_commit(repo, "baseline")
    image.write_bytes(b"replacement")
    run_git(repo, "add", ".")
    candidate = create_commit(repo, "candidate")
    if scenario == "valid":
        run_git(repo, "replace", blob, run_git(repo, "rev-parse", ":design/board.png").strip())
    evidence = repo / "evidence"
    runner = SubprocessRunner()
    if scenario == "short":
        monkeypatch.setattr(runner, "read_git_blob", lambda *_: original[:-1])
    if scenario == "unsupported":
        monkeypatch.delattr(SubprocessRunner, "read_git_blob")
    if scenario == "oversize":
        monkeypatch.setattr("backend.core.use_cases.visual_scope_report._MAX_REFERENCE_BYTES", 1)
    VisualScopeReport(baseline, candidate, "required", "frontend").write(evidence, repo, runner)
    report = json.loads((evidence / "visual-review.json").read_text(encoding="utf-8"))
    assert report["read_receipts"] == []
    assert report["verdict"] == "INCONCLUSIVE"
    if scenario == "valid":
        assert report["states"][0]["reference_blob"] == blob
        assert report["states"][0]["reference_digest"] == sha256(original).hexdigest()
    else:
        assert "manifest_error" in report
        assert "states" not in report


@pytest.mark.parametrize("scenario", ["replace", "ignored_submodule"])
def test_visual_scope_uses_original_candidate_tree(tmp_path: Path, scenario: str) -> None:
    """本地对象替换和子模块忽略设置都不能隐藏已提交的前端差异。"""
    repo = init_git_repo(tmp_path / "repo")
    baseline = create_commit(repo, "baseline")
    run_git(repo, "switch", "-c", "candidate")
    if scenario == "ignored_submodule":
        run_git(repo, "config", "diff.ignoreSubmodules", "all")
        run_git(repo, "update-index", "--add", "--cacheinfo", f"160000,{baseline},ui")
    else:
        (repo / "ui").mkdir()
        (repo / "ui/index.html").write_text("candidate", encoding="utf-8")
        run_git(repo, "add", ".")
    candidate = create_commit(repo, "candidate")
    if scenario == "replace":
        run_git(repo, "replace", f"{candidate}^{{tree}}", f"{baseline}^{{tree}}")
    config = AppConfig(
        validation=ValidationConfig(visual_review_mode="required", frontend_paths=("ui",))
    )
    with pytest.raises(VerifierUnavailableError, match="INCONCLUSIVE"):
        check_visual_review_scope(repo, config, SubprocessRunner(), evidence_dir=repo / "evidence")


def test_review_batch_uses_originals_and_complete_baseline(tmp_path: Path) -> None:
    """按页面区分同名状态，漏采不能缩小范围，候选树不能替换参考图。"""
    from dataclasses import replace

    from backend.core.use_cases.visual_scope_report import VisualCaptureSet, VisualScopeReport

    repo = init_git_repo(tmp_path / "repo")
    manifest = repo / ".kedacode-visual-review.toml"
    manifest.write_text(
        'schema_version=1\n[[states]]\npage_id="board"\nstate="empty"\n'
        'reference="design/board.png"\n[[states]]\npage_id="dialog"\nstate="empty"\n',
        encoding="utf-8",
    )
    image = repo / "design/board.png"
    image.parent.mkdir()
    image.write_bytes(b"original")
    run_git(repo, "add", ".")
    baseline = create_commit(repo, "baseline")
    manifest.unlink()
    image.write_bytes(b"candidate")
    run_git(repo, "add", "-A")
    candidate = create_commit(repo, "candidate")
    scope = VisualScopeReport(baseline, candidate, "required", "frontend")
    runner = SubprocessRunner()
    captures = VisualCaptureSet(candidate, "a" * 64, {("board", "empty"): b"board"})
    partial = scope.build_batch(repo, runner, captures)
    assert not partial.is_complete()
    assert len(partial.expected) == 2
    assert partial.captures[1].actual is None
    captures.screenshots["dialog", "empty"] = b"dialog"
    batch = scope.build_batch(repo, runner, captures)
    assert batch.is_complete()
    assert batch.captures[0].reference == b"original"
    assert batch.captures[1].reference is None
    changed = scope.build_batch(repo, runner, replace(captures, context_digest="b" * 64))
    assert changed.expected.isdisjoint(batch.expected)
    with pytest.raises(ValueError, match="版本"):
        scope.build_batch(repo, runner, replace(captures, candidate_sha=baseline))
    captures.screenshots["other", "empty"] = b"extra"
    with pytest.raises(ValueError, match="基线外"):
        scope.build_batch(repo, runner, captures)
