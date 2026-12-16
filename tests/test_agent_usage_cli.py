"""自定义执行器用量规则的 CLI 与真实进程回归。"""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from backend.infrastructure.agent_usage_rules import parse_usage, usage_template, validate_rule

_KC = Path(sys.executable).with_name("kc.exe" if os.name == "nt" else "kc")
_ROWS = [
    {
        "type": "step.done",
        "model": "demo-v1",
        "usage": {"in": 18, "out": 3, "hit": 8, "write": 0, "think": 1},
    },
    {
        "type": "step.done",
        "model": "demo-v1",
        "usage": {"in": 7, "out": 2, "hit": 2, "write": 0, "think": 1},
    },
    {"type": "result", "usage": {"input_tokens": 999, "output_tokens": 5}},
]
_SAMPLE = "\n".join(map(json.dumps, _ROWS))


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """仅注册临时程序，隔离本机配置和会话。"""
    root = tmp_path.resolve()
    config = root / "config.toml"
    config.write_text("# untouched\n", encoding="utf-8")
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(root))
    monkeypatch.setenv("KEDACODE_CONFIG", str(config))

    def invoke(*args: str, stdin: str = "", code: int = 0):
        completed = subprocess.run(
            [str(_KC), *args],
            cwd=root,
            input=stdin,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
            check=False,
        )
        assert completed.returncode == code, completed
        if code:
            assert not completed.stdout
            return json.loads(completed.stderr)
        return json.loads(completed.stdout) if "--json" in args else completed.stdout

    invoke(
        "agent",
        "add",
        "demo",
        "--bin",
        Path(sys.executable).name,
        "--arg",
        str(root / "demo.py"),
        "--write",
        "--yes",
    )
    return invoke


def test_custom_stdout(cli, tmp_path: Path):
    """试算与直接调用结果一致，stderr 和最终汇总不重复计入。"""
    template = cli("agent", "usage", "template", "stdout-jsonl")
    path = tmp_path / "rule.toml"
    path.write_text(template, encoding="utf-8")
    config = tmp_path / "config.toml"
    before = config.read_bytes()
    command = ("agent", "usage", "set", "demo", "--rule", str(path))
    assert not cli(*command, "--json")["written"]
    trial = cli(
        "agent",
        "usage",
        "test",
        "demo",
        "--rule",
        str(path),
        "--sample",
        "-",
        "--json",
        stdin=_SAMPLE,
    )
    assert trial["matched"] == 2 and trial["ignored"] == 1
    assert config.read_bytes() == before
    cli(*command, "--write", "--yes")
    saved = config.read_bytes()
    assert saved.startswith(b"# untouched")
    assert cli("agent", "usage", "show", "demo", "--json")["rule"] == tomllib.loads(template)
    path.write_text("version=99", encoding="utf-8")
    assert cli(*command, "--write", "--json", code=2)["error"] == "usage_error"
    assert config.read_bytes() == saved
    script = tmp_path / "demo.py"
    script.write_text(
        f"import sys\nprint({_SAMPLE!r})\nprint({json.dumps(_ROWS[0])!r},file=sys.stderr)",
        encoding="utf-8",
    )
    execute = ("agent", "exec", "--agent", "demo", "--json", "OK")
    result = cli(*execute)
    assert (
        result["usage"]
        == trial["token_usage"]
        == dict(
            input_tokens=15,
            output_tokens=5,
            reasoning_tokens=2,
            cache_read_input_tokens=10,
            cache_creation_input_tokens=0,
            total_tokens=30,
        )
    )
    assert result["usage_observation"]["matched"] == 2
    script.write_text("print('OK')", encoding="utf-8")
    bad = cli(
        "agent",
        "usage",
        "test",
        "demo",
        "--sample",
        "-",
        "--json",
        stdin=_SAMPLE.replace('"in"', '"other"'),
        code=2,
    )
    assert "usage.in" in str(bad) and "line 1" in str(bad)
    assert "总 Token  30" in cli("agent", "usage", "test", "demo", "--sample", "-", stdin=_SAMPLE)
    missing = cli(*execute)
    assert missing["usage"] is None and missing["text"].strip() == "OK"
    assert missing["usage_observation"]["status"] == "no_match"
    cli("agent", "usage", "reset", "demo", "--write", "--yes")
    assert "usage_observation" not in cli(*execute)


