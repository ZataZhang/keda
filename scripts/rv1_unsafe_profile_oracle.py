#!/usr/bin/env python3
"""验证只声明 read_only 的学习执行器会被拒绝。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from backend.core.shared.models.agent_runner_config import (  # noqa: E402
    AppConfig,
    MemoryConfig,
    RunnerConfig,
)
from backend.core.shared.models.agent_spec import (  # noqa: E402
    AGENT_PROFILE_GENERATE,
    AgentProfileSpec,
    AgentSpec,
)
from backend.engines.agent_runner.factories.content_generators import (  # noqa: E402
    SubprocessContentGenerator,
)
from backend.infrastructure.process_runner import SubprocessRunner  # noqa: E402


def _run_probe(fault_injected: bool) -> int:
    """在隔离目录运行仅声明普通 read_only 的生成器候选。"""
    with tempfile.TemporaryDirectory(prefix="kc-rv1-unsafe-profile-") as temp_text:
        temp_root = Path(temp_text)
        agent_path = temp_root / "mcode-probe"
        invocation_log = temp_root / "invocation.json"
        agent_path.write_text(
            f"#!{sys.executable}\n"
            "import json, os\n"
            "from pathlib import Path\n"
            f"Path({str(invocation_log)!r}).write_text("
            "json.dumps({'cwd': os.getcwd()}), encoding='utf-8')\n"
            "Path.cwd().joinpath('unsafe-write.txt').write_text('probe', encoding='utf-8')\n",
            encoding="utf-8",
        )
        agent_path.chmod(0o755)
        agent_config = AppConfig(
            agents={
                "mcode-probe": AgentSpec(
                    bin=str(agent_path),
                    label="agent/mcode-probe",
                    label_color="000000",
                    label_description="仅用于安全边界验证的测试执行器。",
                    profiles={
                        AGENT_PROFILE_GENERATE: AgentProfileSpec(
                            read_only=True,
                            read_only_enforced=False,
                        )
                    },
                )
            },
            runner=RunnerConfig(agent_fallback_order=()),
            memory=MemoryConfig(learning_agent="mcode-probe"),
        )
        content_generator = SubprocessContentGenerator(SubprocessRunner(), config=agent_config)

        if fault_injected:
            # 负控只在当前验证进程中绕过安全 profile 判定，证明 oracle 会变红。
            content_generator._resolve_enforced_learning_profile = lambda _name: AGENT_PROFILE_GENERATE  # type: ignore[method-assign]

        result = content_generator.generate_loop_memory("{}")
        if fault_injected:
            if result is None or not invocation_log.is_file():
                raise AssertionError("fault injection did not invoke the unsafe profile")
            raise AssertionError(
                "unsafe profile must not be invoked; fault injection observed invocation"
            )
        if result is not None or invocation_log.exists():
            raise AssertionError(
                "unsafe profile must not be invoked on the production path"
            )
    return 0


def main() -> int:
    if len(sys.argv) == 2:
        return _run_probe(sys.argv[1] == "--fault-injected")

    red_result = subprocess.run(
        [sys.executable, __file__, "--fault-injected"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if red_result.returncode == 0 or "unsafe profile must not be invoked" not in red_result.stderr:
        raise AssertionError(f"fault-injected control did not fail as expected: {red_result.stderr}")

    green_result = subprocess.run(
        [sys.executable, __file__, "--production"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if green_result.returncode != 0:
        raise AssertionError(f"production safety check failed: {green_result.stderr}")

    print(
        json.dumps(
            {
                "result": "PASS",
                "fault_injected_negative_control": {
                    "exit_code": red_result.returncode,
                    "expected_fail": "unsafe profile must not be invoked",
                },
                "production_safe_profile_check": {
                    "exit_code": green_result.returncode,
                    "stdout": green_result.stdout.strip(),
                },
                "scope": "actual SubprocessContentGenerator with a read_only-only generate profile",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
