"""Agent Runner 路由与 loop memory 上下文接线测试。"""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

from backend.core.use_cases import agent_runner_orchestration_routing as routing_module
from backend.infrastructure.github_models import IssueSummary


def test_loop_state_store_is_only_used_for_memory_preregistration(monkeypatch) -> None:
    """loop state store 用于预登记，不应透传给单 Issue 发布处理器。"""
    received_kwargs: dict[str, object] = {}
    process_runner = object()

    def process_issue(_issue, _issue_kind, **kwargs):
        received_kwargs.update(kwargs)
        return 0

    github_client = SimpleNamespace(issue_supervision_lock=lambda _issue_number: nullcontext(True))
    routing = routing_module._IssueRoutingContext(
        effective_repo_id="rv-fixture",
        log_base=Path("/tmp/rv-fixture-logs"),
        output_view=object(),
        console_sink=None,
        github_client=github_client,
        process_runner=process_runner,
        run_history_store=None,
        progress_callback=None,
        process_kwargs={
            "loop_state_store": object(),
            "config": SimpleNamespace(memory=SimpleNamespace(enabled=False)),
            "repo_path": Path("/tmp/rv-fixture-repo"),
        },
        request=SimpleNamespace(),
    )
    monkeypatch.setattr(routing_module, "_process_issue_if_admitted", process_issue)
    monkeypatch.setattr(routing_module, "build_invocation_trace_context", lambda **_kwargs: None)
    monkeypatch.setattr(
        routing_module,
        "issue_output_routing",
        lambda **_kwargs: nullcontext(lambda _chunk: None),
    )
    monkeypatch.setattr(
        routing_module, "_OutputRoutedProcessRunner", lambda _runner, _sink: process_runner
    )
    issue = IssueSummary(
        number=510,
        title="Fixture Issue",
        url="https://github.com/fixture/repo/issues/510",
        body="fixture",
        labels=(),
    )

    result = routing_module._process_routed_issue((issue, "ready"), routing=routing)

    assert result == 0
    assert "loop_state_store" not in received_kwargs
    assert received_kwargs["repo_path"] == Path("/tmp/rv-fixture-repo")
