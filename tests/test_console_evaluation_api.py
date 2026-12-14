"""模型评测 Console API 路由行为测试。

链路走真实的 ``route → core facade → engines service → SQLite store``，
只把外部边界（git 基线探针、后台执行/评审排程、judge 可用性探针、
payload 暂存文件）替换为可观测的桩，验证 HTTP 语义映射与授权红线：
未 approve 之前绝不发起评审排程，hash 不符一律 409。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app
from backend.core.shared.models.model_evaluation import (
    EvaluationCheckStatus,
    EvaluationResultRecord,
    EvaluationResultStatus,
    EvaluationRunStatus,
    EvaluationScoreStatus,
)
from backend.engines.model_evaluation import execution, judge_client
from backend.engines.model_evaluation import service as evaluation_service
from backend.engines.model_evaluation import workspace
from backend.infrastructure.config.agent_runner_settings_models import (
    AgentRunnerEvaluationSettings,
    AgentRunnerPresetSettings,
)
from backend.infrastructure.config.settings import AgentRunnerSettings
from backend.infrastructure.persistence.console_store import SqliteConsoleStore

client = TestClient(app)

API_BASE = "/api/v1/agent-runner/console/evaluation"

SUITE_TEXT = """
id: demo-suite
version: 1.0.0
title: 演示评测集
repo_path: /tmp/repo
base_ref: main
check:
  timeout_seconds: 60
cases:
  - id: case-a
    prompt: 实现 FizzBuzz
    check_recipe: pytest
