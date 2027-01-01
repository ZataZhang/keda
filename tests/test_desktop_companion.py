"""桌面 companion 的 launcher、origin 边界与 route 校验测试（PRD FR-4 / FR-6 / rv-2）。

系统子进程只在「真的起了什么进程」这一点上做替身记录（argv 是本测试要断言的
对象本身）；状态判定、工单递增、pidfile 复用与归属防护、锁粒度与 origin 校验
都走真实实现。
"""

from __future__ import annotations

import hashlib
import plistlib
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import backend.api.routes.agent_runner_console_runtime as runtime_routes
from backend.api import cli_update_check
import backend.engines.desktop_companion.helper as helper_module
import backend.engines.desktop_companion.installer as installer_module
import backend.engines.desktop_companion.launcher as launcher_module
from backend.api.routes.agent_runner_console_runtime import (
    _trusted_bound_origin,
    _trusted_console_origin,
)
from backend.core.shared.interfaces.desktop_companion import DesktopCompanionStatus
from backend.engines.desktop_companion.helper import validate_console_origin
from backend.engines.desktop_companion.launcher import (
    HELPER_MODULE,
    PywebviewCompanionLauncher,
)

CONSOLE_ORIGIN = "http://127.0.0.1:8313"


@pytest.mark.parametrize(
    ("download_error", "expected_message"),
    [
        (
            urllib.error.HTTPError("https://example.test/asset", 404, "missing", {}, None),
            "Release v1.2.3 does not contain app.dmg",
        ),
        (
            urllib.error.HTTPError("https://example.test/asset", 503, "unavailable", {}, None),
            "GitHub returned HTTP 503 while downloading app.dmg",
        ),
        (
            urllib.error.URLError("offline"),
            "Could not download app.dmg from GitHub: <urlopen error offline>",
        ),
    ],
)
def test_release_download_error_conversion(
    download_error: Exception, expected_message: str
) -> None:
    """Release 下载和校验共用一致的 HTTP 与网络错误提示。"""
    with pytest.raises(
        installer_module.DesktopCompanionInstallError, match=expected_message
    ) as exc:
        installer_module._raise_release_download_error(
            download_error,
            release_tag="v1.2.3",
            asset_name="app.dmg",
        )

    assert exc.value.__cause__ is download_error


class _FakeProcess:
    """记录 argv 的最小进程替身：``poll`` 结果由测试控制。"""

    def __init__(self, *, exit_code: int | None = None) -> None:
        self.args: list[str] = []
        self.pid = 424242
        self.returncode: int | None = exit_code
        self._exit_code = exit_code

    def poll(self) -> int | None:
        """返回退出码；``None`` 表示仍在运行。与真实 ``Popen`` 一样回填 ``returncode``。"""
        if self._exit_code is not None:
            self.returncode = self._exit_code
        return self._exit_code


