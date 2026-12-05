#!/usr/bin/env python3
"""自终止地运行 RV-2 CLI、生产 Console 与浏览器验证。"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
CONSOLE_PORT = "18321"


def run_command(arguments: list[str], *, timeout: int = 180, env: dict[str, str] | None = None) -> str:
    """运行单条有限命令，失败时保留该命令的 stderr。"""
    result = subprocess.run(
        arguments,
        cwd=ROOT,
        env=env or os.environ.copy(),
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"{arguments!r} failed ({result.returncode}): {result.stderr[-1800:]}")
    return result.stdout


def main() -> int:
    """从隔离真实 CLI 场景启动生产 Console 并完成浏览器断言。"""
    uv = shutil.which("uv")
    node = shutil.which("node")
    if uv is None or node is None:
        raise RuntimeError("RV-2 requires uv and node.")

    run_command(
        [uv, "run", "--project", str(ROOT), "python", str(EVIDENCE / "scripts/rv2_loop_flow.py")],
        timeout=180,
    )
    setup_output = run_command(
        [uv, "run", "--project", str(ROOT), "python", str(EVIDENCE / "scripts/rv2_console_scene.py")],
        timeout=180,
    )
    setup = json.loads(setup_output[setup_output.index("{\n") :])
    console_env = {
        **os.environ,
        "HOME": str(setup["home"]),
        "KEDACODE_CONFIG": str(setup["config_path"]),
        "KEDACODE_NO_UPDATE_CHECK": "1",
        "LOG_DIR": str(Path(setup["home"]) / "logs"),
        "PLAYWRIGHT_BROWSERS_PATH": str(Path.home() / "Library/Caches/ms-playwright"),
        "UV_CACHE_DIR": "/private/tmp/kc-issue-510-uv-cache",
        "RV2_CONSOLE_PORT": CONSOLE_PORT,
    }
    console_log = Path(setup["home"]) / "rv2-console.log"
    console_log.parent.mkdir(parents=True, exist_ok=True)
    with console_log.open("w", encoding="utf-8") as log_file:
        console = subprocess.Popen(
            [uv, "run", "--project", str(ROOT), "kc", "console", "--port", CONSOLE_PORT, "--no-browser"],
            cwd=ROOT,
            env=console_env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                if console.poll() is not None:
                    raise RuntimeError(f"Console exited early: {console_log.read_text(encoding='utf-8')[-1600:]}")
                try:
                    with urlopen(f"http://127.0.0.1:{CONSOLE_PORT}/app/dashboard/", timeout=2) as response:
                        if response.status == 200:
                            break
                except (OSError, URLError):
                    time.sleep(0.5)
            else:
                raise TimeoutError(f"Production Console did not become ready: {console_log.read_text(encoding='utf-8')[-1600:]}")
            browser_output = run_command(
                [node, str(EVIDENCE / "scripts/rv2_console_browser.mjs")],
                timeout=120,
                env=console_env,
            )
        finally:
            try:
                os.killpg(console.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                console.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(console.pid, signal.SIGKILL)
                console.wait(timeout=5)

    print(json.dumps({"result": "PASS", "evidence": ["rv-2-loop.txt", "rv-2-console-setup.txt", "rv-2-console-browser.txt", "rv-2-loop-memory.png"], "console": "FastAPI production static route 200", "browser": json.loads(browser_output[browser_output.index("{\n") :])}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
