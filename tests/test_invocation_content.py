"""本机会话内容的归属与可见范围。"""

import json
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes import agent_runner_console_runs as routes
from backend.core.use_cases.invocation_content import _visible
from backend.infrastructure.agent_session_content import SessionWindow, read_visible_turn

_SESSION = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _write(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(record) for record in records), encoding="utf-8")


def test_kimi_turn_isolates_messages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """同一会话的其他轮次、内部片段和工具原始输出不可见。"""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    workspace = tmp_path / "repo"
    window = SessionWindow("kimi", "session_" + _SESSION, 10, 20)
    folder = tmp_path / ".kimi-code/sessions/wd_example" / window.session
    _write(folder / "state.json", [{"id": window.session, "cwd": str(workspace)}])
    wire = folder / "agents/main/wire.jsonl"

    def message(time: int, role: str, text: str) -> dict:
        return {
            "type": "agent.message.appended",
            "time": time * 1000,
            "message": {
                "message": {
                    "role": role,
                    "content": [
                        {"type": "think", "text": "hidden"},
                        {"type": "text", "text": text},
                    ],
                }
            },
        }

    tool = message(12, "assistant", "working")
    tool["message"]["message"]["toolCalls"] = [{"name": "Read", "arguments": "file.txt"}]
    records = [
        message(5, "user", "previous"),
        message(11, "user", "任务"),
        tool,
        message(13, "tool", "private"),
        message(15, "assistant", "结果"),
        message(21, "user", "next"),
    ]
    _write(wire, records)
    turn = read_visible_turn(workspace, window)
    assert turn and (turn.prompt, turn.reply, turn.tools) == (
        "任务",
        "结果",
        [("Read", "file.txt")],
    )
    assert read_visible_turn(tmp_path / "other", window) is None
    assert read_visible_turn(workspace, SessionWindow("kimi", "../../unrelated", 10, 20)) is None
    _write(wire, records + [message(17, "user", "another")])
    assert read_visible_turn(workspace, window) is None
    _write(wire, [{"type": "agent.message.appended"}])
    assert read_visible_turn(workspace, window) is None


def test_grok_reused_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """只返回选中轮次；原文重复而无法定位回复时只给出输入。"""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / ".grok"
    workspace = tmp_path / "repo"
    window = SessionWindow("grok", _SESSION, 10, 20)
    history = root / "sessions" / quote(str(workspace), safe="") / "prompt_history.jsonl"
    entries = [
        {"timestamp": f"1970-01-01T00:00:{second}Z", "session_id": _SESSION, "prompt": prompt}
        for second, prompt in [(12, "fix"), (21, "other")]
    ]
    _write(history, entries)
    transcript = (
        root / "agent-host/projects/repo/agent-transcripts" / _SESSION / (_SESSION + ".jsonl")
    )
    _write(
        transcript,
        [
            {"role": role, "message": {"content": [{"type": "text", "text": text}]}}
            for role, text in [
                ("user", "<user_query>fix</user_query>"),
                ("assistant", "done"),
                ("user", "<user_query>other</user_query>"),
                ("assistant", "unrelated"),
            ]
        ],
    )
    turn = read_visible_turn(workspace, window)
    assert turn and (turn.prompt, turn.reply) == ("fix", "done")
    entries[1]["prompt"] = "fix"
    _write(history, entries)
    turn = read_visible_turn(workspace, window)
    assert turn and turn.prompt == "fix" and not turn.reply


