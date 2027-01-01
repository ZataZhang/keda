"""真实 kc 进程连接隔离协议端和真实 bare Git 引用。"""

import json
import os
import signal
import sqlite3
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest

from tests.support.coordinated_merge_authority import IsolatedAuthority
from tests.support.coordinated_merge_scenario import KC, CoordinatedScenario
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.config.coordinated_merge_settings import (
    CoordinatedMergeAuthoritySettings,
)
from backend.infrastructure.coordinated_merge_authority import HttpCoordinatedMergeAuthority


@pytest.fixture
def scenario(tmp_path):
    instance = CoordinatedScenario(tmp_path)
    try:
        yield instance
    finally:
        instance.close()


def _success(completed):
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    return json.loads(completed.stdout)


def test_real_cli_approves_and_executes_ordered_isolated_git(scenario) -> None:
    before = scenario.refs()
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    assert scenario.refs() == before
    assert draft["execution_ready"] is False
    approved = _success(
        scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"])
    )
    assert approved["state"] == "approved" and scenario.refs() == before
    finished = _success(scenario.invoke("execute", "--id", draft["draft_id"]))
    assert finished["state"] == "completed"
    assert [step["state"] for step in finished["steps"]] == ["merged", "merged", "merged"]
    assert [call["index"] for call in scenario.calls("merge")] == [0, 1, 2]
    after = scenario.refs()
    assert all(after[name] != before[name] for name in before)
    assert (
        _success(scenario.invoke("status", "--id", draft["draft_id"], "--remote"))["state"]
        == "completed"
    )