"""

_STAGED_MANIFEST = {
    "entries": [
        {
            "result_id": "res-a",
            "payload_file": "res-a.json",
            "payload_sha256": "payload-hash-a",
        }
    ]
}
_FROZEN_HASH = "frozen-manifest-hash"


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """把评测 service 接到 tmp store / 假配置 / 记录型排程桩。"""
    console_store = SqliteConsoleStore(tmp_path / "console.db")
    project_root = tmp_path / "repo-root"
    suites_dir = project_root / "tasks" / "evaluation-suites"
    suites_dir.mkdir(parents=True)
    (suites_dir / "demo.yaml").write_text(SUITE_TEXT, encoding="utf-8")

    settings = AgentRunnerSettings(
        presets={
            "alpha": AgentRunnerPresetSettings(agent="codex", model="gpt-alpha"),
            "beta": AgentRunnerPresetSettings(agent="claude", model="claude-beta"),
            "judge-1": AgentRunnerPresetSettings(agent="claude", model="model-judge"),
        },
        evaluation=AgentRunnerEvaluationSettings(
            default_judge_presets=["judge-1"],
        ),
    )
    scheduled: dict[str, list[str]] = {"execution": [], "judging": []}
    monkeypatch.setattr(evaluation_service, "create_console_store", lambda: console_store)
    monkeypatch.setattr(evaluation_service, "load_fresh_agent_runner_settings", lambda: settings)
    monkeypatch.setattr(evaluation_service, "resolve_project_root_path", lambda: project_root)
    monkeypatch.setattr(
        judge_client,
        "probe_judge_availability",
        lambda preset_name, settings: judge_client.JudgeAvailability(
            available=True, agent="claude", model="model-judge", reason=None
        ),
    )
    monkeypatch.setattr(
        workspace, "probe_base", lambda repo_path, base_ref: ("deadbeef", "tree-hash")
    )
    monkeypatch.setattr(
        execution, "schedule_run_execution", lambda run_id: scheduled["execution"].append(run_id)
    )
    monkeypatch.setattr(
        execution, "schedule_run_judging", lambda run_id: scheduled["judging"].append(run_id)
    )
    monkeypatch.setattr(execution, "purge_run_artifacts", lambda run_id: None)
    monkeypatch.setattr(execution, "purge_run_worktrees", lambda run: None)
    monkeypatch.setattr(execution, "read_manifest", lambda run_id: dict(_STAGED_MANIFEST))
    monkeypatch.setattr(
        execution, "read_staged_payload", lambda run_id, payload_file: '{"diff": "staged"}'
    )
    monkeypatch.setattr(execution, "current_manifest_hash", lambda run_id: _FROZEN_HASH)
    return SimpleNamespace(store=console_store, scheduled=scheduled, suites_dir=suites_dir)


def _created_run_id(harness: Any) -> str:
    response = client.post(
        f"{API_BASE}/runs",
        json={
            "suite_id": "demo-suite",
            "execution_presets": ["alpha"],
            "judge_presets": ["judge-1"],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["run_id"]


def _advance_to_awaiting(harness: Any, run_id: str) -> None:
    harness.store.update_evaluation_run_status(
        run_id,
        expected_statuses=[EvaluationRunStatus.created.value],
        new_status=EvaluationRunStatus.awaiting_judge_consent.value,
        manifest_hash=_FROZEN_HASH,
    )


def _seed_result(store: SqliteConsoleStore, run_id: str) -> None:
    store.save_evaluation_result(
        EvaluationResultRecord(
            result_id="res-a",
            run_id=run_id,
            case_id="case-a",
            execution_preset_id="alpha",
            execution_model_snapshot={"preset_name": "alpha"},
            base_tree_hash="tree-hash",
            worktree_path=None,
            result_status=EvaluationResultStatus.succeeded.value,
            check_status=EvaluationCheckStatus.passed.value,
            check_recipe="pytest",
            check_exit_code=0,
            check_output_summary="1 passed",
            agent_summary=None,
            duration_seconds=1.0,
            usage_summary=None,
            cost_status="unknown",
            diff_hash="diff",
            error=None,
            created_at="2026-10-13T00:00:00+00:00",
            updated_at="2026-10-13T00:00:00+00:00",
        )
    )


# ── 清单与目录 ──────────────────────────────────────────────────────────────


def test_list_suites_returns_validated_entries(harness: Any) -> None:
    response = client.get(f"{API_BASE}/suites")
    assert response.status_code == 200
    (entry,) = response.json()["suites"]
    assert entry["valid"] is True
    assert entry["suite_id"] == "demo-suite"
    assert len(entry["cases"]) == 1


def test_list_suites_flags_duplicate_suite_ids_across_files(harness: Any) -> None:
    """README 承诺「重名的两个文件一起校验失败」：registry 自查要真的抓到跨文件重复 id。"""
    (harness.suites_dir / "demo-copy.yaml").write_text(
        SUITE_TEXT.replace("title: 演示评测集", "title: 演示评测集副本"), encoding="utf-8"
    )

    response = client.get(f"{API_BASE}/suites")

    assert response.status_code == 200
    entries = {entry["file"]: entry for entry in response.json()["suites"]}
    assert set(entries) == {"demo.yaml", "demo-copy.yaml"}
    for entry in entries.values():
        assert entry["valid"] is False
        assert any("重复定义" in error for error in entry["errors"])


def test_recover_interrupted_clears_leftover_staged_payloads(
    harness: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重启自愈后 run 不可能再走到授权/收尾，遗留的暂存 payload 必须一并清掉。"""
    purged: list[str] = []
    monkeypatch.setattr(execution, "purge_run_artifacts", purged.append)
    staged_id = _created_run_id(harness)
    harness.store.update_evaluation_run_status(
        staged_id,
        expected_statuses=[EvaluationRunStatus.created.value],
        new_status=EvaluationRunStatus.awaiting_judge_consent.value,
        manifest_hash=_FROZEN_HASH,
    )
    finished_id = _created_run_id(harness)
    harness.store.update_evaluation_run_status(
        finished_id,
        expected_statuses=[EvaluationRunStatus.created.value],
        new_status=EvaluationRunStatus.completed.value,
        finished=True,
    )

    affected = evaluation_service.recover_interrupted()

    assert affected == 1
    assert harness.store.get_evaluation_run(staged_id).status == "interrupted"
    assert purged == [staged_id]
    assert finished_id not in purged


def test_list_presets_exposes_execution_and_available_judges(harness: Any) -> None:
    response = client.get(f"{API_BASE}/presets")
    assert response.status_code == 200
    payload = response.json()
    # 本机 config.toml 的真实预设会被 pydantic-settings 合并进清单，只断言注入项在场。
    assert {"alpha", "beta"} <= {item["name"] for item in payload["execution_presets"]}
    judge = next(item for item in payload["judge_presets"] if item["name"] == "judge-1")
    assert judge["available"] is True
    assert "judge-1" in payload["default_judge_presets"]


# ── run 生命周期 ────────────────────────────────────────────────────────────


def test_create_then_start_schedules_execution_only(harness: Any) -> None:
    run_id = _created_run_id(harness)
    assert harness.store.get_evaluation_run(run_id).status == "created"
    assert harness.scheduled == {"execution": [], "judging": []}

    response = client.post(f"{API_BASE}/runs/{run_id}/start")
    assert response.status_code == 200
    assert response.json()["status"] == "queued"
    assert harness.scheduled["execution"] == [run_id]
    assert harness.scheduled["judging"] == []