def _launcher(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    process: _FakeProcess,
    *,
    console_session: str = "session-abc",
):
    """构造指向临时 pidfile、运行时可用的 launcher。"""

    def _fake_popen(args, **kwargs):
        process.args = list(args)
        return process

    monkeypatch.setattr(launcher_module, "desktop_runtime_available", lambda: True)
    monkeypatch.setattr(launcher_module.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(launcher_module, "_pid_is_alive", lambda pid: process.poll() is None)
    return PywebviewCompanionLauncher(
        pidfile_path=tmp_path / "companion.pid",
        console_session=console_session,
    )


def test_open_window_uses_fixed_argv_and_validated_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """窗口通过固定 argv 启动 helper，origin 只能是已校验的 loopback Console。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)

    snapshot = launcher.open_window(console_origin=CONSOLE_ORIGIN)

    assert process.args == [sys.executable, "-m", HELPER_MODULE, "--origin", CONSOLE_ORIGIN]
    assert snapshot.status is DesktopCompanionStatus.LAUNCHED
    assert snapshot.focus_ticket == 1
    pidfile_lines = (tmp_path / "companion.pid").read_text(encoding="utf-8").split("\n")
    assert pidfile_lines[0] == "424242"
    assert pidfile_lines[1] == f"-m {HELPER_MODULE}"
    # 第三行是归属会话：另一个 Console 进程据此认不出这是自己的窗口。
    assert pidfile_lines[2] == "session-abc"


def test_repeat_activation_focuses_instead_of_spawning_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重复点击聚焦既有窗口，不再起第二个进程（FR-6）。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)
    launcher.open_window(console_origin=CONSOLE_ORIGIN)
    spawn_argv = list(process.args)

    snapshot = launcher.open_window(console_origin=CONSOLE_ORIGIN)

    assert process.args == spawn_argv
    assert snapshot.status is DesktopCompanionStatus.FOCUSED
    assert snapshot.focus_ticket == 2
    assert snapshot.window_exists is True


def test_missing_runtime_reports_not_installed_without_spawning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """桌面运行时缺失时如实返回 not_installed，且不产生进程。"""
    calls: list[list[str]] = []
    monkeypatch.setattr(launcher_module, "desktop_runtime_available", lambda: False)
    monkeypatch.setattr(
        launcher_module.subprocess,
        "Popen",
        lambda args, **kwargs: calls.append(list(args)) or _FakeProcess(),
    )
    launcher = PywebviewCompanionLauncher(
        pidfile_path=tmp_path / "companion.pid", console_session="s"
    )

    snapshot = launcher.open_window(console_origin=CONSOLE_ORIGIN)

    assert snapshot.status is DesktopCompanionStatus.NOT_INSTALLED
    assert calls == []
    assert "uv sync" in snapshot.hint


def test_close_window_requests_exit_and_returns_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """关闭走工单而非 kill：helper 退出后状态回到 idle，正常退出不算失败。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)
    launcher.open_window(console_origin=CONSOLE_ORIGIN)

    process._exit_code = 0
    snapshot = launcher.close_window(wait_seconds=0.0)

    assert snapshot.close_ticket == 1
    assert snapshot.status is DesktopCompanionStatus.IDLE
    assert snapshot.window_exists is False


def test_helper_crash_is_observable_as_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """helper 异常退出（非零码）必须可见并带原因，不能静默变回「未开启」。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)
    launcher.open_window(console_origin=CONSOLE_ORIGIN)

    process._exit_code = 3
    snapshot = launcher.snapshot(console_origin=CONSOLE_ORIGIN)

    assert snapshot.status is DesktopCompanionStatus.FAILED
    assert "退出码 3" in (snapshot.detail or "")


def test_recycled_pid_is_never_mistaken_for_our_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pidfile 里的命令行标记不匹配时按「没有窗口」处理，不去接管别人的进程。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)
    pidfile = tmp_path / "companion.pid"
    pidfile.write_text("999999\n-sm something-else\n", encoding="utf-8")

    snapshot = launcher.open_window(console_origin=CONSOLE_ORIGIN)

    assert snapshot.status is DesktopCompanionStatus.LAUNCHED
    assert process.args == [sys.executable, "-m", HELPER_MODULE, "--origin", CONSOLE_ORIGIN]


def test_another_consoles_window_is_neither_claimed_nor_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pidfile 归别的 Console 会话：不能报「已聚焦」，也不能把别人的窗口关掉。

    工单写在各自 launcher 的内存计数里，本进程递增永远送不到对方 helper 的轮询；
    把它当自己的窗口会让按钮说谎，还会让第二个入口无法开出自己的小窗。
    """
    owner_process = _FakeProcess()
    owner = _launcher(tmp_path, monkeypatch, owner_process, console_session="session-owner")
    owner.open_window(console_origin=CONSOLE_ORIGIN)

    ours = _launcher(tmp_path, monkeypatch, owner_process, console_session="session-ours")
    snapshot = ours.open_window(console_origin=CONSOLE_ORIGIN)

    assert snapshot.status is DesktopCompanionStatus.LAUNCHED
    assert snapshot.window_exists is True
    # 对方那份 launcher 仍持有自己的句柄，不受影响。
    assert owner.snapshot(console_origin=CONSOLE_ORIGIN).status is (DesktopCompanionStatus.RUNNING)