def test_real_cli_preview_reports_authority_checks_without_approval(scenario) -> None:
    """只读计划区分端点资格、成员拒绝与兼容性，且不能当作批准。"""
    before = scenario.refs()
    initial_host_state = (scenario.root / "state.json").read_text(encoding="utf-8")
    ready = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    assert ready["authority_preflight"]["state"] == "verified"
    assert ready["approval_ready"] is True and ready["execution_ready"] is False
    assert ready["authority_preflight"]["compatibility"] == "verified"
    assert all(member["state"] == "verified" for member in ready["authority_preflight"]["members"])
    assert not scenario.calls("approve") and not scenario.calls("acquire")
    assert not scenario.calls("merge") and scenario.refs() == before
    assert (scenario.root / "state.json").read_text(encoding="utf-8") == initial_host_state
    requests = [
        json.loads(line)
        for line in (scenario.root / "gh-requests.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert all(
        request[:2] != ["pr", "edit"]
        and ("-X" not in request or request[request.index("-X") + 1] == "GET")
        for request in requests
    )
    scenario.state["policy_version"] = "fixture-v2"
    scenario.write_state()
    changed_policy = scenario.invoke(
        "approve", "--id", ready["draft_id"], "--digest", ready["digest"]
    )
    assert changed_policy.returncode != 0 and "policy changed" in changed_policy.stderr
    assert not scenario.calls("approve") and scenario.refs() == before
    scenario.state["policy_version"] = "fixture-v1"
    scenario.write_state()

    scenario.state["beta"]["review"] = False
    scenario.write_state()
    denied = _success(scenario.invoke("plan", "--file", str(scenario.plan)))
    assert denied["authority_preflight"]["state"] == "unmet"
    assert denied["authority_preflight"]["members"][1]["checks"]["review_and_protection"] == "unmet"
    assert denied["approval_ready"] is False and scenario.refs() == before
    refreshed = _success(scenario.invoke("status", "--id", ready["draft_id"], "--refresh"))
    assert refreshed["comparison"]["authority_preflight_changed"] is True
    assert refreshed["current_preview"]["authority_preflight"]["state"] == "unmet"
    human = subprocess.run(
        [str(KC), "pr", "coordinate", "plan", "--file", str(scenario.plan)],
        cwd=scenario.root,
        env=scenario.environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert human.returncode == 0 and "review_and_protection: unmet" in human.stdout

    scenario.state["beta"]["review"] = True
    scenario.state["compatible"] = False
    scenario.write_state()
    incompatible = _success(scenario.invoke("plan", "--file", str(scenario.plan)))
    assert incompatible["authority_preflight"]["compatibility"] == "unmet"
    assert incompatible["approval_ready"] is False and scenario.refs() == before
    scenario.state["compatible"] = True
    scenario.state["beta"]["review"] = None
    scenario.write_state()
    unknown = _success(scenario.invoke("plan", "--file", str(scenario.plan)))
    assert unknown["authority_preflight"]["state"] == "unknown"
    assert (
        unknown["authority_preflight"]["members"][1]["checks"]["review_and_protection"] == "unknown"
    )
    assert unknown["approval_ready"] is False and scenario.refs() == before
    scenario.environment.pop("FIXTURE_COORD_TOKEN")
    unavailable = _success(scenario.invoke("plan", "--file", str(scenario.plan)))
    assert unavailable["authority_preflight"]["state"] == "unknown"
    assert unavailable["approval_ready"] is False and scenario.refs() == before
    assert not scenario.calls("approve") and not scenario.calls("acquire")
    assert not scenario.calls("merge")
    print("rv-1 preflight: verified, member rejection and incompatible plan; zero remote writes")


def test_real_cli_local_stack_source_and_approval_drift(scenario) -> None:
    """实际 CLI 只读核实本仓 Stack，目标漂移时旧批准不得写入。"""
    bare = scenario.root / "beta.git"
    old_base = scenario.git(bare, "rev-parse", "refs/heads/main")
    old_head = scenario.git(bare, "rev-parse", "refs/heads/topic")
    upstream = scenario._commit(bare, "local upstream\n", old_base)
    candidate = scenario._commit(bare, "local downstream\n", upstream)
    scenario.git(bare, "update-ref", "refs/heads/main", upstream, old_base)
    scenario.git(bare, "update-ref", "refs/heads/topic", candidate, old_head)
    scenario.state["beta"].update(
        issue_body='<!-- kc:depends-on #4 mode="stack" -->',
        local_stack=True,
        local_stack_merge=upstream,
        local_stack_target="main",
    )
    scenario.write_state()
    before = scenario.refs()
    preview = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    beta = preview["members"][1]
    assert beta["local_stack_source"] == "verified" and beta["source_fingerprint"]
    assert preview["approval_ready"] is True and scenario.refs() == before
    assert not scenario.calls("approve") and not scenario.calls("merge")
    _success(scenario.invoke("approve", "--id", preview["draft_id"], "--digest", preview["digest"]))
    scenario.state["beta"]["local_stack_target"] = "other"
    scenario.write_state()
    moved = _success(scenario.invoke("plan", "--file", str(scenario.plan)))
    assert moved["members"][1]["local_stack_source"] == "unmet"
    refused = scenario.invoke("execute", "--id", preview["draft_id"])
    assert refused.returncode != 0 and "source_fingerprint" in refused.stderr
    assert (
        scenario.refs() == before and not scenario.calls("acquire") and not scenario.calls("merge")
    )
    scenario.state["beta"]["local_stack_target"] = None
    scenario.write_state()
    unknown = _success(scenario.invoke("plan", "--file", str(scenario.plan)))
    assert unknown["members"][1]["local_stack_source"] == "unknown"
    print(
        "rv-1 local stack: verified ancestry, drift rejected old approval, missing target unknown"
    )


def test_real_cli_revoked_permission_and_changed_head_prevent_first_merge(scenario) -> None:
    before = scenario.refs()
    alpha = scenario.root / "alpha.git"
    alpha_head = scenario.git(alpha, "rev-parse", "refs/heads/topic")
    scenario.git(alpha, "update-ref", "refs/heads/main", alpha_head, before["alpha"])
    with pytest.raises(AssertionError):
        assert scenario.refs() == before
    print(
        f"rv-1 negative-control: alpha target {before['alpha']} -> {alpha_head} rejected by oracle"
    )
    scenario.git(alpha, "update-ref", "refs/heads/main", before["alpha"], alpha_head)
    assert scenario.refs() == before
    scenario.state["beta"]["push"] = False
    scenario.write_state()
    denied = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    assert "GitHub repository write role is absent or unknown" in denied["members"][1]["blockers"]
    rejected = scenario.invoke("approve", "--id", denied["draft_id"], "--digest", denied["digest"])
    assert rejected.returncode != 0 and not scenario.calls("approve")
    assert "beta" in rejected.stderr and "write role" in rejected.stderr
    assert scenario.refs() == before

    scenario.state["beta"]["push"] = True
    scenario.write_state()
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    bare = scenario.root / "gamma.git"
    old_head = scenario.git(bare, "rev-parse", "refs/heads/topic")
    new_head = scenario._commit(bare, "changed head\n", old_head)
    scenario.git(bare, "update-ref", "refs/heads/topic", new_head, old_head)
    scenario.state["beta"]["push"] = False
    scenario.write_state()
    rejected = scenario.invoke("execute", "--id", draft["draft_id"])
    assert rejected.returncode != 0
    assert "beta" in rejected.stderr and "write role" in rejected.stderr
    assert (
        scenario.refs() == before and not scenario.calls("merge") and not scenario.calls("acquire")
    )

    scenario.state["beta"]["push"] = True
    scenario.write_state()
    drifted = scenario.invoke("execute", "--id", draft["draft_id"])
    assert drifted.returncode != 0
    assert "gamma" in drifted.stderr and "head" in drifted.stderr
    assert (
        scenario.refs() == before and not scenario.calls("merge") and not scenario.calls("acquire")
    )

    scenario.git(bare, "update-ref", "refs/heads/topic", old_head, new_head)
    completed = _success(scenario.invoke("execute", "--id", draft["draft_id"]))
    assert completed["state"] == "completed"
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1, 2]
    final_refs = scenario.refs()
    fresh_status = _success(
        scenario.invoke_recovery("status", "--id", draft["draft_id"], "--remote")
    )
    assert fresh_status["state"] == "completed" and scenario.refs() == final_refs
    assert _success(scenario.invoke_recovery("reconcile", "--id", draft["draft_id"]))["state"] == (
        "completed"
    )
    print(f"rv-1 approved digest: {draft['digest']}; before={before}; after={scenario.refs()}")
    print(
        "rv-1: injected target movement made the ref assertion fail; restore, revoked role and changed head stopped all merges; repaired plan merged in order"
    )


def test_real_cli_recovers_failure_then_a_lost_response(scenario) -> None:
    before = scenario.refs()
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    scenario.state["beta"]["fail_merge"] = True
    scenario.write_state()
    stopped_call = scenario.invoke("execute", "--id", draft["draft_id"])
    assert stopped_call.returncode != 0
    stopped = json.loads(stopped_call.stdout)
    assert [step["state"] for step in stopped["steps"]] == ["merged", "failed", "pending"]
    first = scenario.refs()
    assert first["alpha"] != before["alpha"] and first["beta"] == before["beta"]
    assert first["gamma"] == before["gamma"]
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1]
    gamma = scenario.root / "gamma.git"
    gamma_head = scenario.git(gamma, "rev-parse", "refs/heads/topic")
    scenario.git(gamma, "update-ref", "refs/heads/main", gamma_head, first["gamma"])
    with pytest.raises(AssertionError):
        assert scenario.refs()["gamma"] == first["gamma"]
    print(
        f"rv-2 negative-control: gamma target {first['gamma']} -> {gamma_head} rejected by oracle"
    )
    scenario.git(gamma, "update-ref", "refs/heads/main", first["gamma"], gamma_head)

    scenario.state["beta"]["fail_merge"] = False
    scenario.state["beta"]["drop_response"] = True
    scenario.state["hold_dropped_response"] = True
    scenario.write_state()
    resuming = subprocess.Popen(
        [str(KC), "pr", "coordinate", "resume", "--id", draft["draft_id"], "--json"],
        cwd=scenario.root,
        env=scenario.environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert scenario.server.drop_started.wait(
            timeout=15
        ), "merge did not reach the lost response"
        assert resuming.poll() is None
        assert scenario.refs()["beta"] != first["beta"]
        resuming.kill()
        resuming.communicate(timeout=10)
        assert resuming.returncode != 0
    finally:
        if resuming.poll() is None:
            resuming.kill()
            resuming.communicate(timeout=10)
        scenario.server.drop_release.set()
    after_lost = scenario.refs()
    assert after_lost["alpha"] == first["alpha"] and after_lost["beta"] != first["beta"]
    assert after_lost["gamma"] == first["gamma"]
    assert not (scenario.root / "recovery-history.db").exists()
    status = _success(scenario.invoke_recovery("status", "--id", draft["draft_id"], "--remote"))
    assert [step["state"] for step in status["steps"]] == ["merged", "unknown", "pending"]
    scenario.state["beta"]["drop_response"] = False
    scenario.state["hold_dropped_response"] = False
    scenario.write_state()
    reconciled = _success(scenario.invoke_recovery("reconcile", "--id", draft["draft_id"]))
    assert [step["state"] for step in reconciled["steps"]] == ["merged", "merged", "pending"]
    assert scenario.refs()["gamma"] == before["gamma"]
    finished = _success(scenario.invoke_recovery("resume", "--id", draft["draft_id"]))
    assert finished["state"] == "completed"
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1, 1, 2]
    assert scenario.refs()["alpha"] == first["alpha"]
    assert scenario.refs()["beta"] == after_lost["beta"]
    print(
        f"rv-2 approved digest: {draft['digest']}; before={before}; after failure={first}; "
        f"after lost response={after_lost}; after resume={scenario.refs()}"
    )
    print(
        "rv-2: injected premature third ref failed the oracle; second-step failure stopped, "
        "the client was killed after the Git write before its lost response, then a fresh home "
        "reconciled without a local ledger; merge requests [0, 1, 1, 2]"
    )


