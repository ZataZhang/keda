"""运行 #800 的双仓隔离样例。仅使用临时配置、真实本地 Git 和回环 TLS。"""

import json
import os
import signal
import ssl
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from replay import HERE, ROOT, Forge, rv

VERSION = "v2.1.0"
EDGE = "https://github.com/org/alpha/issues/17 released(tag=v2.1.0) deployed(environment=stage,version=v2.1.0) custom(name=schema-ready,expected=2)"
CREATE = ["issue", "create", "tasks/pending/sample.md", "--no-ready", "--no-publish-prd", "--json"]


class Endpoint(BaseHTTPRequestHandler):
    """记录请求类别，绝不记录头和响应内容。"""

    def log_message(self, *args):
        pass

    def do_GET(self):
        server = self.server
        phase = server.phase
        server.timings.append(time.monotonic())
        server.events.append((phase, self.path, bool(self.headers.get("Authorization"))))
        if self.path == "/check" and phase == "redirect":
            self.send_response(302)
            self.send_header("Location", server.other)
            self.end_headers()
            return
        if phase == "limit":
            self.send_response(429)
            self.send_header("Retry-After", "20")
            self.end_headers()
            return
        replica = dict(
            environment="stage",
            service="backend",
            repository_id="A",
            version="v1"
            if phase == "old"
            or (
                phase == "rollback"
                and self.path == "/versions"
                and sum(
                    event[0] == "rollback" and event[1] == "/versions" for event in server.events
                )
                > 1
            )
            else VERSION,
            commit=server.sha,
        )
        payload = dict(
            observed_at=datetime.now(UTC).isoformat(),
            replicas=[replica],
            schema=2,
            unused="hidden-fixture-response",
        )
        if phase == "stale":
            payload["observed_at"] = (datetime.now(UTC) - timedelta(minutes=2)).isoformat()
        if phase == "mixed":
            payload["replicas"].append({**replica, "version": "v1.9.0"})
        if phase == "wrong":
            replica["environment"] = "prod"
        if phase == "large":
            payload["unused"] = "x" * 65537
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