def test_same_session_pidfile_counts_as_our_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """会话身份相符时，即使本进程没持有句柄也如实报告「窗口在」。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)
    (tmp_path / "companion.pid").write_text(
        f"999999\n-m {HELPER_MODULE}\nsession-abc\n", encoding="utf-8"
    )

    snapshot = launcher.snapshot(console_origin=CONSOLE_ORIGIN)

    assert snapshot.status is DesktopCompanionStatus.RUNNING
    assert snapshot.window_exists is True


def test_close_wait_does_not_block_the_status_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """关窗的有界等待不能占着锁：看板与 helper 的状态探针必须随时读得到。"""
    process = _FakeProcess()
    launcher = _launcher(tmp_path, monkeypatch, process)
    launcher.open_window(console_origin=CONSOLE_ORIGIN)

    probe_read_close_ticket: list[bool] = []

    def _probe() -> None:
        snapshot = launcher.snapshot(console_origin=CONSOLE_ORIGIN)
        probe_read_close_ticket.append(snapshot.close_ticket == 1)

    closer = threading.Thread(target=lambda: launcher.close_window(wait_seconds=1.0))
    closer.start()
    time.sleep(0.2)  # 让 closer 进入等待段（helper 仍在收尾）
    probe = threading.Thread(target=_probe)
    probe.start()
    probe_started = time.monotonic()
    probe.join(timeout=2.0)
    probe_elapsed = time.monotonic() - probe_started
    closer.join(timeout=3.0)

    assert probe_read_close_ticket == [True]
    assert probe_elapsed < 0.5, f"状态探针被 close_window 的等待阻塞 {probe_elapsed:.2f}s"


def _http_request(
    server: tuple[str, int],
    headers: list[tuple[str, str]],
) -> Request:
    """构造带 ``scope["server"]`` 的 http 请求，模拟真实 uvicorn 注入的绑定地址。"""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/agent-runner/console/desktop-companion/window",
        "headers": [(key.lower().encode(), value.encode()) for key, value in headers],
        "server": server,
    }
    return Request(scope)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("server", "headers"),
    [
        pytest.param(("127.0.0.1", 8313), [], id="missing-origin"),
        pytest.param(
            ("127.0.0.1", 8313),
            [("Origin", "http://evil.test:8313")],
            id="external-host",
        ),
        pytest.param(
            ("127.0.0.1", 8313),
            [("Origin", "https://127.0.0.1:8313")],
            id="wrong-scheme",
        ),
        pytest.param(
            ("127.0.0.1", 8313),
            [("Origin", "http://127.0.0.1:9999")],
            id="other-local-port",
        ),
        pytest.param(
            ("127.0.0.1", 8313),
            [("Origin", "http://127.0.0.1:8313/evil")],
            id="origin-with-path",
        ),
        pytest.param(
            ("127.0.0.1", 8313),
            [("Origin", "http://127.0.0.1:notaport")],
            id="origin-with-malformed-port",
        ),
        pytest.param(
            ("127.0.0.1", 8313),
            [("Origin", "http://127.0.0.1:99999")],
            id="origin-with-out-of-range-port",
        ),
        pytest.param(
            ("0.0.0.0", 8313),
            [("Origin", "http://0.0.0.0:8313")],
            id="non-loopback-bind",
        ),
    ],
)
def test_cross_origin_launch_requests_are_rejected(
    server: tuple[str, int], headers: list[tuple[str, str]]
) -> None:
    """跨源、缺 Origin、非回环绑定都必须拿不到启动系统窗口的能力。"""
    with pytest.raises(HTTPException) as excinfo:
        _trusted_console_origin(_http_request(server, headers))
    assert excinfo.value.status_code in {403, 503}


@pytest.mark.parametrize(
    ("server", "origin", "expected"),
    [
        pytest.param(
            ("127.0.0.1", 8313),
            "http://127.0.0.1:8313",
            "http://127.0.0.1:8313",
            id="loopback-ip",
        ),
        # 回环别名指向同一个 Console，判定同样放行；但窗口地址取绑定侧，
        # 不回显请求头里的 host。
        pytest.param(
            ("127.0.0.1", 8313),
            "http://localhost:8313",
            "http://127.0.0.1:8313",
            id="localhost-alias",
        ),
        pytest.param(
            ("127.0.0.1", 8313),
            "http://127.0.0.1:8313/",
            "http://127.0.0.1:8313",
            id="trailing-slash",
        ),
        # IPv6 字面量必须加方括号，否则拼出来的不是合法 URL，helper 只会连到一个
        # 解析不了的 origin。
        pytest.param(("::1", 8313), "http://[::1]:8313", "http://[::1]:8313", id="ipv6-loopback"),
    ],
)
def test_same_origin_launch_requests_are_accepted(
    server: tuple[str, int], origin: str, expected: str
) -> None:
    """同源 POST 通过校验，返回由实际绑定推出的 origin 供固定窗口加载。"""
    request = _http_request(server, [("Origin", origin)])
    assert _trusted_console_origin(request) == expected


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(
            [("Referer", "http://127.0.0.1:8313/app/companion/")],
            id="referer-only",
        ),
        pytest.param(
            [
                ("Origin", "null"),
                ("Referer", "http://127.0.0.1:8313/app/companion/"),
            ],
            id="null-origin-with-referer",
        ),
    ],
)
def test_webkit_same_origin_post_without_origin_header_is_accepted(
    headers: list[tuple[str, str]],
) -> None:
    """WebKit 同源 POST 可能不带 Origin：同源 Referer 必须能通过校验。"""
    request = _http_request(("127.0.0.1", 8313), headers)
    assert _trusted_console_origin(request) == "http://127.0.0.1:8313"


@pytest.mark.parametrize(
    "headers",
    [
        pytest.param(
            [("Referer", "http://evil.test:8313/app/companion/")],
            id="cross-origin-referer",
        ),
        pytest.param(
            [("Referer", "http://127.0.0.1:9999/app/companion/")],
            id="other-local-port-referer",
        ),
    ],
)
def test_cross_origin_referer_is_rejected(
    headers: list[tuple[str, str]],
) -> None:
    """缺少 Origin 时，跨源 Referer 仍然拿不到窗口操作能力。"""
    with pytest.raises(HTTPException) as excinfo:
        _trusted_console_origin(_http_request(("127.0.0.1", 8313), headers))
    assert excinfo.value.status_code == 403


def test_status_probe_reports_the_bound_origin_with_ipv6_brackets() -> None:
    """只读探针同样按绑定地址给 origin，IPv6 不会漏掉方括号。"""
    assert _trusted_bound_origin(_http_request(("::1", 8313), [])) == "http://[::1]:8313"
    assert _trusted_bound_origin(_http_request(("0.0.0.0", 8313), [])) == ""


def test_helper_only_loads_loopback_http_origins() -> None:
    """helper 自己再校验一次 argv：拒绝非回环、非 http 与带路径的 origin。"""
    assert validate_console_origin("http://127.0.0.1:8313") == "http://127.0.0.1:8313"
    for bad in (
        "https://127.0.0.1:8313",
        "http://evil.test:8313",
        "http://127.0.0.1:8313/app/companion/",
        "http://127.0.0.1:8313?x=1",
    ):
        with pytest.raises(ValueError):
            validate_console_origin(bad)


def test_close_ticket_destroys_the_window_before_the_loop_returns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """关窗工单必须真的销毁窗口：`func` 返回不等于 GUI 循环结束。

    pywebview 6 的 ``Window`` 只有 ``destroy()``，写 ``close()`` 会静默无效，
    桌面窗口永远关不掉——这条只能靠真实窗口发现，故在此钉住回归。
    """
    monkeypatch.setattr(helper_module, "POLL_INTERVAL_SECONDS", 0.0)
    statuses = iter(
        [
            {"console_session": "s", "focus_ticket": 0, "close_ticket": 0},
            {"console_session": "s", "focus_ticket": 0, "close_ticket": 1},
        ]
    )
    monkeypatch.setattr(
        helper_module, "fetch_companion_status", lambda origin, **kwargs: next(statuses)
    )

    class _Window:
        """只记录销毁动作的窗口替身。"""

        def __init__(self) -> None:
            self.destroyed = False

        def destroy(self) -> None:
            """pywebview 的关窗入口。"""
            self.destroyed = True

    window = _Window()
    controller = helper_module.CompanionController(
        origin=CONSOLE_ORIGIN,
        expected_session="s",
        window=window,
        companion_url=f"{CONSOLE_ORIGIN}/app/companion/",
    )
    controller.run()
    assert controller.stop_requested is True
    assert window.destroyed is True


def test_orphaned_helper_exits_without_waiting_for_a_ticket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Console 重启后旧窗口自行退出，同样要把退出落成真实关窗。"""
    monkeypatch.setattr(helper_module, "POLL_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(
        helper_module,
        "fetch_companion_status",
        lambda origin, **kwargs: {
            "console_session": "other-session",
            "focus_ticket": 0,
            "close_ticket": 0,
        },
    )

    class _Window:
        """只记录销毁动作的窗口替身。"""

        def __init__(self) -> None:
            self.destroyed = False

        def destroy(self) -> None:
            """pywebview 的关窗入口。"""
            self.destroyed = True

    window = _Window()
    controller = helper_module.CompanionController(
        origin=CONSOLE_ORIGIN,
        expected_session="s",
        window=window,
        companion_url=f"{CONSOLE_ORIGIN}/app/companion/",
    )
    controller.run()
    assert window.destroyed is True