def test_real_cli_rejects_regressed_reconciliation_before_new_write(scenario, monkeypatch) -> None:
    """服务回包丢失操作编号时真实 CLI 停止，随后仍能按事实对账。"""
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    scenario.state["beta"]["drop_response"] = True
    scenario.write_state()
    assert scenario.invoke("execute", "--id", draft["draft_id"]).returncode != 0
    after_lost = scenario.refs()
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1]
    scenario.state["beta"]["drop_response"] = False
    scenario.write_state()

    original_handle = IsolatedAuthority.handle

    def regress_reply(self, operation, payload):
        response = original_handle(self, operation, payload)
        if operation == "reconcile":
            response = deepcopy(response)
            response["steps"][1]["state"] = "pending"
            response["steps"][1].pop("attempt_id", None)
        return response

    with monkeypatch.context() as fault:
        fault.setattr(IsolatedAuthority, "handle", regress_reply)
        rejected = scenario.invoke_recovery("resume", "--id", draft["draft_id"])
    assert rejected.returncode != 0 and "Unresolved operation" in rejected.stderr
    assert scenario.refs() == after_lost
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1]

    finished = _success(scenario.invoke_recovery("resume", "--id", draft["draft_id"]))
    assert finished["state"] == "completed"
    assert scenario.refs()["alpha"] == after_lost["alpha"]
    assert scenario.refs()["beta"] == after_lost["beta"]
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1, 2]
    print(
        "rv-2 identity: rejected a regressed reconcile reply; actual receipt resumed without replay"
    )


