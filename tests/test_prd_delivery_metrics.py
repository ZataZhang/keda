"""使用隔离账本验证按需求去重的交付统计入口。"""

import json
import sqlite3
import subprocess
import sys

from scripts.diagnostics.prd_delivery_metrics import report


def test_delivery_metrics(tmp_path):
    """重复认领、跨仓同号、独立签字、接管和缺失用量分别计量。"""
    path = tmp_path / "audit.db"
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE workflow_runs(run_id,repository_id,issue_number,workflow_id,state,trigger_inputs_json,created_at DEFAULT '2026');
    CREATE TABLE workflow_node_executions(run_id,node_id,state,outputs_json,created_at DEFAULT '2026',activation_index DEFAULT 1);
    CREATE TABLE agent_invocation_events(run_id,invocation_id,event_type,detail_json,occurred_at DEFAULT '2026');
    """)

    def node(run, name, state="succeeded", **facts):
        db.execute(
            "INSERT INTO workflow_node_executions(run_id,node_id,state,outputs_json) VALUES(?,?,?,?)",
            (run, name, state, json.dumps(facts)),
        )

    def workflow(run, repo, kind, state="succeeded", **inputs):
        db.execute(
            "INSERT INTO workflow_runs(run_id,repository_id,issue_number,workflow_id,state,trigger_inputs_json) VALUES(?,?,7,?,?,?)",
            (run, repo, kind, state, json.dumps(inputs)),
        )

    workflow("loop", "a", "delivery", labels=["loop"])
    workflow("prior", "a", "delivery", "failed", labels=["source/prd"])
    node("prior", "claim", "failed", framework_blocker="activity_lock", delivery_tracking_version=1)
    for repo in ("a", "b"):
        workflow(repo, repo, "delivery", labels=["source/prd"])
        node(repo, "claim", delivery_tracking_version=1)
        workflow(repo + "p", repo, "publication", parent_run_id=repo)
        node(
            repo + "p",
            "final_verify",
            verified_head_sha="new",
            verdict_present=True,
            verdict_marker_found=True,
            verdict_risk="green",
            verdict_input_sha="new" if repo == "a" else "old",
            pr_url="https://example.test/pr",
        )
    workflow("c", "a", "commit-stages", parent_run_id="a")
    node("c", "prd", finding_ids=["A", "B"])
    node("c", "prd", finding_ids=["B"])
    node("c", "prd", resolved_ids=["A", "B"], review_passed=True)
    usage = {
        "input_tokens": 10,
        "output_tokens": 3,
        "cache_read_input_tokens": 7,
        "cache_creation_input_tokens": 1,
    }
    db.execute(
        "INSERT INTO agent_invocation_events VALUES('workflow:c','1','invocation_finished',?,'2026')",
        (json.dumps({"token_usage": usage}),),
    )
    db.commit()
    result = json.loads(
        subprocess.check_output(
            [sys.executable, "-m", "scripts.diagnostics.prd_delivery_metrics", "--db", str(path)]
        )
    )
    assert result["issues"] == 2 and result["other_delivery_runs"] == 1
    assert result["qualified_rate"] == result["autonomous_rate"] == 0.5
    assert result["repeat_rate"] == 1 / 3 and result["resolution_rate"] == 1
    assert result["framework_blocked_rate"] == 0.5
    assert result["framework_reasons"] == {"activity_lock": 1}
    assert result["tokens_per_qualified"] == 21
    node("a", "implement", human_takeover=True)
    db.execute(
        "INSERT INTO agent_invocation_events VALUES('workflow:c','2','invocation_started','{}','2026')"
    )
    assert report(db)["autonomous_rate"] == 0
    assert report(db)["tokens_per_qualified"] is None
    assert report(db, repositories=("b",))["qualified"] == 0
    assert report(db)["observed_takeovers"] == 1
    db.execute("DELETE FROM workflow_node_executions WHERE node_id IN ('claim', 'implement')")
    db.execute("DELETE FROM agent_invocation_events")
    db.commit()
    unknown = json.loads(
        subprocess.check_output(
            [sys.executable, "-m", "scripts.diagnostics.prd_delivery_metrics", "--db", str(path)]
        )
    )
    assert unknown["tracked_issues"] == 0
    assert unknown["observed_takeovers"] is None
    assert unknown["autonomous_rate"] is None
    assert unknown["tokens_per_qualified"] is None
    db.close()