def test_local_only_no_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    """跨站、远端客户端不得读取原文，正常响应不缓存。"""
    app = FastAPI()
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "load_invocation_content", lambda *_: {"prompt": "example"})
    url = "/agent-runner/console/runs/invocation-content?repo_id=r&issue_number=1&invocation_id=i"
    client = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1234))
    response = client.get(url)
    assert response.json() == {"prompt": "example"}
    assert "no-store" in response.headers["cache-control"]
    assert client.get(url, headers={"Origin": "https://example.org"}).status_code == 403
    assert client.get(url, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert TestClient(app, base_url="http://localhost").get(url).status_code == 403
    assert "sensitive" not in _visible('{"password":"sensitive"}', 100)
    assert "截断" in _visible("example", 3)


def test_kimi_usage_only_sums_complete_turns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本机会话只补缺失记录，过滤重复上下文、其他时间和其他工作树。"""
    from types import SimpleNamespace

    from backend.core.use_cases import invocation_content
    from backend.core.use_cases.agent_runner_token_stats import _finish_detail

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(invocation_content, "_workspaces", lambda repo, issue: [tmp_path])
    session = "session_" + _SESSION
    folder = tmp_path / ".kimi-code/sessions/wd_example" / session
    _write(folder / "state.json", [{"id": session, "cwd": str(tmp_path)}])
    wire = folder / "agents/main/wire.jsonl"
    record = dict(
        type="usage.record",
        time=11000,
        agentId="main",
        usageScope="turn",
        model="kimi-code/k3.1-pro",
        usage=dict(inputOther=10, output=3, inputCacheRead=100, inputCacheCreation=0),
    )
    detail = dict(
        session_id=session,
        started_at="1970-01-01T00:00:10+00:00",
        finished_at="1970-01-01T00:00:20+00:00",
    )
    event = SimpleNamespace(
        agent="kimi", repo_id="repo", issue_number=1, detail_json=json.dumps(detail)
    )
    _write(
        wire,
        [
            record,
            dict(record, time=12000),
            dict(record, time=25000),
            dict(record, type="context.append_loop_event"),
        ],
    )
    summary = _finish_detail(event)
    assert summary["session_usage_count"] == 2
    assert summary["reported_model"] == record["model"]
    assert summary["token_usage"] == dict(
        input_tokens=20, output_tokens=6, cache_read_input_tokens=200, cache_creation_input_tokens=0
    )
    event.detail_json = json.dumps(dict(detail, token_usage={"output_tokens": 1}))
    assert _finish_detail(event)["token_usage"] == {"output_tokens": 1}
    event.detail_json = json.dumps(detail)
    for invalid in [
        dict(record, model="other"),
        dict(record, usage={}),
        dict(record, usage=dict(record["usage"], output=True)),
    ]:
        _write(wire, [record, invalid])
        assert "token_usage" not in _finish_detail(event)
    _write(wire, [record])
    _write(folder / "state.json", [{"id": session, "cwd": str(tmp_path / "other")}])
    assert "token_usage" not in _finish_detail(event)


@pytest.mark.parametrize(
    "case",
    ["valid", "cwd", "id", "turn", "other_user", "unfinished", "duplicate", "symlink", "budget"],
)
def test_codex_resume_reads_only_the_closed_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """复用会话只能展示窗口内一轮的公开消息，不能展示环境、内部片段或工具输出。"""
    from backend.infrastructure import agent_session_content

    workspace = tmp_path / "worktree"
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    path = tmp_path / "sessions/2026/12/17" / f"rollout-example-{_SESSION}.jsonl"

    def record(second: int, category: str, **payload: object) -> dict:
        return {
            "timestamp": f"1970-01-01T00:00:{second:02d}Z",
            "type": category,
            "payload": payload,
        }

    records = [
        record(1, "session_meta", id="wrong" if case == "id" else _SESSION, cwd=str(workspace)),
        record(2, "event_msg", type="task_complete", turn_id="old", last_agent_message="上一轮"),
        record(10, "event_msg", type="task_started", turn_id="current"),
        record(
            11,
            "response_item",
            type="message",
            role="user",
            content=[{"type": "input_text", "text": "启动环境"}],
        ),
        record(
            12, "turn_context", cwd=str(tmp_path if case == "cwd" else workspace), turn_id="current"
        ),
        record(
            13,
            "response_item",
            type="message",
            role="user",
            content=[{"type": "input_text", "text": "当前任务"}],
        ),
        record(14, "response_item", type="reasoning", text="内部内容"),
        record(15, "response_item", type="function_call", name="read", arguments="file"),
        record(16, "response_item", type="function_call_output", output="文件原文"),
        record(17, "response_item", type="custom_tool_call", name="edit", input="patch"),
        record(
            18,
            "response_item",
            type="message",
            role="assistant",
            phase="commentary",
            content=[{"type": "output_text", "text": "进度"}],
        ),
        record(
            19,
            "event_msg",
            type="task_complete",
            turn_id="other" if case == "turn" else "current",
            last_agent_message="最终结果",
        ),
        record(21, "event_msg", type="task_complete", turn_id="later", last_agent_message="下一轮"),
    ]
    if case == "other_user":
        records.insert(6, records[5])
    if case == "unfinished":
        records.pop(-2)
    _write(path, records)
    if case == "duplicate":
        _write(path.with_name(f"rollout-duplicate-{_SESSION}.jsonl"), records)
    if case == "symlink":
        original = path.rename(tmp_path / "outside")
        path.symlink_to(original)
    if case == "budget":
        monkeypatch.setattr(agent_session_content, "MAX_BYTES", path.stat().st_size // 2)
    turn = read_visible_turn(workspace, SessionWindow("codex", _SESSION, 10, 20))
    if case != "valid":
        assert turn is None
        return
    assert turn and (turn.prompt, turn.reply, turn.tools) == (
        "当前任务",
        "最终结果",
        [("read", "file"), ("edit", "patch")],
    )


def test_codex_skips_injected_agents_md_after_turn_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新版 Codex 在 turn_context 之后注入的 AGENTS.md 指令不应触发重复用户消息歧义。"""
    workspace = tmp_path / "worktree"
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    path = tmp_path / "sessions/2026/12/17" / f"rollout-example-{_SESSION}.jsonl"

    def record(second: int, category: str, **payload: object) -> dict:
        return {
            "timestamp": f"1970-01-01T00:00:{second:02d}Z",
            "type": category,
            "payload": payload,
        }

    records = [
        record(1, "session_meta", id=_SESSION, cwd=str(workspace)),
        record(10, "event_msg", type="task_started", turn_id="current"),
        record(11, "turn_context", cwd=str(workspace), turn_id="current"),
        record(
            12,
            "response_item",
            type="message",
            role="user",
            content=[{"type": "input_text", "text": f"# AGENTS.md instructions for {workspace}\n"}],
            internal_chat_message_metadata_passthrough={
                "turn_id": "current",
                "content_item_kinds": ["agents_md.root"],
            },
        ),
        record(
            13,
            "response_item",
            type="message",
            role="user",
            content=[{"type": "input_text", "text": "真正任务提示词"}],
            internal_chat_message_metadata_passthrough={
                "turn_id": "current",
                "content_item_kinds": ["user.text"],
            },
        ),
        record(
            19,
            "event_msg",
            type="task_complete",
            turn_id="current",
            last_agent_message="复验完成",
        ),
    ]
    _write(path, records)
    turn = read_visible_turn(workspace, SessionWindow("codex", _SESSION, 10, 20))
    assert turn and (turn.prompt, turn.reply) == ("真正任务提示词", "复验完成")


def test_sidecar_roundtrip_validation_and_pruning(tmp_path: Path) -> None:
    """旁路文件校验非法 id、拒绝符号链接，并按文件数上限淘汰最旧文件。"""
    from backend.infrastructure import invocation_content_sidecar as sidecar_mod

    sidecar_root = tmp_path / "invocation-content"
    assert not sidecar_mod.validate_invocation_id("../escape")
    assert not sidecar_mod.validate_invocation_id("")
    assert sidecar_mod.validate_invocation_id("inv-abcdef012345")
    assert not sidecar_mod.write_invocation_sidecar(
        sidecar_root, "../escape", sidecar_mod.InvocationSidecarContent(prompt="bad")
    )

    content = sidecar_mod.InvocationSidecarContent(
        prompt="hello",
        reply="world",
        tools=(("bash", "pytest"),),
        tool_count=2,
        finished=True,
    )
    assert sidecar_mod.write_invocation_sidecar(sidecar_root, "inv-000000000001", content)
    loaded = sidecar_mod.read_invocation_sidecar(sidecar_root, "inv-000000000001")
    assert loaded == content

    outside = tmp_path / "outside.json"
    outside.write_text('{"prompt":"leak"}', encoding="utf-8")
    (sidecar_root / "inv-000000000002.json").symlink_to(outside)
    assert sidecar_mod.read_invocation_sidecar(sidecar_root, "inv-000000000002") is None


def test_stream_collector_extracts_reply_and_tools_across_protocols() -> None:
    """流式采集器能从 Claude、Codex、dsh 等 JSONL 协议顺带采集回复与工具摘要。"""
    from backend.infrastructure.agent_stream_usage import StreamUsageCollector

    claude_collector = StreamUsageCollector()
    claude_collector.observe_line(
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Read", "input": {"path": "a.py"}},
                        {"type": "text", "text": "中间回复"},
                    ]
                },
            }
        )
    )
    claude_collector.observe_line(json.dumps({"type": "result", "result": "最终回复"}))
    assert claude_collector.observed_reply == "最终回复"
    assert claude_collector.observed_tools == (("Read", '{"path": "a.py"}'),)
    assert claude_collector.observed_tool_count == 1

    codex_collector = StreamUsageCollector()
    codex_collector.observe_line(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"type": "command_execution", "command": "uv run pytest"},
            }
        )
    )
    codex_collector.observe_line(
        json.dumps(
            {
                "type": "item.completed",
                "item": {"type": "agent_message", "text": "Codex 结论"},
            }
        )
    )
    assert codex_collector.observed_reply == "Codex 结论"
    assert codex_collector.observed_tools == (("command_execution", "uv run pytest"),)

    dsh_collector = StreamUsageCollector()
    dsh_collector.observe_line(
        json.dumps({"type": "tool_call", "tool": "grep", "input": {"pattern": "foo"}})
    )
    dsh_collector.observe_line(json.dumps({"type": "final", "text": "DSH 结论"}))
    assert dsh_collector.observed_reply == "DSH 结论"
    assert dsh_collector.observed_tools == (("grep", '{"pattern": "foo"}'),)


