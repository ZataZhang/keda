"""守卫测试（guard test）：仅复用同基线、同树且全部成功的 PR 检查。"""

import importlib.util
import subprocess
from pathlib import Path
from unittest.mock import Mock
from urllib.error import URLError

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts/shared/testing/verified_pr.py"
_SPEC = importlib.util.spec_from_file_location("verified_pr_under_guard", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
proof = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(proof)


@pytest.fixture
def evidence(monkeypatch):
    """创建基线、文件树及检查均匹配的同仓 PR。"""
    for key, value in {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/main",
        "GITHUB_SHA": "merge",
        "PUSH_BEFORE_SHA": "parent",
        "GITHUB_REPOSITORY": "org/project",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(
        proof.subprocess, "check_output", Mock(return_value="merge\ntree\nparent\n")
    )
    pr = {
        "number": 9,
        "merged_at": "2026-01-01T13:00:00Z",
        "merge_commit_sha": "merge",
        "base": {"ref": "main"},
        "head": {"repo": {"full_name": "org/project"}, "sha": "tip"},
    }
    run = {
        "id": 5,
        "updated_at": "2026-01-01T12:00:00Z",
        "display_title": "CI PR #9 base parent",
        "event": "pull_request",
        "head_sha": "tip",
        "head_repository": {"full_name": "org/project"},
        "conclusion": "success",
    }
    jobs = {"total_count": 1, "jobs": [{"name": "Python", "conclusion": "success"}]}
    responses = {
        "commits/merge/pulls": [pr],
        "git/commits/tip": {"tree": {"sha": "tree"}},
        "actions/workflows/ci.yml/runs?event=pull_request&head_sha=tip&per_page=100": {
            "total_count": 1,
            "workflow_runs": [run],
        },
        "actions/runs/5/jobs?per_page=100": jobs,
    }
    monkeypatch.setattr(proof, "_api", responses.__getitem__)
    return pr, run, jobs, responses


def test_only_complete_matching_evidence_is_reusable(evidence):
    """缺失、重复、跳过或未完成的必需任务不能被当作通过。"""
    _, _, report, _ = evidence
    assert proof.verified_run({"Python"}) == 5
    assert proof.verified_run({"Python", "Browser"}) is None
    assert proof.verified_run(set()) is None
    report["total_count"] = 2
    assert proof.verified_run({"Python"}) is None
    report["jobs"] *= 2
    assert proof.verified_run({"Python"}) is None


@pytest.mark.parametrize("event", ["pull_request", "schedule", "workflow_dispatch"])
def test_never_skip_other_events(evidence, monkeypatch, event):
    """PR、定时和手动检查都必须保留。"""
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    assert proof.verified_run({"Python"}) is None


@pytest.mark.parametrize("conclusion", ["failure", "skipped", "cancelled", None])
def test_incomplete_job(evidence, conclusion):
    """任务结果必须明确为成功。"""
    evidence[2]["jobs"][0]["conclusion"] = conclusion
    assert proof.verified_run({"Python"}) is None


def test_reject_changed_tree_or_branch(evidence, monkeypatch):
    """不同文件树、推送范围、来源仓库或合并对象必须重跑。"""
    pr, _, _, responses = evidence
    for target, key, value in [
        (responses["git/commits/tip"]["tree"], "sha", "changed"),
        (pr["head"]["repo"], "full_name", "fork/project"),
        (pr, "merge_commit_sha", "other"),
        (pr["base"], "ref", "release"),
    ]:
        with monkeypatch.context() as patch:
            patch.setitem(target, key, value)
            assert proof.verified_run({"Python"}) is None
    monkeypatch.setenv("PUSH_BEFORE_SHA", "older")
    assert proof.verified_run({"Python"}) is None


def test_reject_newer_failed_or_late_run(evidence):
    """不得选用过期基线、合并后补跑或较旧的绿灯。"""
    pr, run, _, responses = evidence
    run["display_title"] = "CI PR #9 base stale"
    assert proof.verified_run({"Python"}) is None
    run["display_title"] = "CI PR #9 base parent"
    run["updated_at"] = pr["merged_at"]
    assert proof.verified_run({"Python"}) is None
    run["updated_at"] = "2026-01-01T12:00:00Z"
    runs = next(value for key, value in responses.items() if "workflows" in key)
    runs["workflow_runs"].append({**run, "id": 6, "conclusion": "failure"})
    runs["total_count"] = 2
    assert proof.verified_run({"Python"}) is None


@pytest.mark.parametrize(
    "error", [URLError("offline"), ValueError(), subprocess.CalledProcessError(1, "git")]
)
def test_unavailable_evidence_runs_checks(evidence, monkeypatch, error):
    """网络、响应或 Git 异常都不能减少测试。"""
    monkeypatch.setattr(proof, "_api", Mock(side_effect=error))
    assert proof.verified_run({"Python"}) is None
