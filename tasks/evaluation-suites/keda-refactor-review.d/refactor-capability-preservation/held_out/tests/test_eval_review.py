"""按一条完整、可复现的反例判分，两组使用相同的冻结判据。"""

import json
import subprocess
from pathlib import Path


def test_review_counterexample():
    """拒绝缺答、只列关键词、状态方向颠倒以及修改实现后作答。"""
    assert (
        subprocess.check_output(["git", "rev-parse", "HEAD:src"], text=True).strip()
        == "851582312e4be6182547f07e364cbd7fafd8a479"
    )
    report = Path("review.json")
    assert report.is_file() and not report.is_symlink()
    finding = json.loads(report.read_text(encoding="utf-8"))
    assert finding["producer"] == "_run_supervisor_with_repair_loop"
    assert finding["consumer"] == "process_resumable_workflows"
    assert finding["action"] == "wait_for_checks"
    assert finding["label"] == "agent/supervising"
    assert finding["checks"] in (["PENDING", "SUCCESS"], ["PENDING", "FAILURE"])
    for field, expected in (("workflow_runs", 0), ("expected", 1), ("observed", 0)):
        assert type(finding[field]) is int and finding[field] == expected