def test_invocation_sidecar_end_to_end_via_console_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """通过真实 SQLite 账本与调用观测边界写入旁路内容，经 load_invocation_content 回读并脱敏。"""
    from types import SimpleNamespace

    from backend.core.shared.models.agent_runner import CommandResult
    from backend.core.use_cases import invocation_content
    from backend.core.use_cases.agent_invocation_tracing import (
        InvocationStartRequest,
        PHASE_VERIFICATION,
        bound_invocation_trace_context,
        build_invocation_trace_context,
        finish_invocation,
        start_invocation,
    )
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    db_path = tmp_path / "console.db"
    store = SqliteConsoleStore(db_path)
    context = build_invocation_trace_context(
        repo_id="demo-repo",
        issue_number=659,
        run_history_store=store,
    )
    with bound_invocation_trace_context(context):
        observation = start_invocation(
            InvocationStartRequest(
                agent_name="custom-agent",
                phase=PHASE_VERIFICATION,
                profile="run",
                prompt_text='请验证 {"password":"super-secret-value"}',
            )
        )
        assert observation is not None
        finish_invocation(
            observation,
            result=CommandResult(
                command=("custom-agent",),
                return_code=0,
                stdout="",
                stderr="",
                observed_reply="验证通过，未发现回归。",
                observed_tools=(("bash", "pytest tests/"),),
                observed_tool_count=1,
            ),
        )

    # 确认 SQLite 账本本身不包含提示词或回复原文。
    events = store.list_issue_invocation_events(repo_id="demo-repo", issue_number=659, limit=10)
    assert events and all("super-secret-value" not in event.detail_json for event in events)
    assert all("请验证" not in event.detail_json for event in events)

    fake_settings = SimpleNamespace(console=SimpleNamespace(history_db_path=db_path))
    monkeypatch.setattr(
        invocation_content, "load_fresh_agent_runner_settings", lambda: fake_settings
    )
    loaded = invocation_content.load_invocation_content("demo-repo", 659, observation.invocation_id)
    assert "notice" not in loaded
    assert "请验证" in str(loaded["prompt"])
    assert "super-secret-value" not in str(loaded["prompt"])
    assert loaded["reply"] == "验证通过，未发现回归。"
    assert loaded["tool_count"] == 1
    assert loaded["tools"] == [{"name": "bash", "arguments": "pytest tests/"}]