def test_real_daemon_competitor_and_cancellation_preserve_other_work(scenario) -> None:
    before = scenario.refs()
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    scenario.state["beta"]["fail_merge"] = True
    scenario.write_state()
    first = scenario.invoke("execute", "--id", draft["draft_id"])
    assert first.returncode != 0
    first_refs = scenario.refs()
    assert first_refs["alpha"] != before["alpha"] and first_refs["beta"] == before["beta"]
    beta = scenario.root / "beta.git"
    beta_head = scenario.git(beta, "rev-parse", "refs/heads/topic")
    scenario.git(beta, "update-ref", "refs/heads/main", beta_head, first_refs["beta"])
    with pytest.raises(AssertionError):
        assert scenario.refs()["beta"] == first_refs["beta"]
    print(
        f"rv-3 negative-control: beta target {first_refs['beta']} -> {beta_head} rejected by oracle"
    )
    scenario.git(beta, "update-ref", "refs/heads/main", first_refs["beta"], beta_head)

    competing_plan = scenario.root / "competing.json"
    competing_plan.write_text(
        json.dumps(
            {
                "members": [
                    {"repo_id": name, "issue": 1, "pr": 2, "base": "main"}
                    for name in ("beta", "gamma")
                ],
                "compatibility": "Fixture versions are compatible.",
            }
        ),
        encoding="utf-8",
    )
    competing = _success(scenario.invoke("plan", "--file", str(competing_plan), "--save"))
    _success(
        scenario.invoke("approve", "--id", competing["draft_id"], "--digest", competing["digest"])
    )
    scenario.prepare_unrelated_worktree()
    scenario.state["beta"].update(
        unrelated_issue=True,
        extra_pr_body="<!-- kc:realistic-validation version=1 total=1 -->\n- [ ] rv-1: fixture\n<!-- kc:realistic-validation-end -->",
    )
    scenario.write_state()
    daemon_log = (scenario.root / "daemon.log").open("w", encoding="utf-8")
    daemon = subprocess.Popen(
        [str(KC), "daemon", "--repo-id", "beta", "--interval", "1"],
        cwd=scenario.root,
        env=scenario.environment,
        stdout=daemon_log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    competitor = subprocess.Popen(
        [str(KC), "pr", "coordinate", "execute", "--id", competing["draft_id"], "--json"],
        cwd=scenario.root,
        env=scenario.environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        competitor.communicate(timeout=30)
        assert competitor.returncode != 0
        assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1]
        assert any(entry.get("rejected") for entry in scenario.calls("acquire"))
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            calls = scenario.calls("ordinary_acquire")
            state = json.loads((scenario.root / "state.json").read_text(encoding="utf-8"))
            if (
                any(call.get("pr") == 2 and call.get("state") == "reserved" for call in calls)
                and any(call.get("pr") == 4 and call.get("state") == "acquired" for call in calls)
                and "[x] rv-1" in state["beta"].get("extra_pr_body", "")
                and isinstance(state["beta"].get("ordinary_merge"), dict)
                and state["beta"].get("unrelated_review_removed") is True
            ):
                break
            assert daemon.poll() is None
            time.sleep(0.2)
        else:
            raise AssertionError(
                "daemon did not inspect both members and merge the unrelated PR: "
                f"leases={scenario.calls('ordinary_acquire')}; "
                f"state={json.loads((scenario.root / 'state.json').read_text(encoding='utf-8'))['beta']}; "
                f"daemon={(scenario.root / 'daemon.log').read_text(encoding='utf-8')}"
            )
        before_cancel_calls = len(scenario.calls("ordinary_acquire"))
        competing_cancelled = _success(
            scenario.invoke("cancel", "--id", competing["draft_id"], "--remote")
        )
        assert competing_cancelled["state"] == "cancelled"
        after_cancel_calls = len(scenario.calls("ordinary_acquire"))
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            later = scenario.calls("ordinary_acquire")[after_cancel_calls:]
            if any(call.get("pr") == 2 and call.get("state") == "reserved" for call in later):
                break
            assert daemon.poll() is None
            time.sleep(0.2)
        else:
            raise AssertionError("daemon did not observe the surviving reservation")
        during_cancel = scenario.calls("ordinary_acquire")[before_cancel_calls:]
        assert not any(
            call.get("pr") == 2 and call.get("state") == "acquired" for call in during_cancel
        )
        completed_refs = scenario.refs()
        ordinary_merge = state["beta"]["ordinary_merge"]
        assert completed_refs["alpha"] == first_refs["alpha"]
        assert completed_refs["gamma"] == first_refs["gamma"]
        assert completed_refs["beta"] == ordinary_merge["merge"]
        assert ordinary_merge["pr"] == 4
        assert ordinary_merge["head"] == scenario.git(
            scenario.root / "beta.git", "rev-parse", "refs/heads/kc/example/beta/issue-3"
        )
        cancelled = _success(scenario.invoke("cancel", "--id", draft["draft_id"], "--remote"))
        assert [step["state"] for step in cancelled["steps"]] == [
            "merged",
            "cancelled",
            "cancelled",
        ]
        assert scenario.refs() == completed_refs
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if any(
                call.get("pr") == 2 and call.get("state") == "acquired"
                for call in scenario.calls("ordinary_acquire")
            ):
                break
            assert daemon.poll() is None
            time.sleep(0.2)
        else:
            raise AssertionError("daemon did not regain the member after cancellation")
        assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1]
        assert scenario.refs()["alpha"] == first_refs["alpha"]
        fresh_status = _success(
            scenario.invoke_recovery("status", "--id", draft["draft_id"], "--remote")
        )
        assert fresh_status["state"] == "cancelled" and scenario.refs() == completed_refs
        assert (
            _success(scenario.invoke_recovery("reconcile", "--id", draft["draft_id"]))["state"]
            == "cancelled"
        )
        observed_leases = [
            (call.get("pr"), call.get("state")) for call in scenario.calls("ordinary_acquire")
        ]
        print(
            f"rv-3 approved digest: {draft['digest']}; before={before}; after cancel={scenario.refs()}; "
            f"ordinary leases={observed_leases}; "
            f"merge requests={[entry['index'] for entry in scenario.calls('merge')]}"
        )
        print(
            "rv-3: injected competing ref failed the oracle; overlapping cancellation kept the "
            "daemon reserved; unrelated PR merged through the ordinary queue; cancelling the owner "
            "preserved alpha and released beta"
        )
    finally:
        if competitor.poll() is None:
            competitor.terminate()
            competitor.wait(timeout=10)
        if daemon.poll() is None:
            if os.name == "nt":
                daemon.terminate()
            else:
                daemon.send_signal(signal.SIGINT)
        daemon.wait(timeout=15)
        daemon_log.close()


