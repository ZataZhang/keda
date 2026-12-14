"""三组开发评测的校准资格、单变量配置和完整账本回归。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_model_preset import AgentModelPreset, ModelSelection
from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, CommandResult
from backend.core.use_cases.agent_invocation import build_agent_invocation
from scripts.evaluation.common import CellSpec, RunSpec, save_json
from scripts.evaluation.matrix import is_calibrated, summarize
from scripts.evaluation import workflow
from backend.core.use_cases.agent_runner_output_routing import _OutputRoutedProcessRunner
from tests.conftest import FakeProcessRunner


def test_calibration_rejects_collection_errors_and_missing_repeats():
    controls = [
        {
            "case": "example",
            "arm": arm,
            "repeat": repeat,
            "score": {
                "valid": True,
                "accepted": arm == "gold",
                "failure": ["behavior"] if arm == "noop" else [],
            },
        }
        for arm in ("noop", "gold")
        for repeat in (1, 2, 3)
    ]
    assert is_calibrated(controls, ["example"])
    assert not is_calibrated(controls[:-1], ["example"])
    controls[0]["score"]["skipped"] = ["boundary"]
    assert not is_calibrated(controls, ["example"])
    controls[0]["score"]["skipped"] = []
    controls[0]["score"]["valid"] = False
    controls[0]["score"]["failure"] = []
    controls[0]["score"]["error"] = ["ImportError"]
    assert not is_calibrated(controls, ["example"])


def test_keda_arms_change_only_review_enabled(tmp_path, monkeypatch):
    config = AppConfig(
        agent_presets={
            "codex-luna-max": AgentModelPreset(
                agent="codex", model="gpt-6-luna", reasoning_effort="max"
            )
        }
    )
    monkeypatch.setattr(workflow, "load_fresh_agent_runner_settings", lambda: None)
    monkeypatch.setattr(workflow, "build_app_config_from_settings", lambda _: config)
    monkeypatch.setattr(workflow, "load_agent_runner_local_settings", lambda _: None)
    spec = RunSpec(root=tmp_path, output=tmp_path, suite_id="fixture", seconds=30)
    enabled = asdict(workflow.build_config(CellSpec(spec, "example", "keda-review", 1)))
    disabled = asdict(workflow.build_config(CellSpec(spec, "example", "keda-no-review", 1)))
    assert enabled["pre_pr_review"]["enabled"] is True
    assert disabled["pre_pr_review"]["enabled"] is False
    disabled["pre_pr_review"]["enabled"] = True
    assert enabled == disabled
    assert enabled["runner"]["verification_commands"]


def test_partial_matrix_keeps_infrastructure_faults_separate(tmp_path):
    save_json(
        tmp_path / "manifest.json",
        {"cases": ["example"], "arms": ["native", "keda-review"], "schedule": [1, 2, 3, 4]},
    )
    save_json(
        tmp_path / "r1/example/native/result.json",
        {"case": "example", "arm": "native", "repeat": 1, "harness_error": "disk full"},
    )
    save_json(
        tmp_path / "r1/example/keda-review/result.json",
        {
            "case": "example",
            "arm": "keda-review",
            "repeat": 1,
            "execution": {"seconds": 30, "delivered": False},
            "score": {"valid": True, "accepted": True, "passed": ["behavior"], "failure": []},
        },
    )
    summary = summarize(tmp_path)
    assert not summary["complete"]
    assert summary["unique_tasks"] == 1
    assert summary["arms"]["native"]["invalid_or_unscored"] == 1
    assert summary["arms"]["native"]["valid_scores"] == 0
    assert summary["arms"]["keda-review"]["accepted_patches"] == 1
    assert summary["arms"]["keda-review"]["delivered_and_accepted"] == 0


def test_observed_runner_preserves_protocol_through_issue_log_router(tmp_path):
    """真实日志路由不得因包装器签名而丢掉 cwd 和输出协议。"""
    spec = CellSpec(
        RunSpec(root=tmp_path, output=tmp_path, suite_id="fixture"), "task", "keda-review", 1
    )
    observed = workflow.ObservedRunner(spec, time.monotonic() + 10)
    chunks = []
    routed = _OutputRoutedProcessRunner(observed, chunks.append)
    outcome = routed.run(
        [sys.executable, "-c", "from pathlib import Path; print(Path.cwd()); print('relay-ok')"],
        cwd=tmp_path,
        output_protocol="plain",
        capture_output=False,
        timeout=5,
    )
    assert outcome.return_code == 0
    assert str(tmp_path) in outcome.stdout
    assert "relay-ok" in "".join(chunks)


def test_observed_runner_records_review_sha_and_remaining_budget(tmp_path, monkeypatch):
    """通用标签下保留审查前 SHA，且后续模型调用收到递减的剩余预算。"""
    spec = CellSpec(
        RunSpec(root=tmp_path, output=tmp_path, suite_id="fixture"), "task", "keda-review", 1
    )
    spec.directory.mkdir(parents=True)
    clock_seconds = [10]
    monkeypatch.setattr(workflow.time, "monotonic", lambda: clock_seconds[0])
    observed = workflow.ObservedRunner(spec, 40)
    observed.inner = FakeProcessRunner()
    command = ["codex", "--model", "gpt-6-luna", "--config", "model_reasoning_effort=max"]
    observed.run(command, cwd=tmp_path, label="Issue #42: local fixture", input_text="Task body")
    assert observed.before_review is None
    assert observed.invocations[0]["provided_budget_seconds"] == 30
    assert "30 seconds remaining" in observed.inner.input_texts[0]
    assert observed.inner.input_texts[0].endswith("Task body")
    review_head = "1234567890abcdef" * 2 + "12345678"
    (spec.directory / "execution.log").write_text(
        "INFO:backend.core.use_cases.agent_review:Starting pre-PR review for Issue #42 "
        f"with reviewer 'codex' (profile=run, timeout=3600s, head={review_head}).\n",
        encoding="utf-8",
    )
    clock_seconds[0] = 25
    observed.run(command, cwd=tmp_path, label="Issue #42: local fixture", input_text="Review body")
    assert observed.before_review == review_head
    assert observed.invocations[1]["provided_budget_seconds"] == 15
    assert "15 seconds remaining" in observed.inner.input_texts[1]
    assert "UTC deadline:" in observed.inner.input_texts[1]
    assert observed.inner.input_texts[1].endswith("Review body")


@pytest.mark.parametrize("model,effort", [("gpt-6-luna", "max"), ("gpt-6.1-terra", "medium")])
def test_observed_budget_reaches_production_codex_argv(tmp_path, model, effort):
    """真实生产调用构造的 argv 提示词也收到预算，且调用方参数不被改写。"""
    spec = CellSpec(
        RunSpec(root=tmp_path, output=tmp_path, suite_id="fixture"), "task", "keda-review", 1
    )
    spec.directory.mkdir(parents=True)
    config = AppConfig()
    config.agents["codex"] = replace(
        config.agents["codex"],
        reasoning_effort_args=("--config", "model_reasoning_effort={effort}"),
    )
    selection = ModelSelection(agent="codex", model=model, reasoning_effort=effort)
    invocation = build_agent_invocation(
        "codex",
        "run",
        "Actual review body",
        tmp_path,
        config,
        selection,
    )
    assert invocation.prompt_delivery == "argv_tail"
    observed = workflow.ObservedRunner(spec, time.monotonic() + 30, model_selection=selection)
    observed.inner = Mock(spec=IProcessRunner)
    observed.inner.run.return_value = CommandResult(
        command=invocation.argv, return_code=0, stdout="", stderr=""
    )
    routed = _OutputRoutedProcessRunner(observed, lambda _: None)
    routed.run(list(invocation.argv), cwd=tmp_path, output_protocol=invocation.output_protocol)
    forwarded = observed.inner.run.call_args
    assert forwarded.args[0][-1].startswith("[Evaluation runtime budget:")
    assert forwarded.args[0][-1].endswith("Actual review body")
    assert forwarded.kwargs.get("input_text") is None
    assert invocation.argv[-1] == "Actual review body"
    assert observed.invocations[0]["model"] == model
    assert observed.invocations[0]["effort"] == effort


def test_run_benchmark_emits_start_heartbeat_and_completion_progress(tmp_path, monkeypatch):
    """评测调度应在开始、等待超时心跳与单格完成时回调进度，且格式化输出可读。"""
    import os

    if os.name != "posix":
        pytest.skip("评测校准依赖 POSIX 进程组")

    from backend.api.cli_typer_eval import _format_eval_progress
    from backend.core.use_cases.model_benchmark import matrix as matrix_module

    repo = tmp_path / "repo"
    repo.mkdir()
    git = ("git", "-C", str(repo))
    subprocess.run((*git, "init", "-q", "-b", "main"), check=True)
    target_file = repo / "value.py"
    target_file.write_text("VALUE = 1\n", encoding="utf-8")
    subprocess.run((*git, "add", "value.py"), check=True)
    subprocess.run(
        (
            *git,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "baseline",
        ),
        check=True,
    )
    suite_dir = repo / "tasks/evaluation-suites"
    case_dir = suite_dir / "hb-fixture.d/task-one"
    (case_dir / "held_out/tests").mkdir(parents=True)
    (case_dir / "held_out/tests/test_value.py").write_text(
        "def test_ok(): pass\n", encoding="utf-8"
    )
    (case_dir / "gold.patch").write_text("diff\n", encoding="utf-8")
    (suite_dir / "hb-fixture.yaml").write_text(
        """id: hb-fixture
