#!/usr/bin/env python3
"""通过当前 kc Runner 与 Chromium 验证 kc browser 文件上传。"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

from backend.infrastructure.browser_host import browser_host_session
from backend.infrastructure.child_env import AGENT_BROWSER_ENV, build_e2e_child_env

WORKTREE_PATH = Path(__file__).resolve().parents[4]
EVIDENCE_PATH = WORKTREE_PATH / "tasks/evidence/issue-466"
SCRIPT_PATH = EVIDENCE_PATH / "scripts"

SINGLE_CONTENT = "ISSUE-466-SINGLE-CONTENT"
FIRST_MULTI_CONTENT = "ISSUE-466-MULTI-CONTENT-A"
SECOND_MULTI_CONTENT = "ISSUE-466-MULTI-CONTENT-B"
_RUN_DEADLINE = 0.0

_PAGE_HTML = """<!doctype html>
<html lang="en">
  <head><meta charset="utf-8"><title>kc upload validation</title></head>
  <body>
    <h1>kc browser upload validation</h1>
    <button type="button" onclick="document.querySelector('#single').click()">Select single file</button>
    <button type="button" onclick="document.querySelector('#multiple').click()">Select multiple files</button>
    <input id="single" type="file" hidden>
    <input id="multiple" type="file" multiple hidden>
    <pre id="result">Waiting for a file.</pre>
    <script>
      for (const input of document.querySelectorAll('input[type=file]')) {
        input.addEventListener('change', async () => {
          const files = await Promise.all(Array.from(input.files, async (file) => ({
            name: file.name,
            content: await file.text(),
          })));
          document.querySelector('#result').textContent = JSON.stringify(files);
          await fetch('/capture', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(files),
          });
        });
      }
    </script>
  </body>