@pytest.mark.parametrize("interruption", ["acquire", "intent", "first-reconcile"])
def test_expired_owner_is_fenced_before_another_process_resumes(
    scenario, monkeypatch, interruption: str
) -> None:
    before = scenario.refs()
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    approved = _success(
        scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"])
    )
    scenario.state.update(drop_control_response=interruption, lease_seconds=30)
    scenario.write_state()
    interrupted = scenario.invoke("execute", "--id", draft["draft_id"])
    assert interrupted.returncode != 0
    with sqlite3.connect(scenario.root / "authority.db") as connection:
        store = json.loads(connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0])
    old_owner = store["plans"][draft["draft_id"]]["owner"]
    assert old_owner is not None
    stopped_refs = scenario.refs()
    assert stopped_refs["beta"] == before["beta"] and stopped_refs["gamma"] == before["gamma"]
    assert (stopped_refs["alpha"] != before["alpha"]) == (interruption == "first-reconcile")

    scenario.state["drop_control_response"] = ""
    scenario.write_state()
    monkeypatch.setenv("FIXTURE_COORD_TOKEN", "fixture-token")
    authority = HttpCoordinatedMergeAuthority(
        CoordinatedMergeAuthoritySettings(
            url=f"http://127.0.0.1:{scenario.server.server_port}",
            authority_id="fixture-authority",
            token_env="FIXTURE_COORD_TOKEN",
        )
    )
    acquisition = {
        "plan_id": draft["draft_id"],
        "plan_digest": draft["digest"],
        "approval_id": approved["approval_id"],
        "policy_version": approved["policy_version"],
        "owner_id": "new-process",
        "resume": True,
    }
    with pytest.raises(CoordinationAuthorityError):
        authority.request("acquire", acquisition)
    if interruption == "intent":
        with pytest.raises(CoordinationAuthorityError):
            authority.request("reconcile", {"plan_id": draft["draft_id"]})
    assert scenario.refs() == stopped_refs

    scenario.state["clock_offset_seconds"] = 31
    scenario.write_state()
    new_owner = authority.request("acquire", acquisition)
    assert new_owner["generation"] > old_owner["generation"]
    member_index = 1 if interruption == "first-reconcile" else 0
    member = draft["members"][member_index]
    stale_intent = {
        "plan_id": draft["draft_id"],
        "index": member_index,
        "attempt_id": "stale-attempt",
        "lease": old_owner["lease"],
        "generation": old_owner["generation"],
        "expected_head": member["head"],
        "expected_base": member["base_head"],
    }
    with pytest.raises(CoordinationAuthorityError):
        authority.request("intent", stale_intent)
    assert scenario.refs() == stopped_refs
    scenario.state["clock_offset_seconds"] = 62
    scenario.write_state()
    recovered = _success(scenario.invoke_recovery("resume", "--id", draft["draft_id"]))
    assert recovered["state"] == "completed"
    assert [entry["index"] for entry in scenario.calls("merge")] == [0, 1, 2]