def test_session_boundary(cli, tmp_path: Path):
    """同一会话按进程时间截取，拒绝工作目录冲突和越界路径。"""
    root = tmp_path.resolve()
    template = cli("agent", "usage", "template", "session-jsonl")
    path = root / "session.toml"
    path.write_text(template, encoding="utf-8")
    command = ("agent", "usage", "set", "demo", "--rule", str(path), "--write", "--json")
    cli(*command)
    folder = root / ".mycli/sessions/session_demo"
    folder.mkdir(parents=True)
    state = folder / "state.json"
    state.write_text(json.dumps({"id": "session_demo", "cwd": str(root)}), encoding="utf-8")
    script = root / "demo.py"
    script.write_text(
        f"""import time,json
from pathlib import Path
print(json.dumps(dict(session_id="session_demo")))
with Path({str(folder/"events.jsonl")!r}).open("a",encoding="utf-8") as stream:
    for row in {_ROWS!r}:
        print(json.dumps(dict(row,time=int(time.time()*1000))),file=stream)
""",
        encoding="utf-8",
    )
    execute = ("agent", "exec", "--agent", "demo", "--json", "OK")
    for _ in range(2):
        result = cli(*execute)
        assert result["usage_observation"]["status"] == "ok", result
        assert result["usage"]["total_tokens"] == 30
    state.write_text(json.dumps({"id": "session_demo", "cwd": str(root.parent)}), encoding="utf-8")
    failed = cli(*execute)
    assert failed["usage"] is None and failed["usage_observation"]["status"] == "identity_mismatch"
    path.write_text(template.replace("events.jsonl", "../events.jsonl"), encoding="utf-8")
    assert cli(*command, code=4)["error"] == "permission_denied"


def test_usage_aggregation():
    """快照只取末条，累计量需要基线，不接受计数重置。"""
    rule = usage_template("stdout-jsonl")
    rule["aggregation"] = "last"
    assert parse_usage(rule, _SAMPLE).usage.total_tokens == 9
    rule["aggregation"] = "delta"
    ordered = "\n".join(map(json.dumps, reversed(_ROWS)))
    assert parse_usage(rule, ordered).usage.total_tokens == 12
    with pytest.raises(ValueError, match="counter_reset"):
        parse_usage(rule, _SAMPLE)
    with pytest.raises(ValueError, match="missing_baseline"):
        parse_usage(rule, json.dumps(_ROWS[0]))
    with pytest.raises(ValueError, match="invalid"):
        validate_rule(dict(rule, fields={"input": "x", "output": "x"}))


@pytest.mark.parametrize("count", [True, -1, 1.5, None, "42"])
def test_bad_counts(count):
    """不把不合法的用量当成零。"""
    event = dict(_ROWS[0], usage={**_ROWS[0]["usage"], "in": count})
    with pytest.raises(ValueError, match="line 1: invalid usage.in"):
        parse_usage(usage_template("stdout-jsonl"), json.dumps(event))


def test_session_overlap_and_ambiguous_candidates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """并发覆盖和多个同名会话都拒绝计数，清理后恢复。"""
    from backend.infrastructure.agent_usage_runtime import _end_window, _start_window, _session_text

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    spec = usage_template("kimi")["session"]
    for bucket in ("one", "two"):
        (Path(spec["root"]).expanduser() / bucket / "demo").mkdir(parents=True)
    with pytest.raises(ValueError, match="ambiguous_session"):
        _session_text(spec, "demo", tmp_path)
    first = _start_window(tmp_path, spec["root"])
    second = _start_window(tmp_path, spec["root"])
    assert not _end_window(first)
    assert not _end_window(second)
    assert _end_window(_start_window(tmp_path, spec["root"]))


def test_custom_nonzero_keeps_original_exception(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """失败调用保留原退出码和已上报的实际用量。"""
    from backend.infrastructure.agent_usage_rules import save_rule
    from backend.infrastructure.agent_usage_runtime import run_with_usage

    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    monkeypatch.setenv("KEDACODE_CONFIG", str(config))
    save_rule("demo", usage_template("stdout-jsonl"))
    failure = subprocess.CalledProcessError(17, ["demo"], output=_SAMPLE)

    def fail():
        raise failure

    with pytest.raises(subprocess.CalledProcessError) as caught:
        run_with_usage("demo", tmp_path, fail)
    assert caught.value is failure and failure.returncode == 17
    assert failure.agent_token_usage.total_tokens == 30


def test_kimi_stderr_hint_and_duplicate_context(cli, tmp_path: Path):
    """Kimi 从错误流提供恢复提示时仍只读取会话主记录。"""
    root = tmp_path.resolve()
    path = root / "kimi.toml"
    path.write_text(cli("agent", "usage", "template", "kimi"), encoding="utf-8")
    cli("agent", "usage", "set", "demo", "--rule", str(path), "--write", "--yes")
    folder = root / ".kimi-code/sessions/bucket/session_123"
    wire = folder / "agents/main/wire.jsonl"
    wire.parent.mkdir(parents=True)
    (folder / "state.json").write_text(
        json.dumps({"id": "session_123", "cwd": str(root)}), encoding="utf-8"
    )
    (root / "demo.py").write_text(
        f"""import sys,json,time
from pathlib import Path
record=dict(type="usage.record",time=int(time.time()*1000),agentId="main",usageScope="turn",model="kimi-code/k3.1-pro",usage=dict(inputOther=15,inputCacheRead=10,inputCacheCreation=0,output=5))
Path({str(wire)!r}).write_text(json.dumps(record)+chr(10)+json.dumps(dict(record,type="context.append_loop_event")),encoding="utf-8")
print('To resume this session: kimi -r session_123',file=sys.stderr)
print('OK')
""",
        encoding="utf-8",
    )
    result = cli("agent", "exec", "--agent", "demo", "--json", "OK")
    assert result["usage_observation"]["matched"] == 1
    assert result["usage"]["total_tokens"] == 30
    assert result["usage"]["reasoning_tokens"] is None
