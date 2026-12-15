"""Agent Runner 管理终端定时任务（Loop）API 契约测试。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.routes import agent_runner_console_loops
from backend.core.shared.interfaces.loop_memory import LoopMemoryOccurrence
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.models.loop import (
    LoopFireResult,
    LoopFireStatus,
    LoopManager,
    LoopOutput,
    LoopSchedule,
    LoopScheduleKind,
    LoopTask,
)


class _InMemoryLoopStateStore(ILoopStateStore):
    """用于路由契约测试的内存定时任务存储。"""

    def __init__(self, initial_tasks: list[LoopTask]) -> None:
        self._tasks: dict[str, LoopTask] = {task.id: task for task in initial_tasks}
        self._occurrences: dict[tuple[str, int], LoopMemoryOccurrence] = {}

    def load(self) -> None:
        return None

    def save(self) -> None:
        return None

    def get_task(self, loop_id: str) -> LoopTask | None:
        return self._tasks.get(loop_id)

    def upsert_task(self, task: LoopTask) -> None:
        self._tasks[task.id] = task

    def delete_task(self, loop_id: str) -> bool:
        return self._tasks.pop(loop_id, None) is not None

    def list_tasks(self) -> list[LoopTask]:
        return sorted(self._tasks.values(), key=lambda task: task.id)

    def record_loop_memory_occurrence(self, occurrence: LoopMemoryOccurrence) -> None:
        self._occurrences[(occurrence.repo_id, occurrence.issue_number)] = occurrence

    def find_loop_memory_occurrence(
        self, *, repo_id: str, issue_number: int
    ) -> LoopMemoryOccurrence | None:
        return self._occurrences.get((repo_id, issue_number))


def _sample_loop_task(
    loop_id: str = "daily-tech-news",
    *,
    enabled: bool = True,
    last_skip_reason: str | None = None,
) -> LoopTask:
    return LoopTask(
        id=loop_id,
        recipe_path=Path("/tmp/recipes") / f"{loop_id}.md",
        repo_id="zatatree",
        schedule=LoopSchedule(kind=LoopScheduleKind.CRON, expression="17 17 * * *"),
        enabled=enabled,
        created_at="2026-12-02T09:18:41+00:00",
        last_fire_at="2026-12-02T09:19:09+00:00",
        next_fire_at="2026-12-03T09:17:00+00:00",
        fire_count=1,
        agent="mcode",
        labels=("direct-pr",),
        managed_by=LoopManager.AGENT_DAEMON.value,
        output=LoopOutput.ISSUE.value,
        timezone_name="Asia/Shanghai",
        last_skip_reason=last_skip_reason,
    )


def _build_test_client(monkeypatch, state_store: _InMemoryLoopStateStore) -> TestClient:
    monkeypatch.setattr(
        agent_runner_console_loops,
        "_create_loop_state_store",
        lambda: state_store,
    )
    app = FastAPI()
    app.include_router(agent_runner_console_loops.router, prefix="/api/v1")
    return TestClient(app)


def test_list_console_loops_returns_utc_fields_and_metadata(monkeypatch) -> None:
    """GET /console/loops 返回排序后的定时任务列表，保持 UTC 时间原文。"""
    store = _InMemoryLoopStateStore(
        [
            _sample_loop_task("zeta-check", enabled=False),
            _sample_loop_task(
                "daily-tech-news",
                enabled=True,
                last_skip_reason="previous Issue #4 is still open",
            ),
        ]
    )
    client = _build_test_client(monkeypatch, store)

    response = client.get("/api/v1/agent-runner/console/loops")

    assert response.status_code == 200
    loops = response.json()["loops"]
    assert [loop_entry["id"] for loop_entry in loops] == ["daily-tech-news", "zeta-check"]
    first_loop = loops[0]
    assert first_loop["repo_id"] == "zatatree"
    assert first_loop["schedule_kind"] == "cron"
    assert first_loop["schedule_expression"] == "17 17 * * *"
    assert first_loop["timezone_name"] == "Asia/Shanghai"
    assert first_loop["next_fire_at"] == "2026-12-03T09:17:00+00:00"
    assert first_loop["last_skip_reason"] == "previous Issue #4 is still open"
    assert first_loop["labels"] == ["direct-pr"]
    assert first_loop["agent"] == "mcode"


def test_patch_console_loop_toggles_enabled_and_returns_404_when_missing(monkeypatch) -> None:
    """PATCH /console/loops/{id} 支持暂停与恢复，未知 ID 返回 404。"""
    store = _InMemoryLoopStateStore([_sample_loop_task("daily-tech-news", enabled=True)])
    client = _build_test_client(monkeypatch, store)

    pause_response = client.patch(
        "/api/v1/agent-runner/console/loops/daily-tech-news",
        json={"enabled": False},
    )
    assert pause_response.status_code == 200
    assert pause_response.json()["loop"]["enabled"] is False
    assert store.get_task("daily-tech-news").enabled is False

    resume_response = client.patch(
        "/api/v1/agent-runner/console/loops/daily-tech-news",
        json={"enabled": True},
    )
    assert resume_response.status_code == 200
    assert resume_response.json()["loop"]["enabled"] is True

    missing_response = client.patch(
        "/api/v1/agent-runner/console/loops/does-not-exist",
        json={"enabled": False},
    )
    assert missing_response.status_code == 404


def test_run_console_loop_now_delegates_to_fire_loop(monkeypatch, tmp_path: Path) -> None:
    """POST /console/loops/{id}/run 调用 fire_loop 并返回触发结果与最新任务。"""
    store = _InMemoryLoopStateStore([_sample_loop_task("daily-tech-news")])
    client = _build_test_client(monkeypatch, store)
    monkeypatch.setattr(
        agent_runner_console_loops,
        "_resolve_loop_repo_path",
        lambda _task: tmp_path,
    )
    monkeypatch.setattr(
        agent_runner_console_loops,
        "_loop_memory_enabled",
        lambda _task: True,
    )
    monkeypatch.setattr(
        agent_runner_console_loops,
        "create_process_runner",
        lambda: object(),
    )
    monkeypatch.setattr(
        agent_runner_console_loops,
        "create_github_client",
        lambda _repo_path, _runner: object(),
    )
    monkeypatch.setattr(
        agent_runner_console_loops,
        "create_content_generator",
        lambda _runner: object(),
    )
    monkeypatch.setattr(
        agent_runner_console_loops,
        "fire_loop",
        lambda task, **_kwargs: LoopFireResult(
            loop_id=task.id,
            status=LoopFireStatus.FIRED,
            issue_url="https://github.com/ZataZhang/ZataTree/issues/9",
            issue_number=9,
            next_fire_at="2026-12-04T09:17:00+00:00",
        ),
    )

    run_response = client.post("/api/v1/agent-runner/console/loops/daily-tech-news/run")

    assert run_response.status_code == 200
    body = run_response.json()
    assert body["result"]["status"] == "fired"
    assert body["result"]["issue_number"] == 9
    assert body["result"]["issue_url"] == "https://github.com/ZataZhang/ZataTree/issues/9"
    assert body["loop"]["id"] == "daily-tech-news"

    missing_response = client.post("/api/v1/agent-runner/console/loops/unknown/run")
    assert missing_response.status_code == 404


def test_loop_detail_reads_only_matching_registered_recipe(monkeypatch, tmp_path: Path) -> None:
    """查看正文不触发运行，拒绝跨仓库路径和替换过身份的配方。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "daily-tech-news.md"
    task = replace(_sample_loop_task(), recipe_path=source)
    client = _build_test_client(monkeypatch, _InMemoryLoopStateStore([task]))
    monkeypatch.setattr(agent_runner_console_loops, "_resolve_loop_repo_path", lambda _: repo)
    recipe = (
        "---\nid: daily-tech-news\nrepo_id: zatatree\nschedule: 17 17 * * *\n"
        "labels: [auto-merge]\npre_command: exit 1\n---\nRead {{date}}"
    )
    source.write_text(recipe, encoding="utf-8")
    url = "/api/v1/agent-runner/console/loops/daily-tech-news/detail"
    detail = client.get(url).json()
    assert detail["body"].strip() == "Read {{date}}"
    assert "auto-merge" in detail["recipe_labels"]
    assert detail["loop"]["fire_count"] == 1
    assert client.get(url.replace("daily-tech-news", "unknown")).status_code == 404
    source.write_text(recipe.replace("daily-tech-news", "other"), encoding="utf-8")
    assert client.get(url).json()["body"] is None
    monkeypatch.setattr(
        agent_runner_console_loops, "_resolve_loop_repo_path", lambda _: repo / "other"
    )
    source.write_text(recipe, encoding="utf-8")
    assert client.get(url).json()["recipe_error"]