def test_single_case_creates_only_requested_candidate(harness: Any) -> None:
    """只冻结指定的单题，拒绝扩大范围，不排程调用。"""
    suite_text = SUITE_TEXT + "  - id: case-b\n    prompt: 第二题\n    check_recipe: pytest\n"
    (harness.suites_dir / "demo.yaml").write_text(suite_text, encoding="utf-8")
    payload = {"suite_id": "demo-suite", "case_id": "case-b", "execution_presets": ["alpha"]}
    response = client.post(f"{API_BASE}/runs", json=payload)
    assert response.status_code == 201, response.text
    assert response.json()["case_ids"] == ["case-b"]
    assert response.json()["estimated_candidate_executions"] == 1
    assert response.json()["status"] == "created"
    for invalid in ({"case_id": "unknown"}, {"repeats": 2}, {"judge_presets": ["judge-1"]}):
        assert client.post(f"{API_BASE}/runs", json={**payload, **invalid}).status_code == 400
    assert harness.scheduled == {"execution": [], "judging": []}


def test_create_rejects_unsupported_effort_before_scheduling(harness: Any) -> None:
    """缺少推理档模板时在创建阶段报错，不消耗候选执行。"""
    settings = evaluation_service.load_fresh_agent_runner_settings()
    settings.agents = {}
    settings.presets["low"] = AgentRunnerPresetSettings(agent="codex", reasoning_effort="low")
    response = client.post(
        f"{API_BASE}/runs", json={"suite_id": "demo-suite", "execution_presets": ["low"]}
    )
    assert response.status_code == 400
    assert "reasoning_effort_args" in response.text
    assert harness.scheduled == {"execution": [], "judging": []}


def test_create_run_maps_validation_failures_to_http_semantics(harness: Any) -> None:
    unknown_suite = client.post(
        f"{API_BASE}/runs",
        json={"suite_id": "ghost", "execution_presets": ["alpha"]},
    )
    assert unknown_suite.status_code == 404
    unknown_preset = client.post(
        f"{API_BASE}/runs",
        json={"suite_id": "demo-suite", "execution_presets": ["nope"]},
    )
    assert unknown_preset.status_code == 400
    empty_presets = client.post(
        f"{API_BASE}/runs",
        json={"suite_id": "demo-suite", "execution_presets": []},
    )
    assert empty_presets.status_code == 422


def test_run_detail_contains_summary_and_payload_state(harness: Any) -> None:
    run_id = _created_run_id(harness)
    _seed_result(harness.store, run_id)
    response = client.get(f"{API_BASE}/runs/{run_id}")
    assert response.status_code == 200
    detail = response.json()
    assert detail["run"]["run_id"] == run_id
    assert [row["result_id"] for row in detail["results"]] == ["res-a"]
    assert detail["summary"]["valid_judge_count"] == 0
    assert all(item["median"] is None for item in detail["summary"]["aggregates"])
    assert detail["payload_state"]["is_active"] is True
    assert detail["payload_state"]["awaiting_consent"] is False
    assert detail["payload_state"]["judge_selected"] is True
    missing = client.get(f"{API_BASE}/runs/eval-missing")
    assert missing.status_code == 404


