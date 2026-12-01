"""从当前仓库启动隔离的 CLI/forge 与真实浏览器，复跑一个验收场景。"""

import argparse
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = Path(__file__).resolve().parent.relative_to(ROOT)


def replay(scenario: str) -> None:
    """按场景启动全新容器与浏览器，返回 CLI 和浏览器的真实退出状态。"""
    backend = {
        "rv-1": "rv1_cli_fixture.py",
        "rv-2": "rv2_monitor_backend.py",
        "rv-3": "rv3_recovery_probe.py",
    }[scenario]
    image = os.environ.get("KC_WORKFLOW_RV_IMAGE", "keda-workflow-rv:local")
    with tempfile.TemporaryDirectory(prefix="kc-workflow-rv-") as scratch:
        fixtures = Path(scratch, scenario.replace("-", ""))
        fixtures.mkdir()
        args = [
            "docker",
            "run",
            "-d",
            "-p",
            "127.0.0.1::8000",
            "-v",
            f"{ROOT}:/case:ro",
            "-v",
            f"{fixtures}:/browser-fixture",
            "--tmpfs",
            "/case/logs",
            "-w",
            "/case",
            "-e",
            "PYTHONPATH=/case/src",
        ]
        if scenario != "rv-3":
            console = Path(
                os.environ.get("KC_WORKFLOW_RV_CONSOLE", ROOT / "frontend-public/out")
            ).resolve()
            if not (console / "index.html").is_file():
                raise FileNotFoundError(
                    f"先从当前 frontend-public 构建 Console 静态导出：{console}"
                )
            static_pkg = Path(scratch, "static")
            (static_pkg / "console").mkdir(parents=True)
            shutil.copy2(ROOT / "src/backend/api/static/__init__.py", static_pkg)
            args += [
                "-v",
                f"{static_pkg}:/case/src/backend/api/static:ro",
                "-v",
                f"{console}:/case/src/backend/api/static/console:ro",
            ]
        container = subprocess.check_output(
            [*args, "--entrypoint", "python", image, str(SCRIPTS / backend)], text=True
        ).strip()
        try:
            if scenario != "rv-3":
                port = (
                    subprocess.check_output(["docker", "port", container, "8000/tcp"], text=True)
                    .strip()
                    .split(":")[-1]
                )
                base = f"http://127.0.0.1:{port}"
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    if (fixtures / "phase.json").is_file():
                        try:
                            with urlopen(base + "/api/auth/me", timeout=2) as reply:
                                if reply.status == 200:
                                    break
                        except (URLError, TimeoutError, ConnectionError):
                            pass
                    if (
                        subprocess.check_output(
                            ["docker", "inspect", "-f", "{{.State.Running}}", container], text=True
                        ).strip()
                        != "true"
                    ):
                        raise RuntimeError("fixture 在就绪前退出")
                    time.sleep(1)
                else:
                    raise TimeoutError("等待 Console 与 CLI 运行记录超时")
                env = {
                    **os.environ,
                    "KC_WORKFLOW_RV_DIR": scratch,
                    "KC_WORKFLOW_MONITOR_URL": base,
                    "PLAYWRIGHT_SKIP_STACK_BOOT": "1",
                    "PLAYWRIGHT_BASE_URL": base,
                    "PLAYWRIGHT_HEALTH_URL": base + "/api/auth/me",
                }
                package = ROOT / "tests/playwright-e2e"
                subprocess.run(
                    [
                        "node",
                        str(package / "node_modules/@playwright/test/cli.js"),
                        "test",
                        "tests/workflows/configurable-workflows.spec.ts",
                        "--project=chromium",
                        "--no-deps",
                        "--workers=1",
                        "--grep",
                        scenario,
                    ],
                    cwd=package,
                    env=env,
                    check=True,
                )
            result = subprocess.check_output(
                ["docker", "wait", container], text=True, timeout=420
            ).strip()
            if result != "0":
                raise RuntimeError(f"fixture 退出码 {result}")
            print(f"PASS {scenario}", flush=True)
        finally:
            subprocess.run(["docker", "logs", container], check=False)
            subprocess.run(
                ["docker", "rm", "-f", container], check=False, stdout=subprocess.DEVNULL
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["rv-1", "rv-2", "rv-3"])
    replay(parser.parse_args().scenario)
