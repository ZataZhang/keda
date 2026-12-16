"""验证 Console 回退设置的仓库读写范围与全局隔离。"""

import json
import subprocess
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import app


@pytest.mark.parametrize("kind", ["candidates", "order"])
def test_repository_fallback_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """仓库覆盖保存后重新读取生效，错误仓库也不能污染全局配置。"""
    repo_path = tmp_path / "repo"
    subprocess.run(["git", "init", str(repo_path)], check=True)
    global_path = tmp_path / "config.toml"
    global_path.write_text(
        "[agent_runner.repositories.demo]\n"
        f"path = {json.dumps(str(repo_path.resolve()))}\n"
        "enabled = true\n"
        "[agent_runner.runner]\nmax_agent_switches = 1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KEDACODE_CONFIG", str(global_path))
    global_before = global_path.read_bytes()
    repo_config = repo_path / ".kedacode.toml"
    candidate_mode = kind == "candidates"
    initial_chain = (
        '[[agent_runner.runner.agent_fallback_candidates]]\nagent = "claude"\n'
        if candidate_mode
        else 'agent_fallback_order = ["claude"]\n'
    )
    repo_config.write_text(
        "[agent_runner.runner]\nmax_agent_switches = 3\n" + initial_chain, encoding="utf-8"
    )
    expected_order = ["codebuddy", "kimi", "codex"]
    chain_key = "candidates" if candidate_mode else "agent_fallback_order"
    chain = [{"agent": name} for name in expected_order] if candidate_mode else expected_order
    payload = {chain_key: chain, "max_agent_switches": 2}
    endpoint = f"/api/v1/agent-runner/agent-fallback-{kind}"
    client = TestClient(app)
    for invalid_id in ("", "missing"):
        assert client.put(endpoint, json={**payload, "repo_id": invalid_id}).status_code == 400
    response = client.put(endpoint, json={**payload, "repo_id": "demo"})
    assert response.status_code == 200, response.text
    refreshed = client.get(endpoint, params={"repo_id": "demo"}).json()
    assert refreshed == response.json()
    assert refreshed["max_agent_switches"] == 2
    if candidate_mode:
        assert [entry["agent"] for entry in refreshed[chain_key]] == expected_order
        settings = client.get(
            "/api/v1/agent-runner/lifecycle-settings",
            params={"scope": "repository", "repo_id": "demo"},
        )
        assert settings.json()["fallback"] == refreshed
    else:
        assert refreshed[chain_key] == expected_order
    runner = tomllib.loads(repo_config.read_text(encoding="utf-8"))["agent_runner"]["runner"]
    assert runner[f"agent_fallback_{kind}"] == chain
    assert runner["max_agent_switches"] == 2
    assert global_path.read_bytes() == global_before