def test_cancel_while_awaiting_consent_records_cancelled_review_rows(harness: Any) -> None:
    """授权前取消也要留痕：页面据此区分「评审被取消」与「没选评审者」，且不发评审。"""
    run_id = _created_run_id(harness)
    _seed_result(harness.store, run_id)
    _advance_to_awaiting(harness, run_id)

    cancelled = client.post(f"{API_BASE}/runs/{run_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert harness.scheduled["judging"] == []
    scores = harness.store.list_evaluation_scores(run_id)
    assert [row.score_status for row in scores] == [EvaluationScoreStatus.cancelled.value]
    assert all(row.dimension_scores == {} for row in scores)

    detail = client.get(f"{API_BASE}/runs/{run_id}").json()
    assert detail["summary"]["valid_judge_count"] == 0


def test_cancel_respects_status_and_delete_cascades(harness: Any) -> None:
    run_id = _created_run_id(harness)
    harness.store.update_evaluation_run_status(
        run_id,
        expected_statuses=[EvaluationRunStatus.created.value],
        new_status=EvaluationRunStatus.judging.value,
    )
    rejected = client.post(f"{API_BASE}/runs/{run_id}/cancel")
    assert rejected.status_code == 409

    second = client.post(
        f"{API_BASE}/runs",
        json={"suite_id": "demo-suite", "execution_presets": ["beta"], "judge_presets": []},
    )
    second_id = second.json()["run_id"]
    cancelled = client.post(f"{API_BASE}/runs/{second_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    assert client.delete(f"{API_BASE}/runs/eval-ghost").status_code == 404
    removed = client.delete(f"{API_BASE}/runs/{run_id}")
    assert removed.status_code == 200
    assert removed.json() == {"deleted": run_id}
    assert harness.store.get_evaluation_run(run_id) is None


# ── 预览与授权红线 ──────────────────────────────────────────────────────────


def test_preview_requires_awaiting_status(harness: Any) -> None:
    run_id = _created_run_id(harness)
    response = client.get(f"{API_BASE}/runs/{run_id}/judge-preview")
    assert response.status_code == 409


def test_preview_returns_exact_payload_and_hashes(harness: Any) -> None:
    run_id = _created_run_id(harness)
    _advance_to_awaiting(harness, run_id)
    response = client.get(f"{API_BASE}/runs/{run_id}/judge-preview")
    assert response.status_code == 200
    preview = response.json()
    assert preview["manifest_hash"] == _FROZEN_HASH
    assert preview["frozen_manifest_hash"] == _FROZEN_HASH
    assert preview["estimated_requests"] == 1
    (entry,) = preview["entries"]
    assert entry["payload_available"] is True
    assert entry["payload_preview"] == '{"diff": "staged"}'
    assert preview["sensitive_notice"]


def test_consent_stale_hash_conflicts_without_any_judge_schedule(harness: Any) -> None:
    run_id = _created_run_id(harness)
    _advance_to_awaiting(harness, run_id)
    stale = client.post(
        f"{API_BASE}/runs/{run_id}/judge-consent",
        json={"decision": "approve", "manifest_hash": "stale-hash"},
    )
    assert stale.status_code == 409
    assert harness.store.get_evaluation_run(run_id).status == "awaiting_judge_consent"
    assert harness.scheduled["judging"] == []


def test_consent_approve_advances_to_judging_and_schedules(harness: Any) -> None:
    run_id = _created_run_id(harness)
    _advance_to_awaiting(harness, run_id)
    bad_decision = client.post(
        f"{API_BASE}/runs/{run_id}/judge-consent",
        json={"decision": "maybe", "manifest_hash": _FROZEN_HASH},
    )
    assert bad_decision.status_code == 400

    approved = client.post(
        f"{API_BASE}/runs/{run_id}/judge-consent",
        json={"decision": "approve", "manifest_hash": _FROZEN_HASH},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "judging"
    assert harness.scheduled["judging"] == [run_id]


def test_consent_deny_finishes_run_with_unauthorized_scores(harness: Any) -> None:
    run_id = _created_run_id(harness)
    _seed_result(harness.store, run_id)
    _advance_to_awaiting(harness, run_id)
    denied = client.post(
        f"{API_BASE}/runs/{run_id}/judge-consent",
        json={"decision": "deny", "manifest_hash": _FROZEN_HASH},
    )
    assert denied.status_code == 200
    assert denied.json()["status"] == "completed"
    assert harness.scheduled["judging"] == []
    scores = harness.store.list_evaluation_scores(run_id)
    assert [row.score_status for row in scores] == [EvaluationScoreStatus.unauthorized.value]
    assert [row.dimension_scores for row in scores] == [{}]


def test_budget_and_cache_pricing_are_frozen(harness: Any) -> None:
    """确认候选、评审快照和缓存用量在改价后仍可追溯。"""
    from backend.core.shared.models.agent_runner_execution import TokenUsage
    from backend.engines.model_evaluation.agent_adapter import usage_of

    usage = TokenUsage(100, 10, 40, 20)
    assert usage_of(SimpleNamespace(token_usage=usage)) == {
        "input_tokens": 100,
        "output_tokens": 10,
        "cache_read_input_tokens": 40,
        "cache_creation_input_tokens": 20,
        "total_tokens": 170,
    }
    prices = [
        {
            "model_id": name,
            "input_usd_per_million": 1.0,
            "output_usd_per_million": 4.0,
            "cache_read_usd_per_million": 0.1,
            "cache_creation_usd_per_million": 2.0,
        }
        for name in ("gpt-alpha", "model-judge")
    ]
    harness.store.save_model_pricing_payload(prices, updated_at="2026-01-01T00:00:00Z")
    response = client.post(
        f"{API_BASE}/runs",
        json={
            "suite_id": "demo-suite",
            "execution_presets": ["alpha"],
            "judge_presets": ["judge-1"],
            "budget": {"input_tokens": 100, "output_tokens": 10, "limit_usd": 0.5},
        },
    )
    assert response.status_code == 201, response.text
    harness.store.save_model_pricing_payload([], updated_at="2026-01-02T00:00:00Z")
    frozen = client.get(f"{API_BASE}/runs/{response.json()['run_id']}").json()["run"]
    assert frozen["execution_preset_snapshots"][0]["price_snapshot"] == prices[0]
    assert frozen["judge_preset_snapshots"][0]["price_snapshot"] == prices[1]
    assert frozen["execution_preset_snapshots"][0]["budget"]["limit_usd"] == 0.5


def test_agent_plans_only_after_confirmation(harness: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """规划仅允许已注册预设，拒绝未授权调用和留出题。"""
    prompts = []

    def choose_preset(**options: Any) -> Any:
        prompts.append(options["payload_text"])
        return SimpleNamespace(error_status=None, response_text="alpha")

    monkeypatch.setattr(judge_client, "invoke_judge", choose_preset)
    request = {"suite_id": "demo-suite", "case_id": "case-a", "planner": "judge-1"}
    assert client.post(f"{API_BASE}/prepare", json=request).status_code == 400
    request["confirmed"] = True
    assert (
        client.post(f"{API_BASE}/prepare", json={**request, "case_id": "unknown"}).status_code
        == 400
    )
    assert not prompts
    response = client.post(f"{API_BASE}/prepare", json=request)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "created"
    assert response.json()["judge_preset_snapshots"] == []
    assert len(prompts) == 1 and "FizzBuzz" not in prompts[0]
    assert not any(harness.scheduled.values())


def test_console_experiment_history_excludes_payload(harness: Any) -> None:
    """CLI 登记同一矩阵两次不重复，第四组与单价可读，原始输出不可读。"""
    from backend.core.use_cases.model_benchmark.console_report import register_experiment

    arms = ["native", "keda-no-review", "keda-review", "keda-review-alternate"]
    schedule = [{"case": "case-a", "repeat": 1, "arm": arm} for arm in arms]
    plan = {
        "suite_id": "demo",
        "suite_version": "1",
        "created_at": "2026-10-01T00:00:00Z",
        "arms": arms,
        "schedule": schedule,
        "secret": "PRIVATE",
        "implementation_model": {"preset_name": "alpha"},
    }
    records = [
        {
            **cell,
            "score": {"accepted": True, "valid": True, "message": "PRIVATE"},
            "execution": {"agent_calls": [{"model": "m", "cost_usd": 0.2, "prompt": "PRIVATE"}]},
        }
        for cell in schedule
    ]
    for _ in range(2):
        register_experiment(plan, records, {"m": {"model_id": "m"}})
    index = client.get(f"{API_BASE}/experiments").json()["experiments"]
    assert len(index) == 1
    response = client.get(f"{API_BASE}/experiments/{index[0]['experiment_id']}")
    assert "PRIVATE" not in response.text
    assert len(response.json()["records"]) == 4
    assert response.json()["plan"]["prices"] == [{"model_id": "m"}]
    assert client.get(f"{API_BASE}/experiments/unknown").status_code == 404


@pytest.mark.parametrize(
    ("status", "reply", "expected"),
    [
        (None, "429 额度已用尽", "额度不足"),
        (EvaluationScoreStatus.provider_error, "insufficient_quota", "额度不足"),
        (EvaluationScoreStatus.provider_error, "HTTP 429", "请求受限"),
        (EvaluationScoreStatus.timeout, "timed out", "超时"),
        (EvaluationScoreStatus.provider_error, "other", "服务调用失败"),
        (None, "wrong-preset", "未返回有效预设"),
    ],
)
def test_planning_errors_are_safe(harness, monkeypatch, status, reply, expected):
    """服务端拒绝即使被 CLI 当作成功输出，也不泄露响应或误建任务。"""
    outcome = SimpleNamespace(error_status=status, response_text=f"{reply} private-detail")
    monkeypatch.setattr(judge_client, "invoke_judge", lambda **kwargs: outcome)
    response = client.post(
        f"{API_BASE}/prepare",
        json={
            "suite_id": "demo-suite",
            "case_id": "case-a",
            "planner": "judge-1",
            "confirmed": True,
        },
    )
    assert response.status_code == 400
    assert expected in response.json()["detail"]
    assert "private-detail" not in response.text
    assert not any(harness.scheduled.values())