version: 1.0.0
repo_path: .
base_ref: main
cases:
- id: task-one
  prompt: Fix it.
  check_recipe: pytest
  check_targets: [tests/test_value.py]
  held_out: [tests/test_value.py]
  gold_patch: gold.patch
""",
        encoding="utf-8",
    )

    def fake_execute_cell(cell):
        if cell.arm not in ("noop", "gold"):
            assert cell.run.prd_skill_path == skill_path
        time.sleep(0.12)
        record = {
            "case": cell.case_id,
            "arm": cell.arm,
            "repeat": cell.repeat,
            "execution": {"seconds": 0.12, "delivered": True},
            "score": {
                "valid": True,
                "accepted": cell.arm == "gold",
                "passed": ["ok"] if cell.arm == "gold" else [],
                "failure": [] if cell.arm == "gold" else ["fail"],
                "skipped": [],
            },
        }
        save_json(cell.directory / "result.json", record)
        return record

    monkeypatch.setattr(matrix_module, "ProcessPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(matrix_module, "execute_cell", fake_execute_cell)

    events = []
    _, successful = matrix_module.run_benchmark(
        matrix_module.BenchmarkRequest(
            mode="calibrate",
            repo=repo,
            output=tmp_path / "out",
            suite="hb-fixture",
            concurrency=2,
        ),
        progress=events.append,
        heartbeat_seconds=0.04,
    )
    assert successful
    event_types = [item["event"] for item in events]
    assert event_types[0] == "run_started"
    assert "cell_started" in event_types
    assert "heartbeat" in event_types
    assert event_types.count("cell_finished") == 6
    rendered = [_format_eval_progress(item) for item in events]
    assert any(line.startswith("[eval] 开始 hb-fixture") for line in rendered)
    assert any(line.startswith("[eval] 心跳 ") and "运行中：" in line for line in rendered)
    assert any("[6/6] 完成 task-one" in line for line in rendered)

    # 保留真实调度、汇总和持久化，仅替换模型进程与本机数据库位置。
    from dataclasses import replace
    from backend.core.shared.models.agent_model_preset import ModelSelection
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    store = SqliteConsoleStore(tmp_path / "console.db")
    monkeypatch.setattr(matrix_module.service, "create_console_store", lambda: store)
    selection = ModelSelection(
        agent="codex", model="test", reasoning_effort="low", preset_name="mock"
    )
    monkeypatch.setattr(
        matrix_module,
        "_freeze_models",
        lambda spec, _: replace(spec, implementation_model=selection),
    )
    request = matrix_module.BenchmarkRequest(
        mode="run",
        repo=repo,
        output=tmp_path / "comparison",
        suite="hb-fixture",
        concurrency=2,
        live=True,
        calibration=tmp_path / "out",
    )
    skill_path = tmp_path / "prd" / "SKILL.md"
    monkeypatch.setenv("KEDACODE_PRD_SKILL_PATH", str(skill_path))
    with pytest.raises(ValueError, match="PRD 规范预检失败"):
        matrix_module.run_benchmark(request)
    assert not request.output.exists()
    from tests.test_prd_skill_preflight import _skill_fixture
    from backend.core.shared.prd_machine_contract import SUPPORTED_MACHINE_CONTRACT_VERSIONS

    _skill_fixture(
        tmp_path, f"Machine-Contract-Version: {max(SUPPORTED_MACHINE_CONTRACT_VERSIONS)}\n"
    )
    _, successful = matrix_module.run_benchmark(request)
    assert successful
    index = store.list_experiments()
    assert len(index) == 1 and index[0]["preset"] == "mock"
    assert len(store.get_experiment(index[0]["experiment_id"])["records"]) == 3