def test_overlapping_cancel_preserves_reservations_and_fences_writes(scenario, monkeypatch) -> None:
    """未持有预留的计划取消时，不能释放其他计划的成员或允许旧写入。"""
    before = scenario.refs()
    first = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    second = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    for draft in (first, second):
        _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    scenario.state["drop_control_response"] = "acquire"
    scenario.write_state()
    assert scenario.invoke("execute", "--id", first["draft_id"]).returncode != 0
    scenario.state["drop_control_response"] = ""
    scenario.write_state()
    with sqlite3.connect(scenario.root / "authority.db") as connection:
        store = json.loads(connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0])
    owner = store["plans"][first["draft_id"]]["owner"]
    assert owner is not None
    assert store["reservations"]["example/beta#2"] == first["draft_id"]

    monkeypatch.setenv("FIXTURE_COORD_TOKEN", "fixture-token")
    authority = HttpCoordinatedMergeAuthority(
        CoordinatedMergeAuthoritySettings(
            url=f"http://127.0.0.1:{scenario.server.server_port}",
            authority_id="fixture-authority",
            token_env="FIXTURE_COORD_TOKEN",
        )
    )
    ordinary_request = {
        "repository": "example/beta",
        "repository_node_id": "example/beta",
        "issue": 1,
        "pr": 2,
        "owner_id": "competing-ordinary-queue",
    }
    with ThreadPoolExecutor(max_workers=1) as executor:
        competing = executor.submit(authority.request, "ordinary_acquire", ordinary_request)
        cancelled = _success(scenario.invoke("cancel", "--id", second["draft_id"], "--remote"))
        assert competing.result(timeout=10)["state"] == "reserved"
    assert cancelled["state"] == "cancelled"
    ordinary = authority.request("ordinary_acquire", ordinary_request)
    assert ordinary["state"] == "reserved"
    assert scenario.refs() == before

    # 模拟隔离服务存储中的预留丢失；写入边界必须拒绝，不能依靠先前领取结果。
    with sqlite3.connect(scenario.root / "authority.db") as connection:
        store = json.loads(connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0])
        store["reservations"]["example/alpha#2"] = "another-plan"
        connection.execute("UPDATE store SET value=? WHERE id=1", (json.dumps(store),))
    member = first["members"][0]
    with pytest.raises(CoordinationAuthorityError):
        authority.request(
            "intent",
            {
                "plan_id": first["draft_id"],
                "index": 0,
                "attempt_id": "lost-reservation",
                "lease": owner["lease"],
                "generation": owner["generation"],
                "expected_head": member["head"],
                "expected_base": member["base_head"],
            },
        )
    assert scenario.refs() == before and not scenario.calls("merge")
    print("rv-3 overlap: foreign cancellation preserved reservations; lost ownership fenced")