def endpoint(scene, sha):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(scene.certificate_path, scene.root / "forge-key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.events = []
    server.timings = []
    server.phase = "old"
    server.sha = sha
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def setup(scene):
    repo = scene.repository_path
    alpha = scene.root / "alpha"
    alpha.mkdir()
    rv._git(alpha, "init", "--initial-branch=main")
    rv._git(alpha, "config", "user.name", "Fixture")
    rv._git(alpha, "config", "user.email", "fixture@example.invalid")
    rv._git(alpha, "commit", "--allow-empty", "-m", "earlier")
    rv._git(alpha, "commit", "--allow-empty", "-m", "delivery")
    rv._git(alpha, "tag", "-a", VERSION, "-m", "version")
    rv._git(alpha, "init", "--bare", str(scene.root / "alpha.git"))
    rv._git(alpha, "remote", "add", "origin", (scene.root / "alpha.git").as_uri())
    rv._git(alpha, "push", "--tags", "origin", "main")
    config = Path(scene.environment["KEDACODE_CONFIG"])
    with config.open("a", encoding="utf-8") as stream:
        for name, folder in [("alpha", alpha), ("beta", repo)]:
            stream.write(
                f"\n[agent_runner.repositories.{name}]\npath={json.dumps(str(folder))}\nenabled=true\n"
            )
    project = repo / ".kedacode.toml"
    project.write_text(
        project.read_text(encoding="utf-8").replace("rv-issue-457", "beta"), encoding="utf-8"
    )
    (scene.root / "rv_agent.py").write_text(
        "from pathlib import Path\nimport sys,time\nsys.stdin.read()\nwith Path(__file__).with_name('executor-called').open('a',encoding='utf-8') as stream: print('started',file=stream)\ntime.sleep(15)\n",
        encoding="utf-8",
    )
    scene.environment.update(
        PYTHONPATH=str(ROOT / "src"),
        RV_GH_TRANSPORT=str(HERE / "fixture_gh.py"),
        RV_PROBE_TOKEN="synthetic-local-only",
    )
    (scene.root / "bin/gh").write_text(
        "#!" + sys.executable + "\n" + (HERE / "readiness_gh.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return rv._git(alpha, "rev-parse", "main")


def configure(scene, server):
    policy = Path(scene.environment["KEDACODE_CONFIG"]).with_name("delivery-sources.toml")
    with policy.open("w", encoding="utf-8") as stream:
        stream.write(
            '[[sources]]\nconsumer="beta"\nrepo_id="alpha"\nslug="org/alpha"\nnode_id="A"\nbase="main"\n'
        )
        for key, path, field in [
            ("environments.stage", "versions", "replicas"),
            ("checks.schema-ready", "check", "schema"),
        ]:
            stream.write(
                f'[sources.{key}]\nurl="https://127.0.0.1:{server.server_port}/{path}"\nfield="{field}"\naddress="127.0.0.1"\nallow_private=true\nfreshness=1\n'
            )
            stream.write(
                'service="backend"\n' if path == "versions" else 'token_env="RV_PROBE_TOKEN"\n'
            )


def execute(scene, args):
    result = subprocess.run(
        [str(ROOT / ".venv/bin/kc"), *args, "--repo-id", "beta"],
        cwd=scene.repository_path,
        env=scene.environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=60,
    )
    output = result.stdout + result.stderr
    assert "synthetic-local-only" not in output and "hidden-fixture-response" not in output
    print(args[:2], result.returncode, flush=True)
    return result.returncode


def play(scene, server, other):
    configure(scene, server)
    server.other = f"https://127.0.0.1:{other.server_port}/leak"
    repo = scene.repository_path
    prd = repo / "tasks/pending/sample.md"
    template = (
        "# PRD: 交付检查\n\n## 8. Delivery Dependencies\n- Depends on tasks/issues: "
        + EDGE
        + "\n- Gate type: hard\n- Sequence: via-main\n\n## 9. Acceptance Checklist\n- [ ] 核对版本\n"
    )
    prd.write_text(template.replace("schema-ready", "unknown"), encoding="utf-8")
    assert execute(scene, CREATE) != 0 and not server.events
    prd.write_text(template, encoding="utf-8")
    assert execute(scene, CREATE) == 0 and not server.events
    state = rv._load_scene_state(scene)
    assert "deployed(" in state["issue"]["body"]
    state["issue"]["labels"].append({"name": "agent/ready"})
    rv._save_scene_state(scene, state)
    if "issues/24" not in prd.read_text(encoding="utf-8"):
        prd.write_text(
            template.replace(
                "\n\n", "\n\n- GitHub Issue: https://github.com/owner/repo/issues/24\n\n", 1
            ),
            encoding="utf-8",
        )
    rv._git(repo, "rm", str(rv.FIXTURE_PRD_PATH))
    rv._git(repo, "add", "tasks/pending/sample.md")
    rv._git(repo, "commit", "-m", "downstream")
    rv._git(repo, "push", "origin", "main")
    called = scene.root / "executor-called"
    # 用独立子进程读取本地标签并与实际 TLS 部署记录交叉核实。
    assert rv._git(scene.root / "alpha", "rev-parse", VERSION + "^{}") == server.sha
    for phase in ("wrong", "stale", "large", "mixed"):
        server.phase = phase
        before = len(server.events)
        assert execute(scene, ["run", "--issue", "24"]) == 0
        assert len(server.events) == before + 1 and not called.exists()
    alpha = scene.root / "alpha"
    previous = rv._git(alpha, "rev-parse", "main^")
    rv._git(alpha, "tag", "-f", "-a", VERSION, "-m", "moved", previous)
    before = len(server.events)
    assert execute(scene, ["run", "--issue", "24"]) == 0
    assert len(server.events) == before and not called.exists()
    print("moved_tag", previous, "probe_requests=0 executor_started=false", flush=True)
    rv._git(alpha, "tag", "-f", "-a", VERSION, "-m", "restore", server.sha)
    server.phase = "redirect"
    execute(scene, ["run", "--issue", "24"])
    assert (
        ("redirect", "/check", True) in server.events and not other.events and not called.exists()
    ), server.events
    server.phase = "rollback"
    execute(scene, ["run", "--issue", "24"])
    assert (
        sum(event[0] == "rollback" and event[1] == "/versions" for event in server.events) == 2
        and not called.exists()
    ), server.events
    policy = Path(scene.environment["KEDACODE_CONFIG"]).with_name("delivery-sources.toml")
    policy.write_text("", encoding="utf-8")
    before = len(server.events)
    execute(scene, ["run", "--issue", "24"])
    assert len(server.events) == before and not called.exists()
    configure(scene, server)
    previous = rv._load_scene_state(scene)
    plain = rv._load_scene_state(scene)
    plain["issue"]["body"] = "ordinary task"
    rv._save_scene_state(scene, plain)
    assert execute(scene, ["run", "--issue", "24", "--dry-run"]) == 0
    assert len(server.events) == before
    rv._save_scene_state(scene, previous)
    print("revoked=0 ordinary=0 redirect_target=0", flush=True)
    server.phase = "old"
    with (scene.root / "daemon.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                str(ROOT / ".venv/bin/kc"),
                "daemon",
                "run",
                "--repo-id",
                "beta",
                "--interval",
                "2",
                "--no-autopilot",
                "--agent",
                "codex",
            ],
            cwd=repo,
            env=scene.environment,
            start_new_session=True,
            stdout=log,
            stderr=log,
        )
    try:
        for phase in ("old", "limit", "ready"):
            server.phase = phase
            for _ in range(120):
                if (
                    called.exists()
                    if phase == "ready"
                    else any(event[0] == phase for event in server.events)
                ):
                    break
                if process.poll() is not None:
                    break
                time.sleep(0.4)
            print(phase, server.events, called.exists(), flush=True)
            assert any(event[0] == phase for event in server.events) and called.exists() == (
                phase == "ready"
            )
            if phase == "limit":
                time.sleep(6)
                assert (
                    sum(event[0] == "limit" for event in server.events) == 1 and not called.exists()
                )
        assert not other.events
        assert called.read_text(encoding="utf-8").splitlines() == ["started"]
        first_ready = next(i for i, event in enumerate(server.events) if event[0] == "ready")
        elapsed = server.timings[first_ready] - server.timings[first_ready - 1]
        assert elapsed >= 20
        print(
            "retry_after=20 observed_seconds=",
            round(elapsed, 2),
            "other_requests=",
            len(other.events),
            flush=True,
        )
        assert sum(event[0] == "ready" and event[1] == "/versions" for event in server.events) >= 2
        assert not any(auth for _, path, auth in server.events if path == "/versions")
        print("version=", VERSION, "sha=", server.sha, "executor_calls=1", flush=True)
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        logs = (scene.root / "daemon.log").read_text(encoding="utf-8")
        assert "hidden-fixture-response" not in logs and "synthetic-local-only" not in logs
        comments = json.dumps(rv._load_scene_state(scene)["issue_comments"])
        assert "synthetic-local-only" not in comments and "hidden-fixture-response" not in comments
        assert comments.count("kc:dependency-wait") == 1, comments.count("kc:dependency-wait")
        print("wait_comments=1", flush=True)


if __name__ == "__main__":
    # 不继承日常账号、配置覆盖、Git 凭据或任何真实代理。
    for key in tuple(os.environ):
        if key not in {"PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "SYSTEMROOT"}:
            del os.environ[key]
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    rv._RecoveryForgeHandler = Forge
    rv.ISSUE_NUMBER = 24
    scene = rv._build_scene("readiness")
    services = []
    try:
        sha = setup(scene)
        for _ in range(2):
            services.append(endpoint(scene, sha))
        play(scene, *services)
    finally:
        for service in services:
            service.shutdown()
            service.server_close()
        scene.close()
