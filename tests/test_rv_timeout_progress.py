"""使用真实验收清单与交付循环回放重复超时，仅替换外部命令与无关门禁。"""

from dataclasses import replace
import subprocess

import pytest

from backend.core.shared.models.agent_runner import CommandResult
from backend.core.use_cases import run_agent_execution_loop as execution
from backend.core.use_cases.agent_runner_failure import RecoveryStalledError
from backend.core.use_cases.agent_runner_validation import ensure_validation_commands_pass
from tests.conftest import FakeProcessRunner
from tests.test_agent_runner_fast_merge import _execution_request, _patch_execution_loop_gates
from tests.test_agent_runner_validation import (
    _clean_tree_git_responses,
    _legacy_config,
    _structured_issue,
    _write_manifest,
)


@pytest.mark.parametrize(
    ("scenario", "passes_at"),
    [
        ("persistent", None),
        ("delayed", 3),
        ("script", 4),
        ("tree", 4),
        ("unknown", 4),
        ("mixed", 4),
        ("assertion", 4),
    ],
)
def test_real_validation_timeout_progress(tmp_path, monkeypatch, scenario, passes_at):
    """相同超时第三次后转诊断，输入变化、混合失败或指纹缺失仍允许后续通过。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    gate_calls = []
    _patch_execution_loop_gates(monkeypatch, committed=[False], gate_calls=gate_calls)
    monkeypatch.setattr(
        execution, "ensure_validation_commands_pass", ensure_validation_commands_pass
    )
    monkeypatch.setattr(execution, "run_agent_with_prompt_resilient", lambda *a, **kw: None)
    config = _legacy_config()
    config = replace(
        config,
        runner=replace(config.runner, max_recovery_attempts=4, recovery_retry_delay_seconds=0),
    )

    class ProbeRunner(FakeProcessRunner):
        probes = 0

        def run(self, command, **kwargs):
            if tuple(command) == ("bash", "-lc", "demo run"):
                self.probes += 1
                if self.probes == 2:
                    if scenario == "tree":
                        self.responses.update(_clean_tree_git_responses("changed"))
                    if scenario == "script":
                        scripts = evidence_dir / "scripts"
                        scripts.mkdir()
                        (scripts / "probe.py").write_text("print('fixed')", encoding="utf-8")
                    if scenario == "assertion":
                        manifest = evidence_dir / "evidence.json"
                        manifest.write_text(
                            manifest.read_text(encoding="utf-8").replace(
                                '"command": "demo run"',
                                '"command": "demo run", "stdout_assertions": [{"pattern": "OK"}]',
                            ),
                            encoding="utf-8",
                        )
                if not passes_at or self.probes < passes_at:
                    raise subprocess.TimeoutExpired(command, timeout=kwargs.get("timeout"))
                return CommandResult(tuple(command), 0, "OK", "")
            if (
                tuple(command) == ("bash", "-lc", "demo serve")
                and scenario == "mixed"
                and self.probes < 4
            ):
                return CommandResult(tuple(command), 1, "", "unavailable")
            return super().run(command, **kwargs)

    runner = ProbeRunner({} if scenario == "unknown" else _clean_tree_git_responses("initial"))
    request = replace(
        _execution_request(execution, tmp_path, fast_merge=False, config=config),
        issue=_structured_issue(7),
        process_runner=runner,
    )
    if passes_at:
        result = execution.run_agent_until_committed(request)
        assert result.verifier_verdict is not None
        assert runner.probes == passes_at
    else:
        with pytest.raises(RecoveryStalledError) as caught:
            execution.run_agent_until_committed(request)
        assert "连续 3 次超时" in str(caught.value)
        assert runner.probes == len(caught.value.attempt_results) == 3
        assert "demo run" in caught.value.attempt_results[-1].detail
        assert "independent verifier" not in gate_calls
