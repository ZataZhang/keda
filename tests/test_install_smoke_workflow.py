"""install-smoke 工作流里安装分档和 console 探活步骤的行为契约测试。

这些探活步骤都在后台拉起 `kc console`，然后轮询健康检查端点。后台进程会继承
步骤的 stdout 管道：如果步骤结束时不回收它，runner 必须等管道关闭才认为步骤
结束，于是「面板起得来」也会把 job 拖到超时——而超时/取消的 job 结论是
`cancelled` 且日志一律不落盘，等于把一次成功的验证变成不可诊断的失败。

本测试直接把工作流 YAML 里的真实脚本抽出来，配上桩 `kc` / `curl` 执行，
断言脚本既快速结束、又确实回收了后台进程，而不是只做字符串匹配。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
import yaml

from tests.support.agent_runner import create_commit, init_git_repo, run_git

WORKFLOW_PATH = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "install-smoke.yml"
PROBE_STEP_NAME = "Probe the installed console"
PROBE_LINGER_SECONDS = 30

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or os.name != "posix",
    reason="探活脚本是 bash + POSIX 进程语义，仅在类 Unix 环境执行",
)


def _load_probe_script() -> str:
    """取出 stock-python 档探活步骤的真实 shell 脚本。"""
    workflow_document = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow_document["jobs"]["stock-python"]["steps"]
    probe_steps = [step for step in steps if step.get("name") == PROBE_STEP_NAME]
    assert len(probe_steps) == 1, f"stock-python 档应当恰有一个 {PROBE_STEP_NAME!r} 步骤"
    return probe_steps[0]["run"]


def _write_stub(bin_dir: Path, name: str, body: str) -> None:
    """在桩目录里放一个可执行脚本。"""
    stub_path = bin_dir / name
    stub_path.write_text(body, encoding="utf-8")
    stub_path.chmod(0o755)


def _process_is_alive(process_id: int) -> bool:
    """判断进程是否仍然存在（不发送实际信号）。"""
    try:
        os.kill(process_id, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_until_gone(process_id: int, timeout_seconds: float = 5.0) -> bool:
    """在有界时间内等待进程消失，返回最终是否消失。"""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not _process_is_alive(process_id):
            return True
        time.sleep(0.05)
    return not _process_is_alive(process_id)


def test_console_probe_reaps_background_process(tmp_path: Path) -> None:
    """探活步骤必须在结束时回收后台 console，否则 runner 会一直等 stdout 关闭。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pid_file = tmp_path / "console.pid"

    # 桩 kc：`--version` 正常返回；`console` 记录自身 pid 后用 exec 变成长时间
    # 存活、且持续占用 stdout 的进程，模拟真实的 `kc console` 服务。
    _write_stub(
        bin_dir,
        "kc",
        "\n".join(
            [
                "#!/usr/bin/env bash",
                'if [ "${1:-}" = "--version" ]; then',
                '  echo "kc 0.0.0"',
                "  exit 0",
                "fi",
                'echo $$ > "${KEDA_PROBE_PID_FILE}"',
                f"exec sleep {PROBE_LINGER_SECONDS}",
                "",
            ]
        ),
    )
    # 只有后台进程写出 PID 且仍存活时才报告就绪，避免 EXIT trap 抢在它启动前执行。
    _write_stub(
        bin_dir,
        "curl",
        "#!/usr/bin/env bash\n"
        '[[ -s "$KEDA_PROBE_PID_FILE" ]] && read -r pid < "$KEDA_PROBE_PID_FILE" && kill -0 "$pid"\n',
    )

    environment = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "KEDA_PROBE_PID_FILE": str(pid_file),
    }

    try:
        probe_result = subprocess.run(
            ["bash", "-c", _load_probe_script()],
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=PROBE_LINGER_SECONDS / 2,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(
            "console 探活步骤在后台进程存活期间没有结束："
            "后台 kc console 未被回收，runner 会一直等待 stdout 关闭直到 job 超时。"
        )

    assert probe_result.returncode == 0, probe_result.stdout + probe_result.stderr
    assert "console reachable" in probe_result.stdout

    console_pid = int(pid_file.read_text(encoding="utf-8").strip())
    console_reaped = _wait_until_gone(console_pid)
    # 兜底清理必须放在断言之前：断言失败恰恰是子进程还活着的时候，把清理写在
    # 断言之后会让这条路径永远执行不到，反过来给测试自己留下孤儿进程。
    if not console_reaped:
        os.kill(console_pid, signal.SIGKILL)
    orphan_message = f"后台 console 进程 {console_pid} 结束后仍然存活：缺少 EXIT trap 回收"
    assert console_reaped, orphan_message


def test_install_scope_requires_known_changes_and_a_readable_base(tmp_path: Path) -> None:
    """执行真实分档脚本，覆盖 PR、推送、定时运行和跨目录重命名。"""
    workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["build-wheel"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "scope")
    repo = init_git_repo(tmp_path / "repo")
    output = tmp_path / "outputs"

    def coverage(base_sha: str, event: str = "push", ref: str = "refs/heads/main") -> str:
        output.write_text("", encoding="utf-8")
        subprocess.run(
            ["bash", "-e", "-c", script],
            cwd=repo,
            check=True,
            env={
                **os.environ,
                "BASE_SHA": base_sha,
                "GITHUB_EVENT_NAME": event,
                "GITHUB_REF": ref,
                "GITHUB_OUTPUT": str(output),
                "RUNNER_TEMP": str(tmp_path),
            },
        )
        selected = dict(
            line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()
        )
        mode = selected["coverage"]
        expected_unix = ["ubuntu-latest"]
        if mode == "full":
            expected_unix.append("macos-latest")
        assert json.loads(selected["unix_os"]) == expected_unix
        assert json.loads(selected["wheel_os"]) == expected_unix + (
            [] if mode == "linux" else ["windows-latest"]
        )
        return mode

    (repo / "install.sh").write_text("echo ok", encoding="utf-8")
    run_git(repo, "add", "install.sh")
    base = create_commit(repo, "base")
    (repo / "docs").mkdir()
    (repo / "docs/help.md").write_text("help", encoding="utf-8")
    run_git(repo, "add", "docs")
    docs = create_commit(repo, "docs")
    assert coverage(base, "pull_request", "refs/pull/1/merge") == "linux"
    assert coverage(base) == "linux"
    assert coverage("0" * 40) == "full"
    for event in ("schedule", "workflow_dispatch", "release"):
        assert coverage(base, event) == "full"
    assert coverage(base, "push", "refs/tags/v1") == "full"
    run_git(repo, "mv", "install.sh", "docs/old.sh")
    create_commit(repo, "move installer into docs")
    assert coverage(docs) == "combined"
    run_git(repo, "rm", "docs/help.md")
    create_commit(repo, "remove docs")
    assert coverage(base) == "combined"

    previous = run_git(repo, "rev-parse", "HEAD").strip()
    for filename, expected in (
        ("src/backend/core/use_cases/runner.py", "standard"),
        ("src/backend/api/cli_entry.py", "combined"),
        ("uv.lock", "combined"),
        ("pyproject.toml", "combined"),
        ("MANIFEST.in", "combined"),
        ("frontend-public/next.config.ts", "combined"),
        (".github/workflows/install-smoke.yml", "combined"),
        ("unknown/build", "combined"),
        ("docs/mixed\nname.md", "linux"),
    ):
        changed = repo / filename
        changed.parent.mkdir(parents=True, exist_ok=True)
        changed.write_text("change", encoding="utf-8")
        run_git(repo, "add", filename)
        head = create_commit(repo, filename)
        assert coverage(previous, "pull_request", "refs/pull/1/merge") == expected
        previous = head
    assert coverage(docs) == "combined"


def test_combined_macos_reuses_all_three_install_paths() -> None:
    """合并的 Mac 任务按顺序复用完整矩阵的安装与探活脚本，不重复申请机器。"""
    jobs = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))["jobs"]
    combined = jobs["macos-install"]
    assert combined["if"] == "needs.build-wheel.outputs.coverage == 'combined'"
    assert combined["runs-on"] == "macos-latest"
    assert "strategy" not in combined
    assert jobs["post-publish-smoke"]["if"] == "github.event_name == 'release'"
    assert "macos-latest" in jobs["post-publish-smoke"]["strategy"]["matrix"]["os"]
    steps = combined["steps"]
    for job_name in ("stock-python", "install-check", "real-install"):
        job = jobs[job_name]
        output = "wheel_os" if job_name == "real-install" else "unix_os"
        assert output in job["strategy"]["matrix"]["os"]
        for step in job["steps"]:
            if "run" in step and step.get("if") not in {
                "runner.os == 'Windows'",
                "github.event_name == 'release'",
                "startsWith(github.ref, 'refs/tags/v')",
            }:
                assert step in steps, step["name"]
    assert [
        step["with"]["python-version"] for step in steps if "setup-python" in step.get("uses", "")
    ] == ["3.10", "3.12"]
    probes = [step["name"] for step in steps if step["name"].startswith(("Probe", "Exercise"))]
    assert probes == [
        PROBE_STEP_NAME,
        "Exercise kc init in a throwaway git repo",
        "Probe kc console (bash)",
    ]