def test_runtime_routes_are_registered_under_the_console_prefix() -> None:
    """端点路径与 helper 里写死的探针路径一致，否则窗口只会看到 404。"""
    paths = {route.path for route in runtime_routes.router.routes}
    assert paths == {
        "/agent-runner/console/runtime/tasks",
        "/agent-runner/console/runtime/evidence/video",
        "/agent-runner/console/runtime/evidence/page",
        "/agent-runner/console/runtime/evidence/file",
        "/agent-runner/console/desktop-companion/status",
        "/agent-runner/console/desktop-companion/window",
        "/agent-runner/console/desktop-companion/window/close",
        "/agent-runner/console/upgrade",
        "/agent-runner/console/source-update",
    }


def test_console_upgrade_refuses_windows_environment_rebuild(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """面板进程自己占着安装环境：Windows 上需重建环境的升级直接拒绝并给出手动命令。"""
    monkeypatch.setattr(cli_update_check, "os", SimpleNamespace(name="nt"))
    rebuild_plan = cli_update_check.UpgradeCommand(
        ("uv", "tool", "install", "kedacode@latest"), rebuilds_environment=True
    )
    monkeypatch.setattr(runtime_routes, "detect_upgrade_command", lambda: rebuild_plan)
    run_calls: list[object] = []
    monkeypatch.setattr(
        runtime_routes.subprocess, "run", lambda *args, **kwargs: run_calls.append(args)
    )
    request = _http_request(("127.0.0.1", 8313), [("Origin", CONSOLE_ORIGIN)])

    with pytest.raises(HTTPException) as excinfo:
        runtime_routes.upgrade_console_installation(request)

    assert excinfo.value.status_code == 409
    assert "uv tool install kedacode@latest" in str(excinfo.value.detail)
    assert run_calls == []


def test_install_disk_image_matches_canonical_mount_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """hdiutil 回报规范化挂载点后仍能认出卷：macOS 的 /var 是指向 /private/var 的软链。"""
    real_directory = tmp_path / "private-var"
    real_directory.mkdir()
    symlinked_directory = tmp_path / "var"
    symlinked_directory.symlink_to(real_directory, target_is_directory=True)
    disk_image_path = symlinked_directory / "app.dmg"
    disk_image_path.write_bytes(b"disk image")
    application_directory = tmp_path / "Applications"
    application_directory.mkdir()

    canonical_mount_path = real_directory / "mounted"
    executed_commands: list[list[str]] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        """替掉 hdiutil 与 ditto：只记录 argv，并按真实语义造出挂载内容。"""
        executed_commands.append(list(command))
        if command[1] == "attach":
            app_contents_path = canonical_mount_path / "KedaCode.app" / "Contents"
            app_contents_path.mkdir(parents=True)
            (app_contents_path / "Info.plist").write_bytes(
                plistlib.dumps(
                    {
                        "CFBundleIdentifier": "com.kedacode.desktop",
                        "CFBundleShortVersionString": "0.6.0",
                    }
                )
            )
            mount_metadata = {
                "system-entities": [
                    {"dev-entry": "/dev/disk9"},
                    {"dev-entry": "/dev/disk9s1", "mount-point": str(canonical_mount_path)},
                ]
            }
            return subprocess.CompletedProcess(command, 0, plistlib.dumps(mount_metadata), b"")
        if command[1] == "detach":
            return subprocess.CompletedProcess(command, 0, b"", b"")
        shutil.copytree(command[1], command[2])
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(installer_module.subprocess, "run", fake_run)

    installed_app_path = installer_module._install_disk_image(
        disk_image_path=disk_image_path,
        application_directory=application_directory,
        expected_version="0.6.0",
    )

    assert installed_app_path == application_directory / "KedaCode.app"
    assert (installed_app_path / "Contents" / "Info.plist").is_file()
    attach_command = executed_commands[0]
    assert Path(attach_command[attach_command.index("-mountpoint") + 1]) == canonical_mount_path
    assert executed_commands[-1][1] == "detach"
    assert executed_commands[-1][-1] == "/dev/disk9s1"


def _write_windows_release_assets(installer_path: Path) -> None:
    """写入测试用的安装包、校验和与证明。"""
    installer_bytes = b"installer"
    installer_path.write_bytes(installer_bytes)
    installer_path.with_name("SHA256SUMS").write_text(
        f"{hashlib.sha256(installer_bytes).hexdigest()}  {installer_path.name}\n",
        encoding="utf-8",
    )
    installer_path.with_suffix(".exe.sigstore.json").write_bytes(b"bundle")


def test_windows_install_downloads_setup_and_runs_silent_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows 安装路径：下载 x64 setup，用 /S 静默装进 Tauri 的 per-user 默认目录。"""
    monkeypatch.setattr(installer_module.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    install_directory = tmp_path / "KedaCode"
    executed_commands: list[list[str]] = []

    monkeypatch.setattr(installer_module.shutil, "which", lambda name: "/fake/gh")

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        """替掉 NSIS 安装：记录 argv，并按默认安装目录造出可执行文件。"""
        executed_commands.append(list(command))
        if command[1:3] == ["release", "download"]:
            asset_directory = Path(command[command.index("--dir") + 1])
            installer_path = asset_directory / "kedacode-desktop-windows-x64-setup.exe"
            _write_windows_release_assets(installer_path)
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "/fake/gh":
            return subprocess.CompletedProcess(command, 0, "", "")
        install_directory.mkdir(parents=True, exist_ok=True)
        (install_directory / "KedaCode.exe").write_bytes(b"executable")
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(installer_module.subprocess, "run", fake_run)
    monkeypatch.setattr(installer_module, "_windows_desktop_app_running", lambda: False)

    installed_path = installer_module.install_desktop_companion(version="0.7.0")

    assert installed_path == install_directory / "KedaCode.exe"
    download_arguments, verification_arguments, installer_arguments = executed_commands
    assert download_arguments[:6] == [
        "/fake/gh",
        "release",
        "download",
        "v0.7.0",
        "--repo",
        "ZataZhang/keda",
    ]
    assert download_arguments[8::2] == ["--pattern"] * 3
    assert download_arguments[9::2] == [
        "SHA256SUMS",
        "kedacode-desktop-windows-x64-setup.exe",
        "kedacode-desktop-windows-x64-setup.exe.sigstore.json",
    ]
    assert verification_arguments[:3] == ["/fake/gh", "attestation", "verify"]
    assert verification_arguments[verification_arguments.index("--source-ref") + 1] == (
        "refs/tags/v0.7.0"
    )
    assert verification_arguments[verification_arguments.index("--signer-workflow") + 1] == (
        "ZataZhang/keda/.github/workflows/release.yml"
    )
    assert installer_arguments[0].endswith("kedacode-desktop-windows-x64-setup.exe")
    assert installer_arguments[1:] == ["/S"]


def test_windows_download_falls_back_to_system_curl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """gh 未登录时，系统 curl 仍能下载同一 tag 的公开资产。"""
    system_directory = tmp_path / "System32"
    system_directory.mkdir()
    curl_path = system_directory / "curl.exe"
    curl_path.touch()
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    installer_path = tmp_path / "kedacode-desktop-windows-x64-setup.exe"
    downloaded_names: list[str] = []

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[0] == "/fake/gh":
            return subprocess.CompletedProcess(command, 1, "", "gh auth login")
        assert command[:2] == [str(curl_path), "--disable"]
        output_path = Path(command[command.index("--output") + 1])
        assert output_path.parent == tmp_path
        assert command[-1] == (
            f"https://github.com/ZataZhang/keda/releases/download/v0.8.0/{output_path.name}"
        )
        downloaded_names.append(output_path.name)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(installer_module.subprocess, "run", fake_run)

    installer_module._download_windows_release_assets("/fake/gh", "v0.8.0", installer_path)

    assert downloaded_names == [
        "SHA256SUMS",
        installer_path.name,
        f"{installer_path.name}.sigstore.json",
    ]


def test_windows_install_reports_installer_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """静默安装非零退出时转成安装错误，不谎报成功。"""
    monkeypatch.setattr(installer_module.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    monkeypatch.setattr(installer_module.shutil, "which", lambda name: "/fake/gh")
    monkeypatch.setattr(
        installer_module,
        "_download_windows_release_assets",
        lambda gh, tag, path: _write_windows_release_assets(path),
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        """模拟 NSIS 安装失败。"""
        if command[0] == "/fake/gh":
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 2, b"", b"installer failed")

    monkeypatch.setattr(installer_module.subprocess, "run", fake_run)
    monkeypatch.setattr(installer_module, "_windows_desktop_app_running", lambda: False)

    with pytest.raises(installer_module.DesktopCompanionInstallError, match="exit code 2"):
        installer_module.install_desktop_companion(version="0.7.0")


def test_windows_install_aborts_on_failed_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无效的来源证明不能触发 NSIS 执行。"""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(installer_module, "_windows_desktop_app_running", lambda: False)
    monkeypatch.setattr(installer_module.shutil, "which", lambda name: "/fake/gh")
    monkeypatch.setattr(
        installer_module,
        "_download_windows_release_assets",
        lambda gh, tag, path: _write_windows_release_assets(path),
    )

    def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        """仅允许证明验证命令执行。"""
        assert command[:3] == ["/fake/gh", "attestation", "verify"]
        return subprocess.CompletedProcess(command, 1, "", "invalid provenance")

    monkeypatch.setattr(installer_module.subprocess, "run", fake_run)

    with pytest.raises(installer_module.DesktopCompanionInstallError, match="invalid provenance"):
        installer_module._install_windows_app(version="0.7.1")


def test_windows_install_requires_the_running_app_to_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """App 还在运行时不启动安装程序，避免静默安装被 NSIS 弹窗卡住。"""
    monkeypatch.setattr(installer_module.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(installer_module, "_windows_desktop_app_running", lambda: True)
    download_calls: list[str] = []
    monkeypatch.setattr(
        installer_module,
        "_download_windows_release_assets",
        lambda gh, tag, path: download_calls.append(path.name),
    )

    with pytest.raises(installer_module.DesktopCompanionInstallError, match="KedaCode is running"):
        installer_module.install_desktop_companion(version="0.7.0")

    assert download_calls == []


def test_install_rejects_unsupported_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """Linux 等平台仍明确拒绝，而不是悄悄装错文件。"""
    monkeypatch.setattr(installer_module.sys, "platform", "linux")

    with pytest.raises(installer_module.DesktopCompanionInstallError, match="macOS and Windows"):
        installer_module.install_desktop_companion(version="0.7.0")


def test_windows_installed_detection_checks_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows 已安装判定看安装目录里的 KedaCode.exe。"""
    monkeypatch.setattr(installer_module.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    assert installer_module.is_desktop_companion_installed() is False

    installed_executable = tmp_path / "KedaCode" / "KedaCode.exe"
    installed_executable.parent.mkdir(parents=True)
    installed_executable.write_bytes(b"executable")

    assert installer_module.is_desktop_companion_installed() is True


def test_runtime_evidence_page_falls_back_to_worktree_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证阻塞时仍可从看板打开工作树中的证据。"""
    evidence_dir = tmp_path / ".kc-worktrees" / "issue-140" / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    evidence_log = evidence_dir / "validation.txt"
    evidence_log.write_text("validation blocked", encoding="utf-8")
    monkeypatch.setattr(runtime_routes, "_repository_paths", lambda: {"freshai": tmp_path})

    payload = runtime_routes.get_runtime_evidence_page(
        "freshai",
        140,
        "tasks/pending/optional-rag.md",
        options=runtime_routes.RuntimeEvidencePageOptions(allow_branch_fallback=False),
    )

    assert payload["status"] == "missing"
    assert "(validation.txt)" in payload["markdown"]
    assert "source=local-evidence" in payload["image_base"]
    response = runtime_routes.get_runtime_evidence_file(
        "freshai", 140, "validation.txt", source="local-evidence"
    )
    assert response.path == evidence_log
    assert response.headers["content-type"].startswith("text/plain")


def test_runtime_evidence_file_serves_local_review_attachment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """人审页的同目录 Markdown 附件通过取证端点以纯文本返回。"""
    evidence_dir = tmp_path / "tasks" / "evidence" / "issue-140"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "human-review.md").write_text("[报告](report.md)", encoding="utf-8")
    evidence_report = evidence_dir / "report.md"
    evidence_report.write_text("# 验证报告", encoding="utf-8")
    monkeypatch.setattr(runtime_routes, "_repository_paths", lambda: {"freshai": tmp_path})

    response = runtime_routes.get_runtime_evidence_file("freshai", 140, "report.md")

    assert response.path == evidence_report
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("origin", ["https://example.org", "http://localhost:9999", "null"])
def test_source_update_requires_same_origin(origin: str) -> None:
    """外部网页及其他端口不能触发构建或重启。"""
    request = _http_request(("127.0.0.1", 8313), [("Origin", origin)])
    with pytest.raises(HTTPException) as rejection:
        runtime_routes.update_console_source(request, "new", True)
    assert rejection.value.status_code == 403


@pytest.mark.parametrize("source", [None, {"startup_commit": "old", "checkout_commit": "other"}])
def test_source_update_rejects_missing_or_changed_checkout(monkeypatch, source) -> None:
    """发行版和已经变化的工作树都不执行更新。"""
    monkeypatch.setattr(
        runtime_routes.console_source_version, "read_console_source_version", lambda: source
    )
    request = _http_request(("127.0.0.1", 8313), [("Origin", CONSOLE_ORIGIN)])
    with pytest.raises(HTTPException) as rejection:
        runtime_routes.update_console_source(request, "new", True)
    assert rejection.value.status_code == 409


@pytest.mark.parametrize(
    ("startup", "rebuild", "supported", "expected"),
    [("new", True, True, "none"), ("old", False, True, "auto"), ("old", True, False, "manual")],
)
def test_source_update_only_restarts_stale_console(
    monkeypatch, startup, rebuild, supported, expected
) -> None:
    """前端重建、当前实例重启和手动重启分别走对应路径。"""
    calls = []
    source = runtime_routes.console_source_version
    restart = runtime_routes.console_restart
    monkeypatch.setattr(
        source,
        "read_console_source_version",
        lambda: {"startup_commit": startup, "checkout_commit": "new"},
    )
    monkeypatch.setattr(source, "rebuild_console_assets", calls.append)
    monkeypatch.setattr(restart, "can_restart", lambda: supported)
    monkeypatch.setattr(restart, "request_restart", lambda: calls.append("restart"))
    request = _http_request(("127.0.0.1", 8313), [("Origin", CONSOLE_ORIGIN)])
    assert runtime_routes.update_console_source(request, "new", rebuild) == {"restart": expected}
    assert calls == (["new"] if rebuild else []) + (["restart"] if expected == "auto" else [])


def test_source_update_failure_allows_retry(monkeypatch) -> None:
    """构建失败保留当前服务并释放升级锁。"""
    source = runtime_routes.console_source_version
    monkeypatch.setattr(
        source,
        "read_console_source_version",
        lambda: {"startup_commit": "old", "checkout_commit": "new"},
    )

    def fail_build(commit: str) -> None:
        raise RuntimeError("构建失败")

    monkeypatch.setattr(source, "rebuild_console_assets", fail_build)
    request = _http_request(("127.0.0.1", 8313), [("Origin", CONSOLE_ORIGIN)])
    for _ in range(2):
        with pytest.raises(HTTPException) as rejection:
            runtime_routes.update_console_source(request, "new", True)
        assert rejection.value.status_code == 502


@pytest.mark.parametrize("exit_code", [0, 1])
def test_source_build_uses_editable_root_and_runner_result(
    monkeypatch, tmp_path, exit_code
) -> None:
    """构建使用进程执行器的实际结果类型，且固定在可编辑安装根目录。"""
    from backend.core.shared.models.agent_runner_execution import CommandResult

    source = runtime_routes.console_source_version
    monkeypatch.setattr(source, "_SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(source, "_read_checkout_commit", lambda root: "new")

    def run_build(command, *, cwd, check, timeout):
        assert command == ["just", "console-sync"]
        assert cwd == tmp_path and not check and timeout > 0
        return CommandResult(tuple(command), exit_code, "", "")

    monkeypatch.setattr(source, "create_process_runner", lambda: SimpleNamespace(run=run_build))
    if exit_code:
        with pytest.raises(RuntimeError, match="构建失败"):
            source.rebuild_console_assets("new")
    else:
        source.rebuild_console_assets("new")
