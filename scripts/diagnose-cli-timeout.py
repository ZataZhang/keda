"""诊断隔离 CLI 的输出与进程退出时间；不作为验收或放宽其超时。"""

from __future__ import annotations

import json
import multiprocessing
import os
import selectors
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from tests.support.coordinated_merge_scenario import KC, CoordinatedScenario  # noqa: E402
from tests.test_coordinated_authority_cli import _serve_registered_product  # noqa: E402


def main() -> None:
    """只运行独立临时仓库和托管网络替身，记录时间及请求数量。"""
    with tempfile.TemporaryDirectory(dir=ROOT / ".agent-runner/test-tmp") as temporary:
        root = Path(temporary)
        scenario = CoordinatedScenario(root)
        original_port = scenario.server.server_port
        scenario.close()
        config = root / "config.toml"
        content = config.read_text(encoding="utf-8")
        for name in ("alpha", "beta", "gamma"):
            marker = f"[agent_runner.repositories.{name}]\n"
            content = content.replace(marker, marker + f'github_repo = "example/{name}"\n')
        config.write_text(content, encoding="utf-8")
        config.chmod(0o600)
        context = multiprocessing.get_context("spawn")
        port_queue = context.Queue()
        server = context.Process(target=_serve_registered_product, args=(str(root), port_queue))
        server.start()
        client = None
        try:
            port = port_queue.get(timeout=20)
            config.write_text(
                content.replace(f"http://127.0.0.1:{original_port}", f"http://127.0.0.1:{port}"),
                encoding="utf-8",
            )
            scenario.environment["FIXTURE_COORD_TOKEN"] = "fixture-client-" + "c" * 32
            started = time.monotonic()
            client = subprocess.Popen(
                [str(KC), "pr", "coordinate", "plan", "--file", str(scenario.plan), "--save", "--json"],
                cwd=root,
                env=scenario.environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            selector = selectors.DefaultSelector()
            for stream in (client.stdout, client.stderr):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_READ)
            stdout = bytearray()
            complete = None
            at_limit = None
            while selector.get_map() and time.monotonic() - started < 55:
                elapsed = time.monotonic() - started
                if elapsed >= 30 and at_limit is None:
                    requests = root / "gh-requests.jsonl"
                    count = len(requests.read_text(encoding="utf-8").splitlines()) if requests.exists() else 0
                    at_limit = (round(elapsed, 2), client.poll(), count, complete is not None)
                for key, _ in selector.select(timeout=0.2):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    elif key.fileobj is client.stdout:
                        stdout.extend(chunk)
                        if complete is None:
                            try:
                                json.loads(stdout)
                            except (ValueError, UnicodeDecodeError):
                                pass
                            else:
                                complete = round(time.monotonic() - started, 2)
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=5)
            elapsed = round(time.monotonic() - started, 2)
            print(f"json_complete_seconds={complete}")
            print(f"at_original_30_second_limit={at_limit}")
            print(f"process_exit_seconds={elapsed} returncode={client.returncode}")
            print("diagnostic only; no test timeout or acceptance result changed")
            selector.close()
        finally:
            if client is not None and client.poll() is None:
                client.kill()
                client.wait(timeout=5)
            if server.is_alive():
                server.terminate()
            server.join(timeout=10)
            port_queue.close()


if __name__ == "__main__":
    main()