</html>"""


def browser_command_environment() -> dict[str, str]:
    """为真实 kc CLI 保留 Runner 浏览器通道并过滤其他密钥。"""
    command_environment = build_e2e_child_env()
    command_environment["PATH"] = os.pathsep.join(
        [str(WORKTREE_PATH / ".venv/bin"), command_environment.get("PATH", "")]
    )
    session_environment = AGENT_BROWSER_ENV.get() or {}
    for environment_name in ("KC_BROWSER_URL", "KC_BROWSER_TOKEN"):
        environment_value = session_environment.get(environment_name) or os.environ.get(
            environment_name
        )
        if not environment_value:
            raise RuntimeError(
                "The current Runner did not provide its browser session environment."
            )
        command_environment[environment_name] = environment_value
    return command_environment


class UploadPageHandler(BaseHTTPRequestHandler):
    """为 Chromium 提供本地上传页面并记录页面实际读取的文件内容。"""

    def do_GET(self) -> None:
        """提供页面或新请求读取的上传结果。"""
        if self.path == "/received":
            response_body = json.dumps(self.server.received_files).encode("utf-8")
            content_type = "application/json"
        else:
            response_body = _PAGE_HTML.encode("utf-8")
            content_type = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        self.wfile.write(response_body)

    def do_POST(self) -> None:
        """保存页面通过真实文件选择请求读到的文件名与正文。"""
        if self.path != "/capture":
            self.send_error(404)
            return
        content_length = int(self.headers.get("Content-Length", "0"))
        received_files = json.loads(self.rfile.read(content_length))
        self.server.received_files.append(received_files)
        self.send_response(204)
        self.end_headers()

    def log_message(self, _format: str, *_args: object) -> None:
        """不记录浏览器上传正文到服务日志。"""


def run_kc_browser(browser_arguments: list[str], *, expected_exit_code: int = 0) -> str:
    """通过工作树已安装的 kc CLI 执行一个独立浏览器命令并断言退出码。"""
    remaining_seconds = _RUN_DEADLINE - time.monotonic()
    if remaining_seconds <= 0:
        raise TimeoutError("The realistic validation reached its 260-second deadline.")
    command_arguments = ["kc", "browser", *browser_arguments]
    command_environment = browser_command_environment()
    completed = subprocess.run(
        command_arguments,
        cwd=WORKTREE_PATH,
        env=command_environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=min(90, remaining_seconds),
        check=False,
    )
    combined_output = completed.stdout + completed.stderr
    print(f"COMMAND: {shlex.join(command_arguments)}")
    print(f"EXIT_CODE: {completed.returncode}")
    if completed.stdout:
        print("STDOUT:")
        print(completed.stdout.rstrip())
    if completed.stderr:
        print("STDERR:")
        print(completed.stderr.rstrip())
    if completed.returncode != expected_exit_code:
        raise AssertionError(
            f"kc browser returned {completed.returncode}; expected {expected_exit_code}."
        )
    return combined_output


def run_kc_help() -> None:
    """断言当前工作树的真实 CLI help 列出 upload 动作。"""
    remaining_seconds = _RUN_DEADLINE - time.monotonic()
    if remaining_seconds <= 0:
        raise TimeoutError("The realistic validation reached its 260-second deadline.")
    command_environment = browser_command_environment()
    completed = subprocess.run(
        ["kc", "browser", "--help"],
        cwd=WORKTREE_PATH,
        env=command_environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=min(30, remaining_seconds),
        check=False,
    )
    print("COMMAND: kc browser --help")
    print(f"EXIT_CODE: {completed.returncode}")
    print(completed.stdout.rstrip())
    if completed.stderr:
        print(completed.stderr.rstrip())
    if completed.returncode != 0 or "upload" not in completed.stdout:
        raise AssertionError("The real kc browser help did not expose upload.")


def button_reference(snapshot_text: str, label: str) -> str:
    """从 Chromium accessibility snapshot 读取指定按钮的元素引用。"""
    reference_match = re.search(
        rf'button\s+"{re.escape(label)}"[^\n]*\[ref=([^\]]+)\]', snapshot_text
    )
    if reference_match is None:
        raise AssertionError(f"Snapshot did not contain button {label!r} with a reference.")
    return reference_match.group(1)


def received_files(server: ThreadingHTTPServer) -> list[list[dict[str, str]]]:
    """通过新的 HTTP 请求读取页面已提交的上传结果。"""
    received_url = f"http://127.0.0.1:{server.server_port}/received"
    with urlopen(received_url, timeout=2) as response:
        return json.load(response)


def wait_for_received_files(
    server: ThreadingHTTPServer, expected_files: list[dict[str, str]]
) -> None:
    """轮询本地消费者端点，确认页面读取的文件名与内容已到达。"""
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        received_uploads = received_files(server)
        if received_uploads and received_uploads[-1] == expected_files:
            print(f"FRESH_HTTP_PROBE: {json.dumps(received_uploads[-1], ensure_ascii=False)}")
            return
        time.sleep(0.05)
    raise AssertionError(f"The page did not submit expected files: {expected_files!r}")


def expect_no_received_files(server: ThreadingHTTPServer) -> None:
    """断言失败的 chooser 请求没有触发页面上传。"""
    if received_files(server):
        raise AssertionError(f"A rejected request reached the page: {received_files(server)!r}")
    print("FRESH_HTTP_PROBE: []")


def expect_file_chooser_error(output_text: str) -> None:
    """验证失效或不存在的文件选择请求返回明确错误。"""
    normalized_output = output_text.lower()
    if not any(
        error_phrase in normalized_output
        for error_phrase in ("file chooser", "related modal state")
    ):
        raise AssertionError("The failed upload did not explain that no file chooser is active.")


def run_validation_item() -> None:
    """运行真实浏览器正例与负控；任何 oracle 不符均以非零退出。"""
    global _RUN_DEADLINE
    _RUN_DEADLINE = time.monotonic() + 260
    print("[Item 1] kc browser upload via real Runner and Chromium; local test page")
    print(
        "VALIDATION_LEVEL: BrowserHost session -> real kc CLI -> playwright-cli 0.1.20 "
        "-> Chromium -> local HTTP page"
    )
    run_kc_help()

    with (
        tempfile.TemporaryDirectory(prefix="issue-466-", dir=SCRIPT_PATH) as temp_directory,
        tempfile.TemporaryDirectory(
            prefix="--issue-466-option-", dir=WORKTREE_PATH
        ) as option_directory,
    ):
        fixture_directory = Path(temp_directory)
        single_file_path = fixture_directory / "single.txt"
        first_multi_file_path = fixture_directory / "multi-a.txt"
        second_multi_file_path = fixture_directory / "multi-b.txt"
        option_like_file_path = Path(option_directory) / "--literal-name.txt"
        single_file_path.write_text(SINGLE_CONTENT, encoding="utf-8")
        first_multi_file_path.write_text(FIRST_MULTI_CONTENT, encoding="utf-8")
        second_multi_file_path.write_text(SECOND_MULTI_CONTENT, encoding="utf-8")
        option_like_file_path.write_text("ISSUE-466-OPTION-SAFE", encoding="utf-8")
        outside_file_path = Path("/dev/null")
        relative_single_path = single_file_path.relative_to(WORKTREE_PATH).as_posix()
        relative_first_multi_path = first_multi_file_path.relative_to(WORKTREE_PATH).as_posix()
        relative_second_multi_path = second_multi_file_path.relative_to(WORKTREE_PATH).as_posix()
        relative_option_like_path = option_like_file_path.relative_to(WORKTREE_PATH).as_posix()
        escape_symlink_path = fixture_directory / "escape.txt"
        escape_symlink_path.symlink_to(outside_file_path)

        browser_server = ThreadingHTTPServer(("127.0.0.1", 0), UploadPageHandler)
        browser_server.received_files = []
        browser_server.daemon_threads = True
        server_thread = threading.Thread(target=browser_server.serve_forever, daemon=True)
        server_thread.start()
        page_url = f"http://127.0.0.1:{browser_server.server_port}/"
        print(f"LOCAL_PAGE: {page_url}")

        try:
            run_kc_browser(["open", page_url])
            initial_snapshot = run_kc_browser(["snapshot"])
            single_button_ref = button_reference(initial_snapshot, "Select single file")
            multiple_button_ref = button_reference(initial_snapshot, "Select multiple files")
            print(f"SNAPSHOT_BUTTON_REF_SINGLE: {single_button_ref}")
            print(f"SNAPSHOT_BUTTON_REF_MULTIPLE: {multiple_button_ref}")

            print("NEGATIVE_CONTROL: upload without clicking a file picker")
            no_chooser_output = run_kc_browser(
                ["upload", relative_single_path], expected_exit_code=1
            )
            expect_file_chooser_error(no_chooser_output)
            expect_no_received_files(browser_server)

            invalid_upload_cases = [
                (
                    "missing file",
                    (fixture_directory / "missing.txt").relative_to(WORKTREE_PATH),
                    "does not exist",
                ),
                ("directory", SCRIPT_PATH, "regular file"),
                ("absolute outside path", outside_file_path, "inside this worktree"),
                ("symlink escape", escape_symlink_path, "inside this worktree"),
            ]
            for case_name, invalid_path, expected_error in invalid_upload_cases:
                print(f"NEGATIVE_CONTROL: reject {case_name} before Playwright CLI dispatch")
                invalid_output = run_kc_browser(["upload", str(invalid_path)], expected_exit_code=1)
                if expected_error not in invalid_output.lower():
                    raise AssertionError(
                        f"The host did not report {expected_error!r} for {case_name}."
                    )

            print("GREEN: independent click command followed by single-file upload command")
            run_kc_browser(["click", single_button_ref])
            run_kc_browser(["upload", relative_single_path])
            wait_for_received_files(
                browser_server,
                [{"name": "single.txt", "content": SINGLE_CONTENT}],
            )

            print("GREEN: leading-dash path is isolated from CLI options")
            run_kc_browser(["goto", page_url])
            option_snapshot = run_kc_browser(["snapshot"])
            option_button_ref = button_reference(option_snapshot, "Select single file")
            run_kc_browser(["click", option_button_ref])
            run_kc_browser(["upload", relative_option_like_path])
            wait_for_received_files(
                browser_server,
                [{"name": "--literal-name.txt", "content": "ISSUE-466-OPTION-SAFE"}],
            )

            print("NEGATIVE_CONTROL: reject multiple files for the single-file chooser")
            browser_server.received_files.clear()
            run_kc_browser(["goto", page_url])
            single_snapshot = run_kc_browser(["snapshot"])
            single_button_ref = button_reference(single_snapshot, "Select single file")
            run_kc_browser(["click", single_button_ref])
            single_multiple_output = run_kc_browser(
                ["upload", relative_first_multi_path, relative_second_multi_path],
                expected_exit_code=1,
            )
            if not any(
                word in single_multiple_output.lower()
                for word in ("single", "multiple", "multiple files")
            ):
                raise AssertionError("The single-file chooser failure was not explicit.")
            expect_no_received_files(browser_server)

            print("GREEN: independent click command followed by multi-file upload command")
            run_kc_browser(["goto", page_url])
            multiple_snapshot = run_kc_browser(["snapshot"])
            multiple_button_ref = button_reference(multiple_snapshot, "Select multiple files")
            run_kc_browser(["click", multiple_button_ref])
            run_kc_browser(["upload", relative_first_multi_path, relative_second_multi_path])
            wait_for_received_files(
                browser_server,
                [
                    {"name": "multi-a.txt", "content": FIRST_MULTI_CONTENT},
                    {"name": "multi-b.txt", "content": SECOND_MULTI_CONTENT},
                ],
            )

            print("NEGATIVE_CONTROL: upload from a different selected tab")
            browser_server.received_files.clear()
            run_kc_browser(["goto", page_url])
            tab_one_snapshot = run_kc_browser(["snapshot"])
            tab_one_button_ref = button_reference(tab_one_snapshot, "Select multiple files")
            run_kc_browser(["click", tab_one_button_ref])
            run_kc_browser(["tab-new", page_url])
            tab_isolation_output = run_kc_browser(
                ["upload", relative_single_path], expected_exit_code=1
            )
            expect_file_chooser_error(tab_isolation_output)
            expect_no_received_files(browser_server)

            print("NEGATIVE_CONTROL: upload after navigation invalidates the old chooser")
            run_kc_browser(["tab-new", page_url])
            stale_snapshot = run_kc_browser(["snapshot"])
            stale_button_ref = button_reference(stale_snapshot, "Select single file")
            run_kc_browser(["click", stale_button_ref])
            run_kc_browser(["goto", page_url + "after-navigation"])
            stale_request_output = run_kc_browser(
                ["upload", relative_single_path], expected_exit_code=1
            )
            expect_file_chooser_error(stale_request_output)
            expect_no_received_files(browser_server)

            print(
                "RESULT: PASS — separate kc click/upload commands, single/multiple files, "
                "path boundaries, stale chooser and tab isolation"
            )
            run_kc_browser(["close"])
        finally:
            browser_server.shutdown()
            browser_server.server_close()
            server_thread.join(timeout=3)
        print("LOCAL_SERVER: stopped")


def main() -> None:
    """复用当前 Runner 通道；复跑无通道时启动真实本地 BrowserHost。"""
    if os.environ.get("KC_BROWSER_URL") and os.environ.get("KC_BROWSER_TOKEN"):
        run_validation_item()
        return

    previous_home = os.environ.get("HOME")
    with tempfile.TemporaryDirectory(
        prefix="issue-466-runner-home-",
        dir=SCRIPT_PATH,
    ) as runner_home:
        if previous_home is not None:
            installed_browser_cache = Path(previous_home) / "Library" / "Caches" / "ms-playwright"
            if installed_browser_cache.is_dir():
                temporary_browser_cache = Path(runner_home) / "Library" / "Caches" / "ms-playwright"
                temporary_browser_cache.parent.mkdir(parents=True, exist_ok=True)
                temporary_browser_cache.symlink_to(
                    installed_browser_cache, target_is_directory=True
                )
        os.environ["HOME"] = runner_home
        try:
            with browser_host_session(WORKTREE_PATH):
                run_validation_item()
        finally:
            if previous_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = previous_home


if __name__ == "__main__":
    runner_session_available = bool(
        os.environ.get("KC_BROWSER_URL") and os.environ.get("KC_BROWSER_TOKEN")
    )
    run_mode = (
        "REAL_RUNNER_SESSION"
        if runner_session_available
        else "STANDALONE_REEXEC_WITH_LOCAL_BROWSER_HOST"
    )
    output_capture = io.StringIO()
    try:
        with contextlib.redirect_stdout(output_capture), contextlib.redirect_stderr(output_capture):
            main()
    except BaseException as validation_error:
        captured_output = output_capture.getvalue()
        safe_output_lines = [
            line
            for line in captured_output.splitlines()
            if "E2E child env whitelist dropped credential-like vars:" not in line
        ]
        error_line = f"VALIDATION_ERROR: {type(validation_error).__name__}: {validation_error}"
        evidence_file = EVIDENCE_PATH / "rv-1-browser-file-upload.txt"
        run_record = (
            f"RUN_MODE: {run_mode}\n"
            "ITEM 1 — INCOMPLETE RUN; NOT PASS\n\n"
            + "\n".join(safe_output_lines)
            + f"\n\n{error_line}\nVALIDATION_EXIT: nonzero.\n"
        )
        existing_evidence = (
            evidence_file.read_text(encoding="utf-8")
            if not runner_session_available and evidence_file.is_file()
            else ""
        )
        evidence_file.write_text(
            existing_evidence.rstrip() + ("\n\n" if existing_evidence else "") + run_record,
            encoding="utf-8",
        )
        sys.stderr.write("\n".join([*safe_output_lines, error_line]) + "\n")
        raise
    evidence_file = EVIDENCE_PATH / "rv-1-browser-file-upload.txt"
    run_record = f"RUN_MODE: {run_mode}\n" + output_capture.getvalue()
    existing_evidence = (
        evidence_file.read_text(encoding="utf-8")
        if not runner_session_available and evidence_file.is_file()
        else ""
    )
    evidence_file.write_text(
        existing_evidence.rstrip() + ("\n\n" if existing_evidence else "") + run_record,
        encoding="utf-8",
    )
    sys.stdout.write(output_capture.getvalue())