def test_completed_plan_reconcile_preserves_another_plans_reservation(scenario) -> None:
    """已完成计划重复对账时不释放后来由其他计划持有的成员。"""
    first = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    second = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    for draft in (first, second):
        _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    assert _success(scenario.invoke("execute", "--id", first["draft_id"]))["state"] == "completed"
    completed_refs = scenario.refs()
    # 注入另一个计划后续持有的预留，不直接改变任一计划或步骤状态。
    with sqlite3.connect(scenario.root / "authority.db") as connection:
        store = json.loads(connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0])
        store["reservations"]["example/beta#2"] = second["draft_id"]
        connection.execute("UPDATE store SET value=? WHERE id=1", (json.dumps(store),))
    assert _success(scenario.invoke("reconcile", "--id", first["draft_id"]))["state"] == "completed"
    with sqlite3.connect(scenario.root / "authority.db") as connection:
        store = json.loads(connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0])
    assert store["reservations"]["example/beta#2"] == second["draft_id"]
    assert scenario.refs() == completed_refs and len(scenario.calls("merge")) == 3


def test_reapprove_only_changed_remaining_member_after_partial_completion(scenario) -> None:
    draft = _success(scenario.invoke("plan", "--file", str(scenario.plan), "--save"))
    _success(scenario.invoke("approve", "--id", draft["draft_id"], "--digest", draft["digest"]))
    scenario.state["gamma"]["fail_merge"] = True
    scenario.write_state()
    failed = scenario.invoke("execute", "--id", draft["draft_id"])
    assert failed.returncode != 0
    assert [step["state"] for step in json.loads(failed.stdout)["steps"]] == [
        "merged",
        "merged",
        "failed",
    ]
    completed_refs = scenario.refs()
    old = _success(scenario.invoke("cancel", "--id", draft["draft_id"], "--remote"))
    assert [step["state"] for step in old["steps"]] == ["merged", "merged", "cancelled"]

    gamma = scenario.root / "gamma.git"
    prior_head = scenario.git(gamma, "rev-parse", "refs/heads/topic")
    new_head = scenario._commit(gamma, "corrected gamma\n", prior_head)
    scenario.git(gamma, "update-ref", "refs/heads/topic", new_head, prior_head)
    scenario.state["gamma"]["fail_merge"] = False
    scenario.write_state()
    remainder = scenario.root / "remainder.json"
    remainder.write_text(
        json.dumps(
            {
                "members": [{"repo_id": "gamma", "issue": 1, "pr": 2, "base": "main"}],
                "compatibility": "Corrected gamma is compatible with the completed members.",
            }
        ),
        encoding="utf-8",
    )
    revised = _success(scenario.invoke("plan", "--file", str(remainder), "--save"))
    _success(scenario.invoke("approve", "--id", revised["draft_id"], "--digest", revised["digest"]))
    assert _success(scenario.invoke("execute", "--id", revised["draft_id"]))["state"] == "completed"
    final_refs = scenario.refs()
    assert final_refs["alpha"] == completed_refs["alpha"]
    assert final_refs["beta"] == completed_refs["beta"]
    assert final_refs["gamma"] == new_head
    combined = _success(
        scenario.invoke(
            "status", "--id", revised["draft_id"], "--remote", "--previous-id", draft["draft_id"]
        )
    )
    assert combined["steps"][0]["state"] == "merged"
    assert combined["previous_plan"]["steps"][:2] == old["steps"][:2]
    assert "not independently verified" in combined["lineage_note"]
